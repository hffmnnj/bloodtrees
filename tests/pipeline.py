#!/usr/bin/env python3
"""Exercise early hashing, rejected registration and stale predictions on Linux Btrfs."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bench"))
from run import ENV, digest, payload, require, run, verify  # noqa: E402


# Block the two initial reads on one another, then make Git registration
# require an actual hash worker. Bound the reads so a regression cannot hang.
WRAPPER = r"""#!/bin/sh
set -eu
echo "$*" >> "$ROOT/log"
case "$1" in
  ls-tree)
    if [ "$2" = --full-tree ]; then
      if [ "$MODE" = overlap ]; then
        echo probe > "$ROOT/probe"; timeout 10 head -n1 "$ROOT/rev" >/dev/null
      fi
      "$REAL" ls-tree --full-tree -rz --end-of-options "$HINT"
      touch "$ROOT/listed"
      exit 0
    fi ;;
  rev-parse)
    if [ "$MODE" = overlap ] && [ "$2" = --show-toplevel ]; then
      echo rev > "$ROOT/rev"; timeout 10 head -n1 "$ROOT/probe" >/dev/null
      "$REAL" "$@"; touch "$ROOT/pinned"; exit 0
    fi ;;
  hash-object)
    case "$PWD" in
      */bloodtrees-stage-*)
        test "$2" = --no-filters && test "$3" = --stdin-paths
        if [ "$MODE" = refuse-extra ]; then printf keep > unexpected; fi
        echo hash > "$ROOT/hash"
        touch "$ROOT/early" ;;
    esac ;;
  worktree)
    if [ "$2" = add ] && { [ "$MODE" = switched ] || [ "$MODE" = attached ]; }; then
      "$REAL" "$@"
      "$REAL" -C "$ROOT/dest" symbolic-ref HEAD refs/heads/substitute
      exit 0
    elif [ "$MODE" = overlap ]; then
      test -f "$ROOT/listed"; test -f "$ROOT/pinned"
      test "$(timeout 10 head -n1 "$ROOT/hash")" = hash
    elif [ "$MODE" = refuse ] || [ "$MODE" = refuse-extra ]; then
      echo 'refused registration' >&2; exit 74
    elif [ "$MODE" = hook ]; then
      "$REAL" "$@"
      printf 'data/000.bin text eol=crlf\n' > .git/info/attributes
      exit 0
    fi ;;
