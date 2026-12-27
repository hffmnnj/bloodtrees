#!/usr/bin/env python3
"""Linux Btrfs: compress existing Cargo outputs, measuring the same tree twice."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shlex
import subprocess
import sys
import tempfile

from compression import project, usage
from run import ENV, digest, require, run

NAMES = ("one", "two", "three", "four")


def fingerprint(tree):
    out = tree / "target"
    require(out.is_dir() and out.resolve() == out, "unexpected target directory")
    index = Path(run(tree, "git", "rev-parse", "--absolute-git-dir")) / "index"
    fp = hashlib.sha256(index.read_bytes())
    names = 0
    for item in sorted(out.rglob("*")):
        require(not item.is_symlink(), "unexpected symlink in Cargo outputs")
        if not item.is_file():
            continue
        with item.open("rb") as f:
            os.fsync(f.fileno())
            info = os.fstat(f.fileno())
            require("btrfs.compression" not in os.listxattr(f.fileno()), "file property changed")
            fp.update(
                str(
                    (
                        str(item.relative_to(out)),
                        info.st_dev,
                        info.st_ino,
                        info.st_mode,
                        info.st_nlink,
                        info.st_size,
                        info.st_mtime_ns,
                        info.st_ctime_ns,
                    )
                ).encode()
            )
            fp.update(hashlib.file_digest(f, "sha256").digest())
        names += 1
    require(run(tree, "git", "status", "--porcelain") == "M src/main.rs", "unexpected edit")
    require(run(tree, out / "debug/extent-report") == "lib: 8192 B\nsrc: 8192 B", "wrong executable output")
    return {"sha256": fp.hexdigest(), "names": names}


def configure(root):
    ENV.update(GIT_OPTIONAL_LOCKS="0", XDG_CONFIG_HOME=str(root / "xdg"), TMPDIR=str(root))
    for key in list(ENV):
        if key.startswith(("CARGO_PROFILE_", "CARGO_BUILD_", "RUSTC_")) or key in (
            "CARGO_TARGET_DIR",
            "CARGO_INCREMENTAL",
            "CARGO_ENCODED_RUSTFLAGS",
            "RUSTFLAGS",
        ):
            ENV.pop(key)


def prepare(parent, binary, deps, together, rolling):
    require(run(parent, "stat", "-f", "-c", "%T", ".") == "btrfs", "choose a Btrfs parent")
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-pack-bench-", dir=parent))
    print("Retained fixture:", root, file=sys.stderr)
    configure(root)
    src, body = project(root, deps)
    (src / ".gitignore").write_text("target/\nbuild/\n")
    run(src, "git", "add", ".gitignore")
    run(
        src,
        "git",
        "-c",
        "user.name=Bench",
        "-c",
        "user.email=bench@example.invalid",
        "commit",
        "-qm",
        "Ignore Cargo outputs",
    )
    run(
        root,
        *shlex.split(os.environ.get("CC", "cc")),
        "-O2",
        "-Wall",
        "-Wextra",
        "-Werror",
        Path(__file__).with_name("meter.c").resolve(),
        "-o",
        root / "meter",
    )
    samples = []
    for name in NAMES:
        tree = root / name
        run(src, "git", "worktree", "add", "-q", "--detach", tree)
        build = ("cargo", "build", "--frozen", "-q", "-j", "3")
        run(tree, *build)
        (tree / "src/main.rs").write_text(body.replace("{size} bytes", "{size} B"))
        run(tree, *build)
        samples.append(dict(name=name, **fingerprint(tree)))
    data = dict(
        host=platform.platform(),
        git=run(src, "git", "--version"),
        cargo=run(src, "cargo", "--version"),
        rustc=run(src, "rustc", "--version"),
        binary_sha256=digest(binary.read_bytes()).hex(),
        fixture=run(src, "git", "rev-parse", "HEAD"),
        lock_sha256=digest((src / "Cargo.lock").read_bytes()).hex(),
        serde=deps,
        together=together,
        rolling=rolling,
        samples=samples,
    )
    (root / "before.json").write_text(json.dumps(data, indent=2))
    print(root)


def load(root, phase):
    require(
        root.name.startswith("bloodtrees-pack-bench-")
        and root.stat().st_uid == os.getuid()
        and not root.stat().st_mode & 0o077,
        "expected private benchmark folder",
    )
    configure(root)
    data = json.loads((root / f"{phase}.json").read_text())
    require([row["name"] for row in data["samples"]] == list(NAMES), "unexpected worktrees")
    src = root / "source"
    require(src.resolve() == src and run(src, "git", "rev-parse", "HEAD") == data["fixture"], "wrong source")
    require(not run(src, "git", "status", "--porcelain"), "primary changed")
    combined = data.get("together") or data.get("rolling")
    for row in data["samples"]:
        tree = root / row["name"]
        require(tree.resolve() == tree and fingerprint(tree)["sha256"] == row["sha256"], "output changed")
        if not combined:
            row[phase] = usage(root / f"{row['name']}-{phase}.txt", phase == "after")
    if combined:
        data[phase] = usage(root / f"combined-{phase}.txt", phase == "after")
    return data


def compare_previews(root, trees, binary, baseline):
    """Measure equivalent plans on the same files before applying either one."""
    src = root / "source"
    labels = {"baseline": baseline, "current": binary}
    stats = {name: {"timings": []} for name in labels}
    args = ["compact", "--zstd", *trees, "--json"]
    plan = None
    for name, cli in labels.items():
        # Profile reads in a separate process, not in the timed runs.
        # WNOWAIT keeps Linux's child I/O counters readable until reaping.
        with subprocess.Popen([cli, *args], cwd=src, stdout=subprocess.PIPE, env=ENV) as child:
            report = json.load(child.stdout)
            os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT)
            lines = Path(f"/proc/{child.pid}/io").read_text().splitlines()
            counters = dict(line.split(": ") for line in lines)
            require(child.wait() == 0 and report["complete"] and not report["apply"], "preview failed")
            require(not int(counters["write_bytes"]), "profiling pass wrote data")
            stats[name]["rchar"] = int(counters["rchar"])
            stats[name]["syscr"] = int(counters["syscr"])
        if plan is None:
            plan = report
        require(plan == report and [t["path"] for t in report["worktrees"]] == list(map(str, trees)),
                "different preview or worktree scope")
    for i in range(8):
        order = list(labels) if i % 2 == 0 else list(reversed(labels))
        for name in order:
            raw = run(src, root / "meter", labels[name], *args)
            report, meter = (json.loads(line) for line in raw.splitlines() if line.strip())
            require(report == plan and meter[2] == 0, "preview changed or wrote data")
            stats[name]["timings"].append(dict(ms=meter[0], maxrss_kib=meter[1], output_blocks=meter[2]))
    return stats


def measure(root, binary, baseline=None):
    data = load(root, "before")
    require(not (root / "after.json").exists(), "already measured")
    require(digest(binary.read_bytes()).hex() == data["binary_sha256"], "binary changed")
    if baseline:
        require(data.get("rolling"), "use --compare-preview with a --rolling fixture")
        data["baseline_sha256"] = digest(baseline.read_bytes()).hex()
    samples = data["samples"]
    groups = [(data, samples)] if data.get("together") else [(s, [s]) for s in samples]
    if data.get("rolling"):
        # A new build followed by the checkouts already packed on earlier runs.
        groups = [(s, samples[i::-1]) for i, s in enumerate(samples)]
    for row, group in groups:
        trees = [root / s["name"] for s in group]
        if baseline:
            row["comparison"] = compare_previews(root, trees, binary, baseline)
        for step in ("preview", "apply", "repeat"):
            args = ["--apply"] if step == "apply" else []
            raw = run(root / "source", root / "meter", binary, "compact", "--zstd", *trees, "--json", *args)
            report, meter = (json.loads(line) for line in raw.splitlines() if line.strip())
            checkouts = report.pop("worktrees")
            require(
                [t.pop("path") for t in checkouts] == list(map(str, trees))
                and report["apply"] == bool(args)
                and report["complete"],
                "unexpected scope or incomplete pass",
            )
            require((report["files"] == 0) == (step == "repeat"), "unexpected file count")
            if data.get("rolling"):
                require(report["files"] == checkouts[0]["files"], "remapped a prior build")
            ms, rss, blocks = meter
            require(args or blocks == 0, "preview wrote data")
            row[step] = dict(ms=ms, maxrss_kib=rss, output_blocks=blocks, **report)
            for tree, sample, summary in zip(trees, group, checkouts, strict=True):
                require(fingerprint(tree)["sha256"] == sample["sha256"], "output or index changed")
                if data.get("together"):
                    sample[step] = summary
    (root / "after.json").write_text(json.dumps(data, indent=2))


if __name__ == "__main__":
    require(os.geteuid() != 0, "run this harness without privileges")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("binary", type=Path, nargs="?")
    phase = cli.add_mutually_exclusive_group(required=True)
    phase.add_argument("--parent", type=Path)
    phase.add_argument("--apply", type=Path, metavar="FIXTURE")
    phase.add_argument("--report", type=Path, metavar="FIXTURE")
    cli.add_argument("--serde", action="store_true", help="use locally cached serde and serde_json")
    cli.add_argument("--compare-preview", type=Path, metavar="BASELINE",
                     help="during --apply on a rolling fixture, compare read-only previews before each pass")
    order = cli.add_mutually_exclusive_group()
    order.add_argument("--together", action="store_true", help="prepare a single pass across all four outputs")
    order.add_argument("--rolling", action="store_true", help="include all previously packed trees with each new build")
    args = cli.parse_args()
    if (args.together or args.rolling) and not args.parent:
        cli.error("choose the order only with --parent; later steps read the saved setting")
    if args.compare_preview and not args.apply:
        cli.error("--compare-preview requires --apply")
    if args.report:
        print(json.dumps(load(args.report.resolve(strict=True), "after"), indent=2))
    elif args.binary and args.apply:
        previous = args.compare_preview.resolve(strict=True) if args.compare_preview else None
        measure(args.apply.resolve(strict=True), args.binary.resolve(strict=True), previous)
    elif args.binary and args.parent:
        prepare(args.parent.resolve(strict=True), args.binary.resolve(strict=True), args.serde, args.together, args.rolling)
    else:
        cli.error("provide BINARY with --parent or --apply, or use --report")
