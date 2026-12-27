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

from run import ENV, digest, exclusive, payload, require, run, seed, verify


def timed(fn, *args):
    start = time.perf_counter_ns()
    result = fn(*args)
    return result, round((time.perf_counter_ns() - start) / 1e6, 3)


def apply_blocks(tree, blocks):
    for name, (offset, data) in blocks.items():
        with (tree / name).open("r+b") as f:
            f.seek(offset)
            require(f.write(data) == len(data), "short write")


def seed_profile(root, profile):
    if profile == "bloodtrees":
        checkout = root / "source"
        revision = "b155bd783d7e0699ff429400bbc260a207856c2e"
        run(root, "git", "clone", "--no-local", "-q", "--no-checkout", "--", Path.cwd(), checkout)
        run(checkout, "git", "checkout", "-q", "--detach", revision)
        require(run(checkout, "git", "rev-parse", "HEAD") == revision, "wrong project checkout")
        require(len(run(checkout, "git", "ls-files").splitlines()) == 237, "not the whole project")
        return checkout
    if profile == "large":
        return seed(root)
    if profile == "medium":
        sizes = {f"data/{i:03}.bin": 32 * 1024 for i in range(128)}
    else:
        sizes = {f"data/{d:02}/{i:02}.bin": 500 for d in range(16) for i in range(64)}
        if profile == "mixed":
            sizes.update({f"data/large/{i:02}.bin": 1024**2 for i in range(8)})
    return seed(root, [(name, name, size) for name, size in sizes.items()])


def filesystem(root):
    if sys.platform == "win32":
        import ctypes
        volume = ctypes.create_unicode_buffer(32768)
        fs = ctypes.create_unicode_buffer(256)
        api = ctypes.windll.kernel32
        if (api.GetVolumePathNameW(str(root), volume, len(volume))
                and api.GetVolumeInformationW(volume, None, 0, None, None, None, fs, len(fs))):
            return fs.value
        return "unknown"
    if sys.platform == "darwin":
        import plistlib
        device = run(root, "df", "-P", ".").splitlines()[-1].split()[0]
        info = subprocess.run(["diskutil", "info", "-plist", device], capture_output=True, timeout=30)
        return plistlib.loads(info.stdout).get("FilesystemType", "unknown") if not info.returncode else "unknown"
    return run(root, "stat", "-f", "-c", "%T", ".")


def planned_edits(profile, sizes):
    if profile == "bloodtrees":
        names = sorted(n for n in sizes if n.endswith(".blood") or
                       (n.startswith("native/") and n.endswith(".c")))
    elif profile == "large":
        names = [f"data/{4 * i:02}.bin" for i in range(16)]
    elif profile == "small":
        names = [f"data/{directory:02}/00.bin" for directory in range(16)]
    elif profile == "medium":
        names = [f"data/{8 * i:03}.bin" for i in range(16)]
    else:  # mixed: 8 small files plus all 8 large files
        names = ([f"data/{directory:02}/00.bin" for directory in range(8)]
                 + [f"data/large/{i:02}.bin" for i in range(8)])
    edits = []
    for i, name in enumerate(names):
        size = sizes[name]
        length = min(size, 4096)
        offset = min(4096 * (i + 1), size - length)
        require(0 <= offset and offset + length <= size, f"edit out of bounds: {name}")
        edits.append((name, offset, length))
    require(len(edits) == 16 and len({name for name, _, _ in edits}) == 16,
            "edit plan must name 16 distinct files")
    return edits


