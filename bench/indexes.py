#!/usr/bin/env python3
"""Compare equivalent full and cone checkouts, including Git's private index."""
import argparse
import itertools
import json
import os
from pathlib import Path
import platform
import shlex
import statistics
import struct
import sys
import tempfile
import time

from run import ENV, digest, exclusive, require, run, seed

TOOLS = ("git-compact", "btree", "btree-compact")
FIELDS = ("create_ms", "status_ms", "ready_ms", "remove_ms", "cycle_ms", "maxrss_kib", "output_blocks")


def setup(root, sparse):
    groups, width = (256, 256) if sparse else (16, 128)
    files = [(f"data/product-{g:03}/src/generated/components/assets/section-{i:04}.bin",
              f"{g}:{i}", 4096 if not sparse or not g else 256)
             for g in range(groups) for i in range(width)]
    src = seed(root, files)
    cone = ["data/product-000"] if sparse else []
    selected = {}
    for path in run(src, "git", "ls-files").splitlines():
        if not cone or "/" not in path or path.startswith(cone[0] + "/"):
            with (src / path).open("rb") as f:
                os.fsync(f.fileno())
                selected[path] = digest(f.read())
    return src, cone, selected, len(files) + 33


def commands(src, dest, tool, binary, cone):
    if tool != "git-compact":
        args = [binary, "add", dest, "--linked"]
        if cone:
            args += ["--only", *cone]
        if tool == "btree-compact":
            args.append("--compact-index")
        return [(src, args)]
    git = ["git", "-c", "index.version=4", "-c", "checkout.workers=4",
           "-c", "checkout.thresholdForParallelism=16"]
    add = [*git, "worktree", "add", "-q", "--detach"]
    if not cone:
        return [(src, [*add, dest, "HEAD"])]
    return [(src, [*add, "--no-checkout", dest, "HEAD"]),
            (dest, [*git, "sparse-checkout", "set", "--cone", "--sparse-index", "--", *cone]),
            (dest, [*git, "read-tree", "-mu", "HEAD"])]


def check(src, dest, rev, selected, count, sparse, compact):
    require(dest.parent == src.parent and dest.resolve() == dest and (dest / ".git").is_file()
            and not (dest / ".git").is_symlink(), "unexpected worktree")
    common = run(dest, "git", "rev-parse", "--path-format=absolute", "--git-common-dir")
    require((src / ".git").samefile(common) and run(dest, "git", "rev-parse", "HEAD") == rev, "wrong checkout")
    require(not run(dest, "git", "branch", "--show-current"), "not detached")
    run(dest, "git", "diff", "--cached", "--quiet", "HEAD", "--")
    require(not run(dest, "git", "status", "--porcelain", "--ignored"), "unexpected edits")
    actual = {p.relative_to(dest).as_posix() for p in dest.rglob("*") if not p.is_dir()}
    require(actual == selected.keys() | {".git"}, "wrong selection")
    for name, want in selected.items():
        f = dest / name
        require(not f.is_symlink() and f.stat().st_nlink == 1 and digest(f.read_bytes()) == want, name)
    index = Path(run(dest, "git", "rev-parse", "--absolute-git-dir")) / "index"
    with index.open("rb") as f:
        signature, version, entries = struct.unpack(">4sII", f.read(12))
    require(signature == b"DIRC" and (version == 4) == compact, "wrong index format")
    rows = run(dest, "git", "ls-files", "--sparse", "-stz").strip("\0").split("\0")
    require(entries == len(rows), "unexpected entry count")
    dirs = sum(r.startswith("S 040000 ") for r in rows)
    if sparse and compact:
        require(dirs and entries == len(selected) + dirs, "expected collapsed directories")
    else:
        require(not dirs and entries == count, "expected full index")
    return dict(version=version, entries=entries, sparse_dirs=dirs, index_bytes=index.stat().st_size,
                index_exclusive_bytes=exclusive([index]), workfile_exclusive_bytes=exclusive([dest / p for p in selected]))


def profile(root, sparse, binary):
    root.mkdir()
    src, cone, selected, count = setup(root, sparse)
    rev = run(src, "git", "rev-parse", "HEAD")
    registry = run(src, "git", "worktree", "list", "--porcelain", "-z")
    previous = digest((src / ".git/index").read_bytes())
    samples, sizes = [], {}
    for i, order in enumerate(itertools.permutations(TOOLS), 1):
        for tool in order:
            dest = root / f"test-{i}-{tool}"
            steps = commands(src, dest, tool, binary, cone)
            start = time.perf_counter()
            metrics = [json.loads(run(cwd, root.parent / "meter", *args).splitlines()[-1]) for cwd, args in steps]
            created = time.perf_counter()
            status = run(dest, "git", "status", "--porcelain")
            end = time.perf_counter()
            require(not status, status)
            sizes_now = check(src, dest, rev, selected, count, sparse, tool != "btree")
            require(sizes.setdefault(tool, sizes_now) == sizes_now, f"inconsistent storage: {sizes_now}")
            # Git can temporarily expand a sparse index during removal.
            # Keep that cost visible, separate from storage measurements.
            retire = time.perf_counter()
            run(src, "git", "worktree", "remove", "--", dest)
            removed = time.perf_counter() - retire
            require(not dest.exists() and run(src, "git", "worktree", "list", "--porcelain", "-z") == registry,
                    "registration changed")
            times = [round(1000 * x, 3) for x in (created - start, end - created, end - start,
                                                 removed, end - start + removed)]
            samples.append([i, tool, *times, max(row[1] for row in metrics), sum(row[2] for row in metrics)])
    require(digest((src / ".git/index").read_bytes()) == previous, "source index changed")
    require(not run(src, "git", "--no-optional-locks", "status", "--porcelain"), "source changed")
    require(all(digest((src / p).read_bytes()) == d for p, d in selected.items()), "source bytes changed")
    medians = {t: {k: round(statistics.median(r[j] for r in samples if r[1] == t), 3)
                   for j, k in enumerate(FIELDS, 2)} for t in TOOLS}
    print(root.name, sizes, medians, file=sys.stderr, flush=True)
    return dict(revision=rev, tracked=count, selected=len(selected), sizes=sizes, medians=medians, samples=samples)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--parent", type=Path, required=True)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    parent = args.parent.resolve(strict=True)
    require(os.geteuid() and run(parent, "stat", "-f", "-c", "%T", ".") == "btrfs", "use non-root Btrfs")
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-index-", dir=parent))
    print("Retained sources:", root, file=sys.stderr)
    ENV.update(TMPDIR=str(root), XDG_CONFIG_HOME=str(root / "isolated"))
    run(root, *shlex.split(os.environ.get("CC", "cc")), "-O2", "-Wall", "-Wextra", "-Werror",
        Path(__file__).resolve().with_name("meter.c"), "-o", root / "meter")
    print(json.dumps(dict(host=platform.platform(), git=run(root, "git", "--version"),
                          sha256=digest(binary.read_bytes()).hex(), columns=["round", "tool", *FIELDS],
                          full=profile(root / "full", False, binary),
                          cone=profile(root / "cone", True, binary)), indent=2))
