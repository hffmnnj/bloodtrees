#!/usr/bin/env python3
"""Conversion must distinguish an unchanged status code from unchanged bytes."""
from pathlib import Path
import os
import shutil
import sys
import tempfile

sys.dont_write_bytecode = True
import convert as c

SHIM = """#!/bin/sh
set -eu
if [ "$PWD" = "$DEST" ] && [ ! -e "$MARK" ]; then
  if [ "$MODE" = occupied ] && [ "$1" = read-tree ]; then
    mkdir private
    echo local > private/notes
    touch "$MARK"
  elif [ "$MODE" = collision ] && [ "$1" = read-tree ]; then
    echo kept > untracked.bin
    touch "$MARK"
  elif [ -f 'untracked.bin' ]; then
  case "$MODE" in
    file)
      touch -r untracked.bin "$STAMP"
      printf 'held' | dd of=untracked.bin conv=notrunc status=none
      touch -r "$STAMP" untracked.bin ;;
    dirty) printf 'a different local edit' > tracked.txt ;;
    ignored) printf 'mine' > local.secret ;;
    link) mv untracked-link "$STAMP"; ln -s held untracked-link ;;
    redirect) mv private "$STAMP"; ln -s "$STAMP" private ;;
    index)
      if [ "$1" != --no-optional-locks ] || [ "$2" != status ]; then exec "$REAL" "$@"; fi
      blob=$(printf 'staged elsewhere' | "$REAL" hash-object -w --stdin)
      "$REAL" update-index --cacheinfo 100644,"$blob",bin.dat ;;
    branch) "$REAL" -C "$SOURCE" symbolic-ref HEAD refs/heads/same-commit ;;
  esac
  touch "$MARK"
  fi
fi
exec "$REAL" "$@"
"""


def test(root, kind):
    root.mkdir()
    primary, linked = c.make_fixture(root)
    c.git(linked, "branch", "same-commit")
    shim = root / "git"
    shim.write_text(SHIM)
    shim.chmod(0o755)
    base = c.ENV.copy()
    source = c.state(linked)
    try:
        for mode in ("file", "dirty", "ignored", "link", "collision", "index", "occupied", "redirect", "branch"):
            dest = root / f"converted-{mode}"
            mark = root / f"{mode}-fired"
            c.ENV.update(REAL=shutil.which("git", path=base["PATH"]), PATH=f"{root}:{base['PATH']}",
                         SOURCE=str(linked), DEST=str(dest), MARK=str(mark), STAMP=str(root / f"{mode}-stamp"),
                         MODE=mode)
            flags = ["--repo", primary] if kind == "worktree" else []
            result = c.bt(linked, "convert", "--to", kind, dest, "--detach", *flags, "--include-ignored", "--apply")
            c.ENV.clear()
            c.ENV.update(base)
            assert mark.exists(), result
            c.check(result, False)
            assert "Verified HEAD" not in result.stdout
            admin = Path(c.git(dest, "rev-parse", "--absolute-git-dir"))
            assert not (admin / "bloodtrees/created").exists()
            assert c.state(linked) == source
            assert (linked / "local.secret").read_bytes() == b"local rules only\n"
            if mode == "file": assert (dest / "untracked.bin").read_bytes().startswith(b"held")
            if mode == "dirty": assert (dest / "tracked.txt").read_bytes() == b"a different local edit"
            if mode == "ignored": assert (dest / "local.secret").read_bytes() == b"mine"
            if mode == "link": assert os.readlink(dest / "untracked-link") == "held"
            if mode == "index": assert c.git(dest, "show", ":bin.dat") == "staged elsewhere"
            if mode == "collision": assert (dest / "untracked.bin").read_bytes() == b"kept\n"
            if mode == "occupied":
                assert (dest / "private/notes").read_bytes() == b"local\n"
                assert not (dest / "private/key").exists()
            if mode == "redirect": assert (dest / "private").is_symlink()
            if mode == "branch": assert c.git(linked, "branch", "--show-current") == "same-commit"
    finally:
        c.ENV.clear()
        c.ENV.update(base)


if __name__ == "__main__":
    c.BINARY = Path(sys.argv[1]).resolve(strict=True)
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-handoff-")).resolve()
    print("Retained fixture:", scratch)
    for direction in ("standalone", "worktree"):
        test(scratch / direction, direction)
    print("ok: 18 conversion handoffs, including staged edits and occupied directories")
