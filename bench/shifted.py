#!/usr/bin/env python3
"""Measure moved 128 KiB regions of four reproducible, uncompressed tar archives on Btrfs."""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import shlex
import tarfile
import tempfile

from compression import usage
from run import ENV, digest, payload, require, run, seed

UNIT = 128 * 1024
PREFIX, BODY = 16, 128
STEPS = ("original", "compressed", "aligned", "shifted")
NAMES = ("one", "two", "three", "four")


def archive(path, version):
    # The changing group adds one whole member per release. Even the
    # header is part of the aligned unit, so the body moves by 128 KiB.
    names = [f"common/{i}" for i in range(PREFIX)]
    names += [f"version-{version}/{i}" for i in range(version)]
    names += [f"resources/{i}" for i in range(BODY)]
    with tarfile.open(path, "w", format=tarfile.USTAR_FORMAT) as out:
        for name in names:
            block = payload(name, UNIT // 8).hex().encode() * 4
            entry = tarfile.TarInfo(name)
            entry.size = UNIT - 512
            out.addfile(entry, io.BytesIO(block[:entry.size]))
    with tarfile.open(path, "r:") as check:
        require(check.getnames() == names, "bad tar archive")
        require(all(item.offset == i * UNIT for i, item in enumerate(check)), "unexpected tar alignment")


def snapshot(root):
    state = hashlib.sha256()
    src = root / "source"
    revision = run(src, "git", "rev-parse", "HEAD")
    for name in NAMES:
        tree = root / name
        path = tree / "build/package.tar"
        require(path.resolve(strict=True) == path and path.is_file(), "unexpected output")
        require(list(path.parent.iterdir()) == [path], "unexpected build output")
        require(run(tree, "git", "rev-parse", "HEAD") == revision, "wrong commit")
        require(not run(tree, "git", "status", "--porcelain"), "Git status changed")
        admin = Path(run(tree, "git", "rev-parse", "--absolute-git-dir"))
        require(admin == src / ".git/worktrees" / name, "wrong registration")
        state.update((admin / "index").read_bytes())
        with path.open("rb") as f:
            os.fsync(f.fileno())
            st = os.fstat(f.fileno())
            require(st.st_nlink == 1, "unexpected hard link")
            state.update(str((st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns)).encode())
            state.update(hashlib.file_digest(f, "sha256").digest())
    return state.hexdigest()


def prepare(root, binary):
    src = seed(root, [])
    run(root, *shlex.split(os.environ.get("CC", "cc")), "-O2", "-Wall", "-Wextra", "-Werror",
        Path(__file__).resolve().with_name("meter.c"), "-o", root / "meter")
    for version, name in enumerate(NAMES, 1):
        tree = root / name
        run(src, binary, "add", tree, "--linked")
        (tree / "build").mkdir()
        archive(tree / "build/package.tar", version)
    return dict(host=platform.platform(), git=run(src, "git", "--version"),
                binary=digest(binary.read_bytes()).hex(), check=snapshot(root),
                archives=len(NAMES), prefix_units=PREFIX, body_units=BODY, unit_bytes=UNIT)


def measure(root, binary, phase):
    step = STEPS.index(phase)
    data = json.loads((root / f"{STEPS[step-1]}.json").read_text())
    require(snapshot(root) == data["check"] and digest(binary.read_bytes()).hex() == data["binary"],
            "fixture or binary changed")
    flags = ["--zstd"] if phase == "compressed" else ["--segments"]
    if phase == "shifted":
        flags.append("--shifted")
    trees = [root / name for name in NAMES]
    results = {}
    for label in ("preview", "apply", "repeat"):
        apply = label == "apply"
        args = [binary, "compact", *flags, *trees, "--json"] + (["--apply"] if apply else [])
        raw = run(root / "source", root / "meter", *args)
        doc, (ms, rss, writes) = (json.loads(line) for line in raw.splitlines() if line.strip())
        require(doc["complete"] and doc["apply"] == apply and not doc["unavailable"], doc)
        require([row["path"] for row in doc.pop("worktrees")] == list(map(str, trees)), "wrong scope")
        require(apply or not writes, "preview wrote data")
        require(snapshot(root) == data["check"], "changed archive bytes, metadata or Git state")
        if phase == "compressed":
            require(doc["files"] == (0 if label == "repeat" else len(NAMES)), doc)
        else:
            units = PREFIX if phase == "aligned" else BODY
            expected = (len(NAMES) - 1) * units if label != "repeat" else 0
            require(doc["segments"] == expected and doc["matched_bytes"] == expected * UNIT, doc)
            require(doc["files"] == (len(NAMES) - 1 if expected else 0), doc)
        if apply:
            require(all(results["preview"][k] == v for k, v in doc.items() if k != "apply"), doc)
        results[label] = dict(ms=ms, maxrss_kib=rss, output_blocks=writes, **doc)
    data[phase] = results
    return data


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("binary", type=Path, nargs="?")
    step = cli.add_mutually_exclusive_group(required=True)
    step.add_argument("--parent", type=Path)
    step.add_argument("--apply", type=Path, metavar="FIXTURE")
    step.add_argument("--report", type=Path, metavar="FIXTURE")
    cli.add_argument("--stage", choices=STEPS[1:])
    args = cli.parse_args()
    require(os.geteuid() != 0, "only run compsize with elevated privileges")
    base = (args.parent or args.apply or args.report).resolve(strict=True)
    require(run(base, "stat", "-f", "-c", "%T", ".") == "btrfs", "use Btrfs")
    require(bool(args.apply) == bool(args.stage) and bool(args.binary) != bool(args.report), "check arguments")
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-archives-", dir=base)) if args.parent else base
    require(root.name.startswith("bloodtrees-archives-") and root.stat().st_uid == os.getuid(), "wrong fixture")
    ENV.update(GIT_OPTIONAL_LOCKS="0", XDG_CONFIG_HOME=str(root / "xdg"), TMPDIR=str(root))
    if args.report:
        data = json.loads((root / "shifted.json").read_text())
        require(snapshot(root) == data.pop("check"), "final fixture changed")
        data["storage"] = {s: usage(root / f"{s}.txt", s != "original") for s in STEPS}
        print(json.dumps(data, indent=2))
    else:
        dest = root / f"{args.stage or 'original'}.json"
        require(not dest.exists(), "already measured")
        binary = args.binary.resolve(strict=True)
        data = prepare(root, binary) if args.parent else measure(root, binary, args.stage)
        with dest.open("x") as f:
            json.dump(data, f, indent=2)
        print(root)


if __name__ == "__main__":
    main()
