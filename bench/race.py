#!/usr/bin/env python3
"""Compare fresh detached worktree lifecycles. Retain sources; never force-remove a tree."""
import argparse
from itertools import permutations
import json
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
import time

from run import ENV, digest, payload, require, run, seed, verify


def timed(fn, *args):
    start = time.perf_counter_ns()
    result = fn(*args)
    return result, round((time.perf_counter_ns() - start) / 1e6, 3)


def apply_blocks(tree, blocks):
    for name, (offset, data) in blocks.items():
        with (tree / name).open("r+b") as f:
            f.seek(offset)
            require(f.write(data) == len(data), "short write")


def trial(root, binary, tools):
    source = seed(root)
    rev = run(source, "git", "rev-parse", "HEAD")
    original = {p: digest((source / p).read_bytes()) for p in run(source, "git", "ls-files").splitlines()}
    before, after, changed = {}, {}, original.copy()
    for i in range(16):
        name = f"data/{4*i:02}.bin"
        offset = 4096 * (i + 1)
        data = bytearray((source / name).read_bytes())
        before[name] = offset, bytes(data[offset:offset+4096])
        block = payload(f"race-{i}", 4096)
        after[name] = offset, block
        data[offset:offset+4096] = block
        changed[name] = digest(data)
    verify(source, rev, original)
    commands = {
        "Git": (["git", "worktree", "add", "--detach"], ["git", "worktree", "remove"]),
        "git twig": (["git", "twig", "new", "--detach"], ["git", "twig", "remove"]),
        "btree": ([binary, "add"], [binary, "wt", "remove"]),
    }
    results = {tool: [] for tool in tools}
    orders = list(permutations(tools))
    for n, order in enumerate(orders):
        for tool in order:
            create, remove = commands[tool]
            path = root / f"cycle-{n}-{tools.index(tool)}"
            args = [*create, path, "HEAD"]
            if tool == "btree":
                args.append("--linked")
            created, add = timed(run, source, *args)
            status, ready = timed(run, path, "git", "status", "--porcelain")
            require(not status, f"dirty checkout: {status}")
            require(path.is_dir() and not path.is_symlink() and (path / ".git").is_file(), "not linked")
            require(run(path, "git", "rev-parse", "--show-toplevel") == str(path), "redirected worktree")
            verify(path, rev, original, clean=False)
            _, edit = timed(apply_blocks, path, after)
            verify(path, rev, changed, clean=False)
            verify(source, rev, original)
            _, restore = timed(apply_blocks, path, before)
            verify(path, rev, original)
            require(run(path, "git", "rev-parse", "--path-format=absolute", "--git-common-dir")
                    == str(source / ".git"), "unexpected registry")
            require(not run(path, "git", "status", "--porcelain", "--ignored"), "untracked or ignored data")
            _, retire = timed(run, source, *remove, path)
            require(not path.exists() and str(path) not in run(source, "git", "worktree", "list", "--porcelain"),
                    "worktree or registration remains")
            sample = dict(create_ms=add, status_ms=ready, edit_ms=edit, restore_ms=restore, remove_ms=retire)
            sample["total_ms"] = round(sum(sample.values()), 3)
            sample["ready_ms"] = round(add + ready, 3)
            if tool == "btree":
                sample["clone_report"] = created.splitlines()[-1]
            results[tool].append(sample)
            print(n+1, tool, sample, file=sys.stderr)
    verify(source, rev, original)
    return dict(host=platform.platform(), filesystem=run(root, "stat", "-f", "-c", "%T", "."),
                git=run(root, "git", "--version"), twig=run(root, "git", "twig", "--version"),
                btree=run(root, binary, "--version"), binary_sha256=digest(binary.read_bytes()).hex(),
                fixture=rev, mib=64, edits=len(after), files=len(original), order=orders,
                results=[dict(name=t, cycles=s, elapsed_ms=round(sum(x['total_ms'] for x in s), 3),
                              medians={k: round(statistics.median(x[k] for x in s), 3)
                                       for k in s[0] if k.endswith('_ms')})
                         for t, s in results.items()])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--parent", type=Path, default=Path.cwd())
    args = parser.parse_args()
    root = Path(tempfile.mkdtemp(dir=args.parent.resolve(strict=True), prefix="bloodtrees-race-"))
    print(f"Retained source: {root}", file=sys.stderr)
    ENV["XDG_CONFIG_HOME"] = str(root / "isolated-config")
    print(json.dumps(trial(root, args.binary.absolute(), ["Git", "git twig", "btree"]), indent=2))
