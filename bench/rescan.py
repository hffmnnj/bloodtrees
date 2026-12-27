#!/usr/bin/env python3
"""Repeat read-only surveys before and after pooling new Btrfs worktrees."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import platform
import shlex
import statistics
import struct
import sys
import tempfile

from pool import unique
from run import ENV, digest, inode, payload, require, run, seed


def observed_files(binary, src, folder, event, flags):
    """Count distinct payload names receiving an inotify event in a separate survey."""
    libc = ctypes.CDLL(None, use_errno=True)
    fd = libc.inotify_init1(os.O_CLOEXEC | os.O_NONBLOCK)
    require(fd >= 0, "inotify unavailable")
    seen = set()
    try:
        require(libc.inotify_add_watch(fd, os.fsencode(folder), event) >= 0, "inotify watch failed")
        require(json.loads(run(src, binary, "space", *flags, "--json"))["complete"],
                "incomplete access probe")
        while True:
            try:
                raw = os.read(fd, 65536)
            except BlockingIOError:
                return len(seen)
            pos = 0
            while pos < len(raw):
                _, mask, _, n = struct.unpack_from("iIII", raw, pos)
                require(not mask & 0x4000, "inotify overflow")
                if n and mask & event:
                    seen.add(raw[pos+16:pos+16+n].split(b"\0")[0])
                pos += 16 + n
    finally:
        os.close(fd)


def stamp(files):
    out = []
    for path in files:
        st = path.stat()
        out.append((st.st_dev, st.st_ino, st.st_mode, st.st_mtime_ns, st.st_ctime_ns,
                    st.st_nlink, digest(path.read_bytes())))
    return out


def measure(meter, tools, src, paths, per_tree, phase):
    allocated = unique(paths)
    initial = stamp(paths)
    expected = allocated - sum(p.stat().st_size for p in paths[:per_tree])
    require(expected >= 0 and (expected == 0) == (phase == "shared"), "unexpected allocation")
    samples, before = [], None
    for i in range(6):
        for name in (reversed(tools) if i % 2 else tools):
            text = run(src, meter, tools[name], "space", "--include-ignored", "--json")
            report, data = text.rsplit("\n", 1)
            ms, rss, writes = json.loads(data)
            doc = json.loads(report)
            require(doc["complete"] and doc["worktrees"] == 4 and writes == 0, "failed or wrote blocks")
            require(doc["matched_bytes"] == expected, "estimate disagrees with extent union")
            amounts = [row["matched_bytes"] for row in doc["repositories"][0]["worktrees"]]
            if before is None:
                before = amounts
            require(before == amounts, "unstable per-tree predictions")
            samples.append([name, ms, rss])
    results = {}
    for name, binary in tools.items():
        rows = [s for s in samples if s[0] == name]
        results[name] = dict(median_ms=round(statistics.median(r[1] for r in rows), 3),
                             peak_kib_median=statistics.median(r[2] for r in rows),
                             files_read=observed_files(binary, src, paths[-1].parent, 1, ["--include-ignored"]))
    require(initial == stamp(paths) and unique(paths) == allocated, "survey changed files")
    return dict(phase=phase, matched_bytes=expected, per_tree=before, tools=results, samples=samples)


def fixture(root, tools, meter, count, length):
    root.mkdir()
    src = seed(root, [])
    trees = [root / f"review-{i}" for i in range(4)]
    paths = []
    for i, tree in enumerate(trees):
        run(src, "git", "worktree", "add", "--detach", "-q", tree)
        (tree / "build").mkdir()
        for j in range(count):
            path = tree / "build" / f"{i}-{j:04}.o"
            path.write_bytes(payload(("rescan", j), length))
            paths.append(path)
    require(len(set(map(inode, paths))) == len(paths), "shared inode")
    require(unique(paths) == length * len(paths), "expected independent files")
    before = stamp(paths)
    phases = [measure(meter, tools, src, paths, count, "private")]
    run(src, tools["btree"], "compact", "--pool", *trees, "--artifacts=build", "--apply")
    require(all(a[:4] == b[:4] and a[5:] == b[5:] for a, b in zip(before, stamp(paths))),
            "remap changed contents, identity or modification time")
    phases.append(measure(meter, tools, src, paths, count, "shared"))
    # Create private, equal bytes again. This should not force a read
    # of every already-shared destination in the fourth checkout.
    for path in paths[3 * count::8]:
        with path.open("r+b") as f:
            block = f.read(4096)
            f.seek(0)
            require(f.write(block) == len(block) == 4096, "short edit")
    phases.append(measure(meter, tools, src, paths, count, "edited"))
    require(all(a[:3] == b[:3] and a[5:] == b[5:] for a, b in zip(before, stamp(paths))),
            "identical rewrites changed content or identity")
    require(all(not run(tree, "git", "--no-optional-locks", "status", "--porcelain")
                for tree in [src, *trees]), "changed Git status")
    return dict(files_per_tree=count, file_bytes=length, phases=phases)


def benchmark(tools, parent):
    require(run(parent, "stat", "-f", "-c", "%T", ".") == "btrfs", "use Btrfs")
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-rescan-", dir=parent)).resolve()
    print("Retained fixture:", root, file=sys.stderr)
    ENV.update(XDG_CONFIG_HOME=str(root / "xdg"), GIT_OPTIONAL_LOCKS="0", TMPDIR=str(root))
    meter = root / "meter"
    run(root, *shlex.split(os.environ.get("CC", "cc")), "-O2", "-Wall", "-Wextra", "-Werror",
        Path(__file__).resolve().with_name("meter.c"), "-o", meter)
    results = {}
    for label, count, length in (("large", 16, 4 << 20), ("small", 1536, 8192)):
        results[label] = fixture(root / label, tools, meter, count, length)
        print(label, "verified", file=sys.stderr)
    return dict(host=platform.platform(), git=run(root, "git", "--version"),
                binaries={n: digest(p.read_bytes()).hex() for n, p in tools.items()},
                columns=["tool", "wall_ms", "peak_process_kib"], fixtures=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--parent", type=Path, required=True)
    args = parser.parse_args()
    tools = {"previous": args.baseline.resolve(strict=True), "btree": args.binary.resolve(strict=True)}
    print(json.dumps(benchmark(tools, args.parent.resolve(strict=True)), indent=2))
