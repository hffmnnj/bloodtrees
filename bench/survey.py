#!/usr/bin/env python3
"""Compare two read-only plans on four populated, registered worktrees."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import platform
import resource
import shlex
import statistics
import sys
import tempfile

from pool import unique
from rescan import stamp
from run import ENV, digest, payload, require, run, seed

PER_TREE = 2048
ROUNDS = 6


def populate(root, kind):
    root.mkdir()
    src = seed(root, [])
    (src / ".git/info/exclude").write_bytes(b"node_modules/\n")
    trees, files = [], []
    for j in range(4):
        tree = root / f"tree-{j}"
        run(src, "git", "worktree", "add", "-q", "--detach", tree)
        trees.append(tree)
        for i in range(PER_TREE):
            group = "node_modules" if kind == "shared" else "build"
            rel = f"app/{group}/pkg-{i // 32}/lib/bundle-{i:04}.js"
            p = tree / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            if kind == "shared" and j:
                with p.open("xb") as dst, (trees[0] / rel).open("rb") as donor:
                    fcntl.ioctl(dst, 0x40049409, donor.fileno())  # FICLONE
            else:
                key = j * PER_TREE + i
                if kind == "copies":
                    key = i % 16
                if kind == "mixed" and i % 4:
                    key = i
                size = 8192 + key if kind == "unique" else 12288
                block = payload(key, 1024)
                p.write_bytes((block * ((size + 1023) // 1024))[:size])
            files.append(p)
    return src, trees, files


def state(src, trees):
    result = [run(src, "git", "worktree", "list", "--porcelain", "-z")]
    for p in [src, *trees]:
        require(not run(p, "git", "status", "--porcelain"), "Git status changed")
        admin = Path(run(p, "git", "rev-parse", "--absolute-git-dir"))
        result.append(digest((admin / "index").read_bytes()))
    return result


def measure(meter, tools, src, args, section):
    samples, reference = [], None
    for i in range(ROUNDS):
        for name in (reversed(tools) if i % 2 else tools):
            start = resource.getrusage(resource.RUSAGE_CHILDREN)
            raw, stats = run(src, meter, tools[name], *args, "--json").rsplit("\n", 1)
            end = resource.getrusage(resource.RUSAGE_CHILDREN)
            ms, rss, writes = json.loads(stats)
            require(not writes, "preview wrote output blocks")
            if reference is None:
                reference = raw
            require(raw == reference, "plans differ")
            cpu = end.ru_utime + end.ru_stime - start.ru_utime - start.ru_stime
            samples.append([name, ms, rss, round(1000 * cpu, 3), end.ru_inblock - start.ru_inblock, writes])
    doc = json.loads(reference)
    require(doc["complete"], "incomplete report")
    report = doc[section] if section else doc
    require(not report["apply"] and report["complete"] and not report["unavailable"], "invalid preview")
    medians = {}
    for name in tools:
        rows = [r for r in samples if r[0] == name]
        medians[name] = {field: round(statistics.median(r[k] for r in rows), 3)
                         for k, field in enumerate(("wall_ms", "peak_kib", "cpu_ms"), 1)}
    return report, dict(samples=samples, medians=medians)


def benchmark(root, tools, kind):
    src, trees, files = populate(root / kind, kind)
    shared = kind == "shared"
    sizes = sum((p.stat().st_size + 4095) // 4096 * 4096 for p in files)
    expected = sizes // len(trees) if shared else sizes
    require(unique(files) == expected, "unexpected starting allocation")
    initial = state(src, trees), stamp(files)
    cmd = ["compact", "--zstd", "--small-files"]
    if shared:
        cmd.append("--dependencies")
    plan, solo = measure(root / "meter", tools, src, cmd + trees, None)
    survey, both = measure(root / "meter", tools, src, [
        "space", "--include-ignored", "--zstd", "--web", "--dependencies", "--small-files", "--link-pairs",
    ], "dependency_compression" if shared else "compression")
    require(survey == plan, "the compression plan changed inside space")
    reuse = {"copies": len(files) - 16, "mixed": 3 * (PER_TREE * 3 // 4), "unique": 0, "shared": 0}
    require(plan["candidates"] == len(files) and plan["files"] == (0 if shared else len(files)) and
            plan["reused_files"] == reuse[kind], "unexpected file or reuse count")
    require(initial == (state(src, trees), stamp(files)) and unique(files) == expected,
            "files, registrations, Git state or extent union changed")
    plan.pop("worktrees")
    return dict(starting_data_bytes=expected, plan=plan, compact=solo, space=both)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--parent", type=Path, required=True)
    args = parser.parse_args()
    require(os.geteuid() != 0, "run as a normal user")
    tools = {"previous": args.baseline.resolve(strict=True), "btree": args.binary.resolve(strict=True)}
    require(not tools["previous"].samefile(tools["btree"]), "choose two different binaries")
    parent = args.parent.resolve(strict=True)
    require(run(parent, "stat", "-f", "-c", "%T", ".") == "btrfs", "use Btrfs")
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-survey-", dir=parent))
    print("Retained fixture:", root, file=sys.stderr, flush=True)
    ENV.update(GIT_OPTIONAL_LOCKS="0", TMPDIR=str(root), XDG_CONFIG_HOME=str(root / "xdg"))
    run(root, *shlex.split(os.environ.get("CC", "cc")), "-O2", "-Wall", "-Wextra", "-Werror",
        Path(__file__).resolve().with_name("meter.c"), "-o", root / "meter")
    cases = {key: benchmark(root, tools, key) for key in ("mixed", "copies", "unique", "shared")}
    print(json.dumps(dict(host=platform.platform(), git=run(root, "git", "--version"),
                          binaries={n: digest(p.read_bytes()).hex() for n, p in tools.items()},
                          worktrees=4, files_per_tree=PER_TREE, rounds=ROUNDS,
                          columns=["tool", "wall_ms", "peak_process_kib", "cpu_ms", "input_blocks", "output_blocks"],
                          cases=cases), indent=2))


if __name__ == "__main__":
    main()
