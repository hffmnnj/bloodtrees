#!/usr/bin/env python3
"""Create an API-only checkout from a UI-only sibling with a full primary."""
import argparse
import itertools
import json
import os
from pathlib import Path
import platform
import shlex
import statistics
import sys
import tempfile
import time

from indexes import FIELDS, check, commands
from pool import unique
from run import ENV, digest, payload, require, run, seed


def state(tree):
    admin = Path(run(tree, "git", "rev-parse", "--absolute-git-dir"))
    return [digest((admin / "index").read_bytes()), run(tree, "git", "rev-parse", "HEAD"),
            run(tree, "git", "--no-optional-locks", "status", "--porcelain")]


def profile(base, tools, count, size, dirty, shift=0):
    base.mkdir()
    paths = [f"data/api/block-{i:04}.bin" for i in range(count)]
    primary = seed(base, [(name, name, size) for name in paths] + [("data/ui/main.bin", "ui", 65536)])
    head = run(primary, "git", "rev-parse", "HEAD")
    expected = {name: digest((primary / name).read_bytes()) for name in [*paths, ".gitignore"]}
    ui = base / "ui"
    run(primary, tools["btree"], "add", ui, "--linked", "--only", "data/ui", "--compact-index")
    require(not (ui / "data/api").exists(), "caller should not have the requested files")
    (ui / "data/ui/main.bin").write_bytes(b"local edit")
    if shift:
        for name in paths:
            path = primary / name
            data = path.read_bytes()
            path.write_bytes(payload("insert:" + name, shift) + data if shift > 0 else data[-shift:])
    elif dirty:
        with (primary / paths[0]).open("r+b") as f:
            f.write(b"uncommitted")
    originals = [primary / name for name in paths]
    files = [digest(f.read_bytes()) for f in originals]
    before = unique(originals)
    require(before == count * (size + shift), "unexpected primary allocation")
    registry = run(primary, "git", "worktree", "list", "--porcelain", "-z")
    initial = [state(tree) for tree in (primary, ui)]
    samples, costs = [], {}
    for round_number, order in enumerate(itertools.permutations(["git-compact", *tools]), 1):
        for tool in order:
            dest = base / f"{round_number}-{tool}"
            spec = "git-compact" if tool == "git-compact" else "btree-compact"
            steps = commands(ui, dest, spec, tools.get(tool), ["data/api"])
            start = time.perf_counter()
            metrics = [json.loads(run(cwd, base.parent / "meter", *args).splitlines()[-1]) for cwd, args in steps]
            created = time.perf_counter()
            status = run(dest, "git", "status", "--porcelain")
            end = time.perf_counter()
            require(not status, "new worktree is dirty")
            costs_now = check(primary, dest, head, expected, count + 34, True, True)
            added = unique(originals + [dest / name for name in paths]) - before
            require(added == costs_now["workfile_exclusive_bytes"], "union and exclusive bytes differ")
            private = count * max(0, -shift) if shift else int(dirty) * 4096
            require(added == (private if tool == "btree" else count * size), f"{tool}: {added} private bytes")
            require(costs.setdefault(tool, costs_now) == costs_now, "storage changed between runs")
            retire = time.perf_counter()
            run(primary, "git", "worktree", "remove", "--", dest)
            removed = time.perf_counter() - retire
            require(not dest.exists() and run(primary, "git", "worktree", "list", "--porcelain", "-z") == registry,
                    "registration changed")
            durations = [round(1000 * seconds, 3) for seconds in
                         (created - start, end - created, end - start, removed, end - start + removed)]
            samples.append([round_number, tool, *durations, max(row[1] for row in metrics), sum(row[2] for row in metrics)])
    require([state(tree) for tree in (primary, ui)] == initial and [digest(f.read_bytes()) for f in originals] == files,
            "primary or caller changed")
    require((ui / "data/ui/main.bin").read_bytes() == b"local edit" and not (ui / "data/api").exists(), "UI changed")
    medians = {tool: {k: round(statistics.median(row[i] for row in samples if row[1] == tool), 3)
                      for i, k in enumerate(FIELDS, 2)} for tool in costs}
    print(base.name, costs, medians, file=sys.stderr, flush=True)
    return dict(revision=head, files=count, bytes_per_file=size, dirty_primary=dirty, primary_prefix_delta=shift,
                sizes=costs, medians=medians, samples=samples)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--parent", type=Path, required=True)
    parser.add_argument("--shifted", action="store_true", help="insert or remove one page in every primary file")
    args = parser.parse_args()
    parent = args.parent.resolve(strict=True)
    require(os.geteuid() and run(parent, "stat", "-f", "-c", "%T", ".") == "btrfs", "use non-root Btrfs")
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-cones-", dir=parent))
    print("Retained sources:", root, file=sys.stderr)
    ENV.update(TMPDIR=str(root), XDG_CONFIG_HOME=str(root / "isolated"))
    tools = {"previous": args.baseline.resolve(strict=True), "btree": args.binary.resolve(strict=True)}
    run(root, *shlex.split(os.environ.get("CC", "cc")), "-O2", "-Wall", "-Wextra", "-Werror",
        Path(__file__).resolve().with_name("meter.c"), "-o", root / "meter")
    results = (dict(insert=profile(root / "insert", tools, 128, 32768, True, 4096),
                    remove=profile(root / "remove", tools, 128, 16384, True, -4096))
               if args.shifted else
               dict(large=profile(root / "large", tools, 24, 2 << 20, False),
                    dirty=profile(root / "dirty", tools, 512, 16384, True)))
    print(json.dumps(dict(host=platform.platform(), git=run(root, "git", "--version"),
                          binaries={name: digest(exe.read_bytes()).hex() for name, exe in tools.items()},
                          columns=["round", "tool", *FIELDS], **results), indent=2))
