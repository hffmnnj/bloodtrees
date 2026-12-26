#!/usr/bin/env python3
"""Measure unique extents across the primary and three linked Btrfs checkouts."""

import argparse
import fcntl
import json
import os
import platform
import re
import struct
import sys
import tempfile
from pathlib import Path

from run import ENV, digest, payload, require, run, seed


def ranges(path):
    # FIEMAP offsets are filesystem-relative. Only include allocated,
    # unencoded data. Multiple names for the same range count just once.
    with path.open("rb") as stream:
        os.fsync(stream.fileno())
        start = 0
        while True:
            buf = bytearray(32 + 64 * 56)
            struct.pack_into("=QQIIII", buf, 0, start, 2**64 - 1 - start, 0, 0, 64, 0)
            fcntl.ioctl(stream, 0xC020660B, buf)  # FS_IOC_FIEMAP
            count = struct.unpack_from("=I", buf, 20)[0]
            if not count:
                return
            for i in range(count):
                logical, physical, size, flags = struct.unpack_from("=QQQ16xI", buf, 32 + i * 56)
                require(logical >= start and size > 0, "invalid extent order")
                start = logical + size
                if flags & 0x200:  # inline
                    continue
                require(not flags & ~0x2001, f"cannot count FIEMAP flags {flags:#x}")
                yield physical, physical + size
            if flags & 1:
                return


def unique(files):
    end = total = 0
    for a, b in sorted(extent for path in files for extent in ranges(path)):
        total += max(0, b - max(end, a))
        end = max(end, b)
    return total