esac
exec "$REAL" "$@"
"""


def git(source, *args):
    return run(source, "git", *args)


def commit(source, message):
    git(source, "add", "-A", "--", ".")
    git(source, "-c", "user.name=Test", "-c", "user.email=pipeline@example.invalid", "commit", "-qm", message)
    return git(source, "rev-parse", "HEAD")


def hashes(files):
    return {name: digest(data) for name, data in files.items()}


def checkout(binary, source, mode, oid, expected, hint="HEAD", branch=""):
    root = source.parent / mode
    root.mkdir()
    dest = root / "dest"
    script = root / "git"
    script.write_text(WRAPPER)
    script.chmod(0o755)
    env = dict(ENV, REAL=shutil.which("git"), ROOT=str(root), MODE=mode, HINT=hint, PATH=f"{root}:{ENV['PATH']}")
    size = (source / ".git/index").stat().st_size
    require(4096 <= size <= 81920, f"index size {size} outside 4–80 KiB")
    fds = []
    try:
        for name in ("probe", "rev", "hash"):
            os.mkfifo(root / name)
            fds.append(os.open(root / name, os.O_RDWR))
        args = ["--branch", branch] if branch else []
        result = subprocess.run([binary, "add", dest, "--linked", *args], cwd=source, env=env,
                                capture_output=True, text=True, timeout=60)
    finally:
        for fd in fds:
            os.close(fd)
    stages = list((source / ".git").glob("bloodtrees-stage-*"))
    if mode in ("switched", "attached"):
        require(git(dest, "branch", "--show-current") == "substitute", "branch handoff did not run")
        require(result.returncode != 0 and "branch changed" in result.stderr,
                f"accepted a different branch at the same commit: {result}")
        require(not (dest / "data").exists() and not stages, "published or leaked a switched draft")
        return
    require((root / "listed").exists() and (root / "early").exists(), f"{mode}: no early hash: {result.stderr}")
    if mode.startswith("refuse"):
        require(result.returncode != 0 and "refused registration" in result.stderr, "lost registration failure")
        require(not any(dest.iterdir()), "rejected checkout published files")
        if mode == "refuse-extra":
            require(len(stages) == 1 and (stages[0] / "unexpected").read_bytes() == b"keep", "lost unknown file")
            require(str(stages[0]) in result.stderr and "cleanup" in result.stderr, "cleanup failure not reported")
        else:
            require(not stages, "orphan stage after registration rejection")
        return
    require(result.returncode == 0, result.stderr)
    require(not stages, "leftover private stage")
    lines = (root / "log").read_text().splitlines()
    pinned = f"-c core.packedGitWindowSize=1m -c core.packedGitLimit=2m ls-tree -rlz {oid}"
    require("ls-tree --full-tree -rz --end-of-options HEAD" in lines and pinned in lines,
            "missing hint or authoritative tree")
    common = git(dest, "rev-parse", "--path-format=absolute", "--git-common-dir")
    require((dest / ".git").is_file() and (source / ".git").samefile(common), "wrong worktree registration")
    require(git(dest, "branch", "--show-current") == branch, "wrong branch or detach mode")
    verify(dest, oid, hashes(expected))
    admin = Path(git(dest, "rev-parse", "--absolute-git-dir"))
    require([p.name for p in (admin / "bloodtrees").iterdir()] == ["created"], "stage not emptied")


def exercise(binary, root):
    source = root / "source"
    run(root, "git", "init", "-q", "-b", "main", source)
    (source / "data").mkdir()
    text = b"0123456789abcde\n" * 2048
    old = {f"data/{i:03}.bin": payload(i, 32768) for i in range(128)}
    old["data/000.bin"] = text
    old["old-name.bin"] = payload("old-name", 32768)
    for name, data in old.items():
        (source / name).write_bytes(data)
    previous = commit(source, "first revision")
    require(not git(source, "check-attr", "--all", "--", *old), "unexpected attributes")
    checkout(binary, source, "overlap", previous, old)
    checkout(binary, source, "refuse", previous, old)
    git(source, "branch", "substitute")
    checkout(binary, source, "attached", previous, old)
    checkout(binary, source, "switched", previous, old, branch="intended")
    checkout(binary, source, "named", previous, old, branch="new/topic")
    git(source, "branch", "existing")
    checkout(binary, source, "existing", previous, old, branch="existing")
    verify(source, previous, hashes(old))

    attrs = root / "custom-attributes"
    attrs.write_text("data/000.bin text eol=crlf\n")
    git(source, "config", "core.attributesFile", str(attrs))
    require("eol: crlf" in git(source, "check-attr", "eol", "--", "data/000.bin"), "missing CRLF rule")
    checkout(binary, source, "attributes", previous, {**old, "data/000.bin": text.replace(b"\n", b"\r\n")})
    verify(source, previous, hashes(old))
    git(source, "config", "--unset", "core.attributesFile")
    checkout(binary, source, "hook", previous, {**old, "data/000.bin": text.replace(b"\n", b"\r\n")})
    (source / ".git/info/attributes").rename(root / "hook-attributes")

    head = {**old, "data/001.bin": payload("new", 32768), "fresh.txt": b"fresh", "gone.txt": b"gone"}
    head.pop("old-name.bin")
    (source / "old-name.bin").rename(root / "old-name.bin")
    for name in ("data/001.bin", "fresh.txt", "gone.txt"):
        (source / name).write_bytes(head[name])
    oid = commit(source, "new pinned revision")
    verify(source, oid, hashes(head))
    # Every candidate matches the stale hint. Only the pinned listing
    # can stop those files being published.
    (root / "old-name.bin").rename(source / "old-name.bin")
    (source / "data/001.bin").write_bytes(old["data/001.bin"])
    (source / "gone.txt").rename(root / "gone.txt")
    dirty = git(source, "--no-optional-locks", "status", "--porcelain")
    require(set(dirty.splitlines()) == {"M data/001.bin", " D gone.txt", "?? old-name.bin"}, dirty)
    checkout(binary, source, "stale", oid, head, previous)
    require(not (root / "stale/dest/old-name.bin").exists(), "leaked stale-only path")
    require(git(source, "--no-optional-locks", "status", "--porcelain") == dirty, "source status changed")
    require(all((source / name).read_bytes() == data for name, data in old.items()), "changed donor bytes")
    require(git(source, "rev-parse", "HEAD") == oid, "source HEAD changed")
    checkout(binary, source, "refuse-extra", oid, old, previous)


if __name__ == "__main__":
    if len(sys.argv) != 2 or not sys.platform.startswith("linux") or not shutil.which("timeout"):
        sys.exit("usage on Linux Btrfs with Git and timeout: python3 tests/pipeline.py ./bloodtrees")
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-pipeline-")).resolve()
    print("Retained fixture:", scratch)
    ENV["XDG_CONFIG_HOME"] = str(scratch / "isolated")
    require(run(scratch, "stat", "-f", "-c", "%T", ".") == "btrfs", "fixture is not Btrfs")
    exercise(Path(sys.argv[1]).resolve(strict=True), scratch)
    print("ok: overlap, rejection and cleanup errors, external and registration-time attributes, stale HEAD")