def trial(root, binary, tools, profile="large", copy=False, space_only=False):
    source = seed_profile(root, profile)
    rev = run(source, "git", "rev-parse", "HEAD")
    original = {p: digest((source / p).read_bytes()) for p in run(source, "git", "ls-files").splitlines()}
    sizes = {p: (source / p).stat().st_size for p in original}
    tracked_bytes = sum(sizes.values())
    data_bytes = sum(size for name, size in sizes.items() if name.startswith("data/"))
    if profile == "bloodtrees":
        data_bytes = tracked_bytes
    mib = data_bytes // 1024**2 if data_bytes % 1024**2 == 0 else data_bytes / 1024**2
    before, after, changed = {}, {}, original.copy()
    for i, (name, offset, length) in enumerate(planned_edits(profile, sizes)):
        data = bytearray((source / name).read_bytes())
        before[name] = offset, bytes(data[offset:offset+length])
        block = payload(f"race-{i}", length)
        after[name] = offset, block
        data[offset:offset+length] = block
        changed[name] = digest(data)
    edit_bytes = sum(len(block) for _, block in after.values())
    verify(source, rev, original)
    commands = {
        "Git": (["git", "worktree", "add", "--detach"], ["git", "worktree", "remove"]),
        "Git (4 workers)": (["git", "-c", "checkout.workers=4", "-c", "checkout.thresholdForParallelism=16",
                             "worktree", "add", "--detach"],
                            ["git", "worktree", "remove"]),
        "git twig": (["git", "twig", "new", "--detach"], ["git", "twig", "remove"]),
        "btree": ([binary, "add"], [binary, "wt", "remove"]),
    }

    def creation(tool, path):
        args = [*commands[tool][0], path, "HEAD"]
        if tool == "btree":
            args.append("--linked")
            if copy:
                args.append("--copy")
        return args

    def report(**results):
        return dict(host=platform.platform(), filesystem=filesystem(root), git=run(root, "git", "--version"),
                    twig=run(root, "git", "twig", "--version") if "git twig" in tools else None,
                    btree=run(root, binary, "--version"), binary_sha256=digest(binary.read_bytes()).hex(),
                    fixture=rev, mib=mib, profile=profile, bytes=tracked_bytes,
                    data_bytes=data_bytes, edit_bytes=edit_bytes, copy=copy,
                    edits=len(after), files=len(original), **results)

    if space_only:
        # Flushing for extent accounting changes the workload. Never mix
        # this pass into a timing sample or let it warm a timed checkout.
        require(filesystem(root) == "btrfs", "--space-only needs Btrfs")
        measurements = []
        for i, tool in enumerate(tools):
            path = root / f"space-{i}"
            run(source, *creation(tool, path))
            require((path / ".git").is_file() and not path.is_symlink(), "not a linked checkout")
            verify(path, rev, original)
            files = [path / name for name in original]
            initial = exclusive(files)
            apply_blocks(path, after)
            verify(path, rev, changed, clean=False)
            verify(source, rev, original)
            edited = exclusive(files)
            measurements.append(dict(name=tool, before_bytes=initial, after_bytes=edited))
        return report(exclusive_workfiles=measurements)

    results = {tool: [] for tool in tools}
    orders = list(permutations(tools)) * (3 if len(tools) == 2 else 1)
    for n, order in enumerate(orders):
        for tool in order:
            _, remove = commands[tool]
            path = root / f"cycle-{n}-{tools.index(tool)}"
            created, add = timed(run, source, *creation(tool, path))
            status, ready = timed(run, path, "git", "status", "--porcelain")
            require(not status, f"dirty checkout: {status}")
            require(path.is_dir() and not path.is_symlink() and (path / ".git").is_file(), "not linked")
            require(path.samefile(run(path, "git", "rev-parse", "--show-toplevel")), "redirected worktree")
            require(not run(path, "git", "branch", "--show-current"), "checkout is not detached")
            verify(path, rev, original, clean=False)
            _, edit = timed(apply_blocks, path, after)
            verify(path, rev, changed, clean=False)
            verify(source, rev, original)
            _, restore = timed(apply_blocks, path, before)
            verify(path, rev, original)
            registry = run(path, "git", "rev-parse", "--path-format=absolute", "--git-common-dir")
            require((source / ".git").samefile(registry), "unexpected registry")
            require(not run(path, "git", "status", "--porcelain", "--ignored"), "untracked or ignored data")
            _, retire = timed(run, source, *remove, path)
            entries = run(source, "git", "worktree", "list", "--porcelain", "-z").split("\0")
            require(not path.exists() and not path.is_symlink()
                    and [Path(e[9:]) for e in entries if e.startswith("worktree ")] == [source],
                    "worktree or registration remains")
            sample = dict(create_ms=add, status_ms=ready, edit_ms=edit, restore_ms=restore, remove_ms=retire)
            sample["total_ms"] = round(sum(sample.values()), 3)
            sample["ready_ms"] = round(add + ready, 3)
            if tool == "btree":
                sample["clone_report"] = created.splitlines()[-1]
            results[tool].append(sample)
            print(n+1, tool, sample, file=sys.stderr)
    verify(source, rev, original)
    return report(order=orders,
                  results=[dict(name=t, cycles=s, elapsed_ms=round(sum(x['total_ms'] for x in s), 3),
                                medians={k: round(statistics.median(x[k] for x in s), 3)
                                         for k in s[0] if k.endswith('_ms')})
                           for t, s in results.items()])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--parent", type=Path, default=Path.cwd())
    parser.add_argument("--profile", choices=["large", "small", "medium", "mixed", "bloodtrees"], default="large")
    parser.add_argument("--copy", action="store_true",
                        help="pass --copy to btree --linked (fallback measurement)")
    parser.add_argument("--space-only", action="store_true",
                        help="measure exclusive Btrfs working-file bytes instead of timing; retain edited trees")
    opponents = parser.add_mutually_exclusive_group()
    opponents.add_argument("--git-only", action="store_true", help="alternate Git and btree, without git twig")
    opponents.add_argument("--parallel-git", action="store_true",
                           help="compare against Git with four checkout workers instead of git twig")
    opponents.add_argument("--all-tools", action="store_true",
                           help="include both git twig and four-worker Git in a --space-only run")
    args = parser.parse_args()
    if args.all_tools and not args.space_only:
        parser.error("--all-tools requires --space-only")
    root = Path(tempfile.mkdtemp(dir=args.parent.resolve(strict=True), prefix="bloodtrees-race-"))
    print(f"Retained source: {root}", file=sys.stderr)
    ENV["XDG_CONFIG_HOME"] = str(root / "isolated-config")
    tools = ["Git", "btree"] if args.git_only else ["Git", "Git (4 workers)" if args.parallel_git else "git twig", "btree"]
    if args.all_tools:
        tools = ["Git", "Git (4 workers)", "git twig", "btree"]
    print(json.dumps(trial(root, args.binary.absolute(), tools, args.profile, args.copy, args.space_only), indent=2))