def measure(binary, root):
    ENV["XDG_CONFIG_HOME"] = str(root / "isolated-config")
    require(run(root, "stat", "-f", "-c", "%T", ".") == "btrfs", "requires Btrfs")
    files = [(f"data/common/{i}", f"common-{i}", 1 << 20) for i in range(8)]
    files += [(f"data/small/{i}", f"small-{i}", 3072) for i in range(16)]
    source = seed(root, files)
    primary = run(source, "git", "rev-parse", "HEAD")
    siblings = []
    commits = []
    for i in range(3):
        if i:
            run(source, "git", "mv", f"branch-{i - 1}", f"branch-{i}")
        else:
            folder = source / "branch-0"
            folder.mkdir()
            for n in range(8):
                (folder / str(n)).write_bytes(payload(f"branch-{n}", 1 << 20))
            run(source, "git", "add", "branch-0")
        # Same path, three distinct Git objects and no primary donor.
        (source / "variants").write_bytes(payload(f"header-{i}", 4096) + payload("body", (1 << 20) - 4096))
        run(source, "git", "add", "variants")
        run(
            source,
            "git",
            "-c",
            "user.name=Bench",
            "-c",
            "user.email=bench@example.invalid",
            "commit",
            "-qm",
            f"branch {i}",
        )
        commits.append(run(source, "git", "rev-parse", "HEAD"))
        dst = root / f"sibling-{i}"
        run(source, "git", "worktree", "add", "--detach", dst, "HEAD")
        siblings.append(dst)
    # This is a fresh fixture. Return only the clean primary to the first commit.
    require(not run(source, "git", "status", "--porcelain"), "dirty fixture")
    run(source, "git", "switch", "--detach", primary)
    for i in (1, 2):
        with (siblings[i] / f"branch-{i}/0").open("r+b") as stream:
            stream.seek(4096 * i)
            stream.write(payload(f"edit-{i}", 4096))
    paths = [tree / name for tree in [source, *siblings] for name in run(tree, "git", "ls-files").splitlines()]

    def snapshot():
        stamps = []
        for p in paths:
            st = p.stat()
            require(st.st_nlink == 1 and not p.is_symlink(), "unexpected link")
            stamps.append((st.st_ino, st.st_mtime_ns, digest(p.read_bytes())))
        return stamps, [run(tree, "git", "status", "--porcelain") for tree in [source, *siblings]]

    identity = snapshot()
    initial = unique(paths)
    for tree in siblings:
        run(tree, binary, "compact", "--apply")
    baseline = unique(paths)
    require(identity == snapshot(), "primary-only compaction changed checkout")
    pool = [binary, "compact", "--pool", *siblings]
    preview = run(source, *pool)
    predicted = int(re.search(r"Preview only: (\d+) matching private bytes", preview)[1])
    require(unique(paths) == baseline and identity == snapshot(), "preview changed checkout")
    applied = run(source, *pool, "--apply")
    remapped = int(re.search(r"Remapped (\d+) matching private bytes", applied)[1])
    final = unique(paths)
    require(identity == snapshot(), "pool changed checkout")
    require(initial > baseline > final, "no incremental sharing")
    require(predicted == remapped == baseline - final, "preview differs from extent union")
    # Two renamed sets (minus one dirty block each), two variant bodies
    # and 48 allocated sub-4KiB files that ordinary compact skips.
    require(remapped == 2 * (9 * 2**20 - 2 * 4096) + 48 * 4096, "unexpected remap coverage")
    require("Preview only: 0 matching private bytes" in run(source, *pool), "not idempotent")

    # The seed ignores build/. Install the same four files at different
    # depths, with one locally patched block in the last checkout.
    packages = []
    for i, tree in enumerate(siblings):
        folder = tree / "build" / ("nested/" * i) / "node_modules" / "example"
        folder.mkdir(parents=True)
        for n in range(4):
            path = folder / f"lib{n}.bin"
            path.write_bytes(payload(f"lib-{n}", 1 << 20))
            packages.append(path)
    with packages[-1].open("r+b") as stream:
        stream.write(payload("patch", 4096))
    package_stamps = [(p.stat().st_ino, digest(p.read_bytes())) for p in packages]
    before = unique(packages)
    require("Preview only: 0 matching private bytes" in run(source, *pool), "ignored files in tracked pool")
    deps = [*pool, "--dependencies"]
    estimate = int(re.search(r"Preview only: (\d+) matching private bytes", run(source, *deps))[1])
    require(unique(packages) == before, "dependency preview changed extents")
    applied = int(re.search(r"Remapped (\d+) matching private bytes", run(source, *deps, "--apply"))[1])
    after = unique(packages)
    require(estimate == applied == before - after == 8 * 2**20 - 4096, "wrong dependency savings")
    require(package_stamps == [(p.stat().st_ino, digest(p.read_bytes())) for p in packages], "changed package")
    require(identity == snapshot() and unique(paths) == final, "dependency pass changed tracked files")

    # Cargo names each session separately. The next graph is larger
    # and differs by one block within the common prefix.
    graphs = []
    for i, tree in enumerate(siblings):
        folder = tree / "build/target/debug/incremental/example"
        original = payload(f"graph-{i}", 2 << 20)
        changed = payload(f"patch-{i}", 4096) + original[4096:] + payload(f"extra-{i}", 512 << 10)
        for j, data in enumerate([original, changed]):
            path = folder / f"session-{j}" / "dep-graph.bin"
            path.parent.mkdir(parents=True)
            path.write_bytes(data)
            graphs.append(path)
    graph_stamps = [(p.stat().st_ino, p.stat().st_mtime_ns, digest(p.read_bytes())) for p in graphs]
    graph_before = unique(graphs)
    require("Preview only: 0 matching private bytes" in run(source, *deps), "cache in dependency pool")
    artifacts = [*pool, "--artifacts"]
    expected = int(re.search(r"Preview only: (\d+) matching private bytes", run(source, *artifacts))[1])
    require(unique(graphs) == graph_before, "artifact preview changed extents")
    actual = int(re.search(r"Remapped (\d+) matching private bytes", run(source, *artifacts, "--apply"))[1])
    graph_after = unique(graphs)
    require(expected == actual == graph_before - graph_after == 3 * (2**21 - 4096), "cache sharing")
    require(
        graph_stamps == [(p.stat().st_ino, p.stat().st_mtime_ns, digest(p.read_bytes())) for p in graphs],
        "cache identity changed",
    )
    require("Preview only: 0 matching private bytes" in run(source, *artifacts), "second cache preview")
    require(identity == snapshot() and unique(paths) == final and unique(packages) == after, "scope overlap")
    return dict(
        host=platform.platform(),
        git=run(root, "git", "--version"),
        binary_sha256=digest(binary.read_bytes()).hex(),
        primary=primary,
        siblings=commits,
        tracked_paths=len(paths),
        dirty_blocks=2,
        initial_unique_bytes=initial,
        after_primary_bytes=baseline,
        after_pool_bytes=final,
        incremental_preview_bytes=predicted,
        incremental_remapped_bytes=remapped,
        dependencies=dict(
            files=len(packages),
            before_bytes=before,
            after_bytes=after,
            preview_bytes=estimate,
            remapped_bytes=applied,
        ),
        artifacts=dict(
            files=len(graphs),
            before_bytes=graph_before,
            after_bytes=graph_after,
            preview_bytes=expected,
            remapped_bytes=actual,
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--parent", type=Path, default=Path.cwd())
    args = parser.parse_args()
    root = Path(tempfile.mkdtemp(dir=args.parent.resolve(strict=True), prefix="bloodtrees-pool-"))
    print(f"Retained test checkouts: {root}", file=sys.stderr)
    print(json.dumps(measure(args.binary.absolute(), root), indent=2))
