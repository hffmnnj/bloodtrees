#!/usr/bin/env python3
"""Compare real checkout commands on Btrfs. Fixtures are retained for inspection."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
import time


ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
ENV.update(LC_ALL="C", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
           GIT_ATTR_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
           GIT_AUTHOR_DATE="2000-01-01T00:00:00 +0000", GIT_COMMITTER_DATE="2000-01-01T00:00:00 +0000")


def run(cwd, *args):
    return subprocess.check_output(args, cwd=cwd, env=ENV, text=True, timeout=300).strip()


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def payload(key, length):
    return hashlib.shake_256(f"bloodtrees-v1:{key}".encode()).digest(length)


def seed(root):
    source = root / "source"
    run(root, "git", "init", "-q", "-b", "bench", source)
    (source / "data").mkdir()
    (source / "src").mkdir()
    for i in range(64):
        (source / f"data/{i:02}.bin").write_bytes(payload(i, 1024**2))
    for i in range(32):
        (source / f"src/{i:02}.txt").write_text(f"fixture {i}\n")
    (source / ".gitignore").write_text("build/\n")
    run(source, "git", "add", "--", "data", "src", ".gitignore")
    run(source, "git", "-c", "user.name=Benchmark", "-c", "user.email=bench@example.invalid",
        "commit", "-qm", "seed")
    (source / "build").mkdir()
    (source / "build/output").write_bytes(payload("ignored", 163840))
    return source


def digest(data):
    return hashlib.sha256(data).digest()


def verify(tree, revision, expected, *, clean=True):
    require(run(tree, "git", "rev-parse", "HEAD") == revision, f"{tree}: wrong HEAD")
    if clean:
        require(not run(tree, "git", "status", "--porcelain"), f"{tree}: dirty checkout")
    require(set(run(tree, "git", "ls-files").splitlines()) == expected.keys(), "tracked set changed")
    for name, want in expected.items():
        path = tree / name
        require(not path.is_symlink() and path.stat().st_nlink == 1, f"unsafe link: {path}")
        require(digest(path.read_bytes()) == want, f"contents changed: {path}")


def exclusive(files):
    # du counts each inode even if another path is a hardlink. Callers
    # omit those files first. Inline Btrfs data can show as zero.
    for path in files:
        with path.open("rb") as f:
            os.fsync(f.fileno())
    lines = run("/", "btrfs", "filesystem", "du", "--raw", "-s", *files).splitlines()
    require(lines[0].split()[:2] == ["Total", "Exclusive"], "unknown btrfs du format")
    rows = {Path(name): int(size) for _, size, _, name in (line.split(maxsplit=3) for line in lines[1:])}
    require(rows.keys() == set(files), "incomplete extent measurement")
    return sum(rows.values())


def inode(path):
    st = path.stat()
    return st.st_dev, st.st_ino


def measure(tree, tracked, source_inodes):
    admin = Path(run(tree, "git", "rev-parse", "--absolute-git-dir"))
    files = [p for p in admin.rglob("*") if p.is_file()]
    if (tree / ".git").is_file():
        files.append(tree / ".git")  # linked worktree pointer
    private = [p for p in files if inode(p) not in source_inodes]
    return {"workfile_bytes": exclusive([tree / name for name in tracked]),
            "git_bytes": exclusive(private), "shared_git_files": len(files) - len(private)}


def different_revision(binary, root, source, revision, original):
    # A dense changed prefix can exhaust a depth-first search's budget long
    # before it reaches the unchanged suffix. Also try one scattered block.
    edits = {"data/00.bin": (0, 256 * 1024), "data/01.bin": (233 * 4096, 4096)}
    changed = original.copy()
    for name, (offset, length) in edits.items():
        with (source / name).open("r+b") as f:
            f.seek(offset)
            require(f.write(payload(name, length)) == length, "short write")
        changed[name] = digest((source / name).read_bytes())
    run(source, "git", "-c", "user.name=Benchmark", "-c", "user.email=bench@example.invalid",
        "commit", "-qm", "new revision", "--", *edits)
    head = run(source, "git", "rev-parse", "HEAD")
    result = {"changed_bytes": sum(n for _, n in edits.values()), "source_commit": head}
    for mode, cmd in [("git", ["git", "worktree", "add", "-q", "--detach"]),
                      ("linked", [binary, "add"]), ("standalone", [binary, "add"])]:
        tree = root / f"previous-{mode}"
        run(source, *cmd, tree, revision, *(["--linked"] if mode == "linked" else []))
        verify(tree, revision, original)
        verify(source, head, changed)
        result[mode] = exclusive([tree / name for name in edits])
    return result


def benchmark(binary, parent):
    require(run(parent, "stat", "-f", "-c", "%T", ".") == "btrfs", "choose a Btrfs --parent")
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-bench-", dir=parent))
    print(f"Retained fixture: {root}", file=sys.stderr)
    ENV["XDG_CONFIG_HOME"] = str(root / "isolated-config")
    source = seed(root)
    revision = run(source, "git", "rev-parse", "HEAD")
    original = {p: digest((source / p).read_bytes()) for p in run(source, "git", "ls-files").splitlines()}
    source_inodes = {inode(p) for p in (source / ".git").rglob("*") if p.is_file()}
    verify(source, revision, original)
    commands = {
        "git": ["git", "worktree", "add", "-q", "--detach"],
        "compatible": [binary, "worktree", "add", "-q", "--detach"],
        "linked": [binary, "add"],
        "standalone": [binary, "add"],
    }
    samples = []
    for n in range(4):
        order = list(commands)[n:] + list(commands)[:n]
        pair = {}
        for tool in order:
            tree = root / f"{tool}-{n}"
            command = [*commands[tool], tree]
            if tool == "linked":
                command.append("--linked")
            start = time.perf_counter_ns()
            run(source, *command)
            elapsed = time.perf_counter_ns() - start
            verify(tree, revision, original)
            require((tree / ".git").is_dir() == (tool == "standalone"), "wrong Git ownership")
            require(not (tree / "build").exists(), "ignored build output copied")
            pair[tree] = original
            before = measure(tree, original, source_inodes)
            changed = original.copy()
            for i in range(16):
                name = f"data/{4*i:02}.bin"
                offset = 4096 * (i + 1)
                edit = payload(f"{tool}-{i}", 4096)
                with (tree / name).open("r+b") as f:
                    f.seek(offset)
                    require(f.write(edit) == len(edit), "short write")
                data = bytearray((source / name).read_bytes())
                data[offset:offset+4096] = edit
                changed[name] = digest(data)
            pair[tree] = changed
            for checkout, expected in pair.items():
                verify(checkout, revision, expected, clean=False)
            verify(source, revision, original)
            require((source / "build/output").read_bytes() == payload("ignored", 163840), "source build changed")
            sample = {"round": n+1, "tool": tool, "add_ms": round(elapsed / 1e6, 3),
                      "before": before, "after": measure(tree, original, source_inodes)}
            if tool == "git":
                # Retrofitting a live, dirty worktree must leave paths and bytes alone.
                ids = [inode(tree / name) for name in original]
                status = run(tree, "git", "status", "--porcelain")
                run(tree, binary, "compact", "--apply")
                verify(tree, revision, changed, clean=False)
                require(status == run(tree, "git", "status", "--porcelain"), "status changed")
                require(ids == [inode(tree / name) for name in original], "file was replaced")
                sample["compacted"] = measure(tree, original, source_inodes)
            samples.append(sample)
    return {"host": platform.platform(), "git": run(root, "git", "--version"),
            "btrfs": run(root, "btrfs", "--version").splitlines()[0],
            "bloodtrees": run(root, binary, "--version"), "fixture_commit": revision,
            "tracked_files": len(original), "fixture_data_bytes": 64 * 1024**2,
            "edit_bytes": 16 * 4096, "metric": "Btrfs exclusive file extents, excluding source hardlinks",
            "median_add_ms": {k: round(statistics.median(s["add_ms"] for s in samples if s["tool"] == k), 4)
                              for k in commands},
            "two_changed_files_exclusive_bytes": different_revision(binary, root, source, revision, original),
            "samples": samples}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("binary", type=Path)
    cli.add_argument("--parent", type=Path, default=Path.cwd())
    args = cli.parse_args()
    print(json.dumps(benchmark(args.binary.resolve(strict=True), args.parent.resolve(strict=True)), indent=2))
