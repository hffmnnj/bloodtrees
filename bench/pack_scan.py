#!/usr/bin/env python3
"""Compare read-only compression previews, including their memory and I/O costs."""

import argparse
import json
import os
from pathlib import Path
import platform
import shlex
import statistics
import sys
import tempfile

from pool import unique
from rescan import stamp
from run import ENV, digest, payload, require, run, seed

SIZE = 128 * 1024


def measure(src, tree, tools, kind):
    run(src, "git", "worktree", "add", "-q", "--detach", tree)
    count = 256 if kind == "random" else 1024
    files = []
    for i in range(count):
        path = tree / "build" / str(i // 128) / f"{i:05d}"
        path.parent.mkdir(parents=True, exist_ok=True)
        key = str(i % 32 if kind == "repeated" else i)
        path.write_bytes(payload(key, SIZE) if kind == "random" else payload(key, 4096) * 32)
        files.append(path)
    require(unique(files) == count * SIZE, "expected private uncompressed files")
    before = stamp(files)
    first, samples = None, []
    for i in range(8):
        for name in (reversed(tools) if i % 2 else tools):
            text = run(src, tree.parent / "meter", tools[name], "compact", "--zstd", tree, "--json")
            report, metrics = text.rsplit("\n", 1)
            doc = json.loads(report)
            ms, rss, writes = json.loads(metrics)
            require(doc["complete"] and not doc["apply"] and not writes, "failed or wrote blocks")
            require(doc["candidates"] == count and doc["files"] == (0 if kind == "random" else count), doc)
            require(doc["reused_files"] == (count - 32 if kind == "repeated" else 0), doc)
            if first is None:
                first = doc
            require(doc == first, "predictions disagree")
            samples.append([name, ms, rss, writes])
    require(before == stamp(files) and unique(files) == count * SIZE, "preview changed the outputs")
    require(not run(tree, "git", "status", "--porcelain"), "Git status changed")
    first.pop("worktrees")
    medians = {}
    for name in tools:
        rows = [s for s in samples if s[0] == name]
        medians[name] = dict(ms=round(statistics.median(r[1] for r in rows), 3),
                             peak_kib=statistics.median(r[2] for r in rows))
    return dict(report=first, medians=medians, samples=samples)


def benchmark(tools, parent):
    require(run(parent, "stat", "-f", "-c", "%T", ".") == "btrfs", "use Btrfs")
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-pack-scan-", dir=parent))
    print("Retained fixture:", root, file=sys.stderr)
    ENV.update(GIT_OPTIONAL_LOCKS="0", TMPDIR=str(root), XDG_CONFIG_HOME=str(root / "xdg"))
    run(root, *shlex.split(os.environ.get("CC", "cc")), "-O2", "-Wall", "-Wextra", "-Werror",
        Path(__file__).resolve().with_name("meter.c"), "-o", root / "meter")
    src = seed(root, [])
    cases = {key: measure(src, root / key, tools, key) for key in ("distinct", "repeated", "random")}
    return dict(host=platform.platform(), git=run(src, "git", "--version"), file_bytes=SIZE,
                binaries={n: digest(p.read_bytes()).hex() for n, p in tools.items()},
                columns=["tool", "wall_ms", "peak_process_kib", "output_blocks"], cases=cases)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--parent", type=Path, required=True)
    args = parser.parse_args()
    require(os.geteuid() != 0, "run as an ordinary user")
    tools = {"previous": args.baseline.resolve(strict=True), "btree": args.binary.resolve(strict=True)}
    require(not tools["previous"].samefile(tools["btree"]), "choose two different binaries")
    print(json.dumps(benchmark(tools, args.parent.resolve(strict=True)), indent=2))
