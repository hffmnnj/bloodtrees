#!/usr/bin/env python3
"""Bound early hashing by both paths and bytes. Repair only dirty candidates."""
import os
from pathlib import Path
import resource
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from pipeline import ENV, commit, digest, git, payload, require, run, verify  # noqa: E402

SIZE = 4096
# hash-object may be invoked as "git -c k=v hash-object ..."; classify
# by cwd only, never touch its stdin, and keep log lines short/atomic.
WRAPPER = r"""#!/bin/sh
set -eu
for a in "$@"; do
  if [ "$a" = checkout-index ]; then
    echo "WRITE $*" >> "$ROOT/log"
    if [ "$MODE" = attach ]; then "$REAL" symbolic-ref HEAD refs/heads/substitute; fi
    break
  fi
  if [ "$a" = hash-object ]; then
    if [ "$MODE" = blocked ] || [ "$MODE" = redirected ]; then
      if mkdir "$ROOT/injected" 2>/dev/null; then
        mkdir -p "$ROOT/dest/paths"
        if [ "$MODE" = blocked ]; then
          mkdir -p "$ROOT/dest/paths/p23"
          printf keep > "$ROOT/dest/paths/p23/f0"
        else
          mkdir "$ROOT/outside"
          ln -s "$ROOT/outside" "$ROOT/dest/paths/p23"
        fi
      fi
    fi
    case "$PWD" in
      */bloodtrees-stage-*)
        echo "HASH-STAGE $PWD" >> "$ROOT/log"
        if [ "$MODE" = extra ]; then printf keep > unexpected; fi ;;
      *) echo "HASH-OTHER $PWD" >> "$ROOT/log" ;;
    esac
    break
  fi
done
exec "$REAL" "$@"
"""


def low_limit():
    resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))


def source_tree(root, label, count):
    source = root / label
    run(root, "git", "init", "-q", "-b", "main", source)
    files = {f"data/{i:04d}.bin": payload(f"{label}-{i}", SIZE) for i in range(count)}
    for name, data in files.items():
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_bytes(data)
    oid = commit(source, label)
    # Fixture gates for the widened eligibility window.
    size = (source / ".git/index").stat().st_size
    require(4096 <= size <= 81920, f"{label}: index size {size} outside 4-80 KiB")
    require(sum(len(name) + 3 for name in files) <= 65536, f"{label}: path bytes over 65536")
    require(count * SIZE >= 1048576, f"{label}: under 1 MiB")
    return source, oid, {name: digest(data) for name, data in files.items()}


def checkout(binary, source, root, label, oid, expected, stage, other, low=False, branch="", mode=""):
    case = root / label
    case.mkdir()
    dest = case / "dest"
    script = case / "git"
    script.write_text(WRAPPER)
    script.chmod(0o755)
    env = dict(ENV, REAL=shutil.which("git"), ROOT=str(case), MODE=mode,
               PATH=f"{case}:{ENV['PATH']}")
    args = ["--branch", branch] if branch else []
    result = subprocess.run([binary, "add", dest, "--linked", *args], cwd=source, env=env,
                            capture_output=True, text=True, timeout=120,
                            preexec_fn=low_limit if low else None)
    log = (case / "log").read_text() if (case / "log").exists() else ""
    require(("HASH-STAGE" in log) == stage and ("HASH-OTHER" in log) == other,
            f"{label}: expected early={stage}, regular={other} in hash log: {log!r}")
    require(not list((source / ".git").glob("bloodtrees-stage-*")), f"{label}: leftover stage")
    admin = Path(git(dest, "rev-parse", "--absolute-git-dir"))
    if mode in ("blocked", "redirected"):
        require(result.returncode and "could not safely publish paths/p23/" in result.stderr, result)
        require(not (admin / "bloodtrees/created").exists(), "marked failed checkout complete")
        if mode == "blocked":
            require((dest / "paths/p23/f0").read_bytes() == b"keep", "overwrote occupied name")
        else:
            require((dest / "paths/p23").is_symlink() and not list((case / "outside").iterdir()),
                    "publication followed a redirected parent")
        return
    if mode == "extra":
        require(result.returncode and "unexpected files in private stage" in result.stderr, result)
        require((admin / "bloodtrees/unexpected").read_bytes() == b"keep", "lost unexpected file")
        require(not (dest / "data").exists(), "published an untrusted stage")
        return
    if mode == "attach":
        require(git(dest, "branch", "--show-current") == "substitute", "handoff did not run")
        require(result.returncode and "branch changed" in result.stderr, "accepted late HEAD change")
        return
    require(result.returncode == 0, f"{label}: checkout failed: {result.stderr}")
    require(git(dest, "branch", "--show-current") == branch, "wrong branch")
    verify(dest, oid, expected)  # sha256 contents, clean status, single links
    require([p.name for p in (admin / "bloodtrees").iterdir()] == ["created"],
            f"{label}: stage not emptied")
    return log


