#!/usr/bin/env python3
"""Small linked checkouts, explicit revisions and rejected hints on Linux Btrfs."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from pipeline import ENV, commit, git, hashes, payload, require, run, verify
from run import exclusive


PROBE = r"""#!/bin/sh
set -eu
case "$*" in
  "--no-lazy-fetch ls-tree --full-tree -rz --end-of-options HEAD")
    touch "$LOG/probe"
    case "$MODE" in
      unsupported) exit 129 ;;
      stale) exec "$REAL" ls-tree --full-tree -rz --end-of-options "$OLD" ;;
    esac ;;
  "ls-tree --full-tree -rz --end-of-options HEAD")
    test "$MODE" = tip || { touch "$LOG/fetched"; exit 1; } ;;
esac
case "$PWD" in
  */bloodtrees-stage-*)
    case " $* " in *" hash-object "*) touch "$LOG/early" ;; esac ;;
esac
exec "$REAL" "$@"
"""


def exercise(root, binary, algorithm, size):
    source = root / "source"
    run(root, "git", "init", "-q", "-b", "main", "--object-format=" + algorithm, source)
    names = [f"set/file-{i}" for i in range(8)]
    (source / "set").mkdir()
    current = {name: payload((i, size), size) for i, name in enumerate(names)}
    old = dict(zip(names[1:] + names[:1], current.values()))
    for name, data in old.items():
        (source / name).write_bytes(data)
    previous = commit(source, "before rotation")
    for name, data in current.items():
        (source / name).write_bytes(data)
    (source / names[0]).chmod(0o755)
    tip = commit(source, "after rotation")
    git(source, "tag", "release")
    require(512 <= (source / ".git/index").stat().st_size < 4096, "wrong index size")
    require(exclusive([source / p for p in current]) == 8 * size, "missing private donors")
    wrapper = root / "git"
    wrapper.write_text(PROBE)
    wrapper.chmod(0o755)

    def add(mode, ref, predicted, *, copy=False):
        folder = root / mode
        folder.mkdir()
        env = dict(ENV, PATH=f"{root}:{ENV['PATH']}", LOG=str(folder), MODE=mode,
                   OLD=previous, REAL=shutil.which("git"))
        dest = folder / "checkout"
        index = (source / ".git/index").read_bytes()
        result = subprocess.run([binary, "add", dest, ref, "--linked", *(["--copy"] if copy else [])],
                                cwd=source, env=env, capture_output=True, text=True, timeout=30)
        require(not result.returncode, f"{mode}: {result.stderr}")
        require((folder / "early").exists() == predicted, f"{mode}: unexpected staging")
        require((folder / "probe").exists() == (ref != "HEAD" and not copy), f"{mode}: wrong probe")
        require(not (folder / "fetched").exists(), f"{mode}: unguarded HEAD read")
        require(not list((source / ".git").glob("bloodtrees-stage-*")), f"{mode}: leaked stage")
        require(index == (source / ".git/index").read_bytes(), f"{mode}: source index changed")
        expected = old if ref == previous else current
        verify(dest, previous if ref == previous else tip, hashes(expected))
        require(bool((dest / names[0]).stat().st_mode & 0o111) == (ref != previous), "wrong mode")
        require(not git(dest, "branch", "--show-current"), "expected detached HEAD")
        require((source / ".git").samefile(git(dest, "rev-parse", "--path-format=absolute", "--git-common-dir")),
                "wrong Git owner")
        return dest

    for mode, ref in (("tip", "HEAD"), ("id", tip), ("tag", "release"), ("named", "main"),
                      ("unsupported", tip), ("older", previous)):
        dest = add(mode, ref, mode not in ("unsupported", "older"))
        require(exclusive([dest / p for p in current]) == 0, f"{mode}: private blocks")
    add("copy", tip, False, copy=True)
    verify(source, tip, hashes(current))

    # A stale list and every donor agree on the wrong bytes. Only the
    # authoritative tree (including its executable bit) can disprove it.
    for name, data in old.items():
        (source / name).write_bytes(data)
    dirty = git(source, "status", "--porcelain")
    require(len(dirty.splitlines()) == len(names), "expected a dirty source")
    add("stale", tip, True)
    add("dirty", tip, True)
    require(dirty == git(source, "status", "--porcelain"), "changed dirty state")
    verify(source, tip, hashes(old), clean=False)
    # An absent current ref must not stop a valid explicit revision.
    git(source, "symbolic-ref", "HEAD", "refs/heads/unborn")
    add("unborn", tip, False)
    require(git(source, "symbolic-ref", "HEAD") == "refs/heads/unborn", "rebound source HEAD")


if __name__ == "__main__":
    binary = Path(sys.argv[1]).resolve(strict=True)
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-launch-")).resolve()
    print("Retained fixture:", root)
    ENV.update(XDG_CONFIG_HOME=str(root / "isolated"), GIT_OPTIONAL_LOCKS="0")
    require(run(root, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to Btrfs")
    run(root, "git", "--no-lazy-fetch", "--version")
    for algo, size in (("sha1", 4096), ("sha256", 512 << 10)):
        (root / algo).mkdir()
        exercise(root / algo, binary, algo, size)
    print("ok: 20 checkouts with small indexes, rotations, stale, dirty and unavailable HEAD, SHA-1 and SHA-256")