def path_boundary(binary, root):
    # Version 4 encodes common prefixes compactly enough to reach the
    # path-byte guard without hitting the primary index budget first.
    src = root / "prefix"
    run(root, "git", "init", "-q", "-b", "main", "--object-format=sha256", src)
    git(src, "config", "index.version", "4")
    folder = "directory-" + "a" * 110
    (src / folder).mkdir()
    expected = {}
    for i in range(512):
        name = f"{folder}/{i:04}"
        data = payload(i, SIZE)
        (src / name).write_bytes(data)
        expected[name] = digest(data)
    for extra in (0, 1):
        if extra:
            name = f"{folder}/0511"
            (src / name).rename(src / (name + "x"))
            expected[name + "x"] = expected.pop(name)
        oid = commit(src, f"budget + {extra}")
        require((src / ".git/index").stat().st_size <= 81920, "wrong index fixture")
        require(sum(len(p) + 3 for p in expected) == 65536 + extra, "wrong argument budget")
        checkout(binary, src, root, f"budget-{extra}", oid, expected, stage=not extra, other=bool(extra))


def exercise(binary, root):
    # Inclusive bound: speculative stage hashing, at the minimum fd limit.
    src768, oid768, exp768 = source_tree(root, "src768", 768)
    checkout(binary, src768, root, "wide768", oid768, exp768,
             stage=True, other=False, low=True)
    verify(src768, oid768, exp768)

    # One past the bound: ordinary batch only (adopted-state hashing).
    src769, oid769, exp769 = source_tree(root, "src769", 769)
    checkout(binary, src769, root, "wide769", oid769, exp769,
             stage=False, other=True)
    verify(src769, oid769, exp769)

    # One same-size dirty file should not restart the other 767.
    last = "data/0767.bin"
    dirty = payload("wide768-dirty-last", SIZE)
    require(len(dirty) == SIZE, "dirty fixture size")
    (src768 / last).write_bytes(dirty)
    before = git(src768, "--no-optional-locks", "status", "--porcelain")
    require(before == f"M {last}", f"unexpected dirty state: {before!r}")  # run() strips leading space
    log = checkout(binary, src768, root, "wide768-dirty", oid768, exp768,
                   stage=True, other=False)
    writes = [line.split(" -- ")[-1] for line in log.splitlines() if line.startswith("WRITE ")]
    require(writes == [last], f"expected a single path from Git: {writes}")
    git(src768, "branch", "substitute")
    for mode in ("attach", "extra"):
        checkout(binary, src768, root, mode, oid768, exp768, stage=True, other=False, mode=mode)
    require((src768 / last).read_bytes() == dirty, "dirty source bytes changed")
    require(git(src768, "--no-optional-locks", "status", "--porcelain") == before,
            "dirty source status changed")
    require(git(src768, "rev-parse", "HEAD") == oid768, "source HEAD changed")
    # The rejected files span multiple hash lanes and one directory.
    # Write only those paths, with Git workers sharing the parent.
    for i in range(256):
        (src768 / f"data/{i:04d}.bin").write_bytes(dirty)
    log = checkout(binary, src768, root, "many-dirty", oid768, exp768,
                   stage=True, other=False, branch="topic")
    paths = [p for line in log.splitlines() if line.startswith("WRITE ") for p in line.split(" -- ")[-1].split()]
    require(sorted(paths) == [f"data/{i:04d}.bin" for i in range(256)] + [last], "wrong repair paths")
    require(all((src768 / p).read_bytes() == dirty for p in paths), "dirty files changed")
    path_boundary(binary, root)
    # Fewer than eight files per directory: publish individual names.
    src = root / "dispersed"
    run(root, "git", "init", "-q", "-b", "main", src)
    files = {f"paths/p{i // 2:02}/f{i % 2}": payload(f"scatter-{i}", 8192) for i in range(192)}
    for name, data in files.items():
        (src / name).parent.mkdir(parents=True, exist_ok=True)
        (src / name).write_bytes(data)
    oid = commit(src, "many separate parents")
    expected = {name: digest(data) for name, data in files.items()}
    for label in ("ordinary", "blocked", "redirected"):
        checkout(binary, src, root, label, oid, expected, stage=True, other=False, mode=label)
    checkout(binary, src, root, "low-limit", oid, expected, stage=True, other=False, low=True)
    verify(src, oid, expected)


if __name__ == "__main__":
    if len(sys.argv) != 2 or not sys.platform.startswith("linux"):
        sys.exit("usage on Linux Btrfs: python3 tests/wide.py ./bloodtrees")
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-wide-")).resolve()
    print("Retained fixture:", scratch)
    ENV["XDG_CONFIG_HOME"] = str(scratch / "isolated")
    require(run(scratch, "stat", "-f", "-c", "%T", ".") == "btrfs", "fixture is not Btrfs")
    exercise(Path(sys.argv[1]).resolve(strict=True), scratch)
    print("ok: entry and path boundaries, SHA-256, low file limits, dirty repairs and publication collisions")
