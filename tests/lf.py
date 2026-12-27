#!/usr/bin/env python3
"""Bounded LF policy, Git verification on checkout, conversion and late mutations."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from rotated import BLOCK, ENV, commit, payload, require, run, snapshot
from pool import unique


WRAPPER = """#!/bin/sh
set -eu
case " $* " in
  *" hash-object "*)
    if test "$MODE" = rules && mkdir "$CASE/fired" 2>/dev/null; then
        printf 'data/*.txt text eol=crlf\\n' > "$ATTR"
    fi ;;
  *" status "*)
    printf 'verify\\n' >> "$CASE/status"
    if test "$MODE" = post && mkdir "$CASE/fired" 2>/dev/null; then
        printf 'data/*.txt linguist-vendored=true\\n' > "$ATTR"
    fi
    case " $* " in
      *" data/000.txt "*|*" -- ")
      if test "$MODE" = editor && mkdir "$CASE/fired" 2>/dev/null; then
        cp -p data/000.txt "$CASE/initial"
        printf X | dd of=data/000.txt bs=1 count=1 conv=notrunc status=none
        touch -r "$CASE/initial" data/000.txt
      fi ;;
    esac
    if test "$MODE" = exit && mkdir "$CASE/fired" 2>/dev/null; then exit 77; fi ;;
esac
exec "$REAL" "$@"
"""


def text(name, blocks):
    return (payload(name, blocks * BLOCK // 2).hex()[:-1] + "\n").encode("ascii")


def exercise(binary, root):
    src = root / "primary"
    run(root, "git", "init", "-q", "-b", "main", "--object-format=sha256", src)
    names = [f"data/{i:03}.txt" for i in range(72)]
    rules = b"data/*.txt text eol=lf\ndata/0*.txt linguist-generated=true\n*.dat -text\n"
    old = {n: text(n, 8) for n in names}
    old.update({".gitattributes": rules, "raw.dat": b"a\r\n" + payload("binary", 32765)})
    rev = commit(src, old, "original", set())
    new = {name: text("header:" + name, 1) + old[name] for name in names}
    commit(src, new, "prepend", set())
    files = [src / n for n in old]
    before = snapshot(src, files)
    originals = [src / n for n in names]
    size = unique(originals)
    require(size == len(names) * 9 * BLOCK, "unexpected donor allocation")
    shim = root / "git"
    shim.write_text(WRAPPER)
    shim.chmod(0o700)
    for mode in ("linked", "independent", "editor", "exit", "post", "rules"):
        case = root / mode
        case.mkdir()
        dest = case / "dest"
        env = dict(ENV, MODE=mode, CASE=str(case), REAL=shutil.which("git"), PATH=f"{root}:{ENV['PATH']}",
                   ATTR=str(src / ".git/info/attributes"))
        args = [binary, "add", dest, rev]
        if mode != "independent":
            args.append("--linked")
        p = subprocess.run(args, cwd=src, env=env, text=True, capture_output=True, timeout=60)
        admin = Path(run(dest, "git", "rev-parse", "--absolute-git-dir"))
        if mode != "rules":
            require(snapshot(src, files) == before, "source state changed")
        if mode in ("editor", "exit", "post", "rules"):
            require((case / "fired").exists() and p.returncode and not (admin / "bloodtrees/created").exists(), p)
            if mode == "editor":
                require((dest / names[0]).read_bytes() == b"X" + old[names[0]][1:], "overwrote edit")
            if mode in ("rules", "post"):
                require("attributes changed" in p.stderr, p)
            continue
        require(not p.returncode and not run(dest, "git", "status", "--porcelain"), p)
        require(run(dest, "git", "rev-parse", "HEAD") == rev, "wrong HEAD")
        require(all((dest / name).read_bytes() == data for name, data in old.items()), "wrong working bytes")
        extra = unique([*originals, *(dest / n for n in names)]) - size
        require(extra == 0, f"{extra} private bytes: {p.stdout}")
        require((case / "status").exists(), "skipped final Git verification")
    # The injected CRLF policy is now present before registration.
    dest = root / "converted"
    run(src, binary, "add", dest, rev, "--linked")
    require(not run(dest, "git", "status", "--porcelain"), "conversion was not invertible")
    require(all((dest / n).read_bytes() == old[n].replace(b"\n", b"\r\n") for n in names), "lost CRLF conversion")
    require((dest / "raw.dat").read_bytes() == old["raw.dat"], "binary transformed")
    print("ok: explicit LF and binary sharing, rechecked Git state, late rule changes and CRLF fallback")


if __name__ == "__main__":
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-lf-")).resolve()
    print("Retained fixture:", scratch)
    ENV.update(GIT_OPTIONAL_LOCKS="0", XDG_CONFIG_HOME=str(scratch / "isolated"))
    require(run(scratch, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to Btrfs")
    exercise(Path(sys.argv[1]).resolve(strict=True), scratch)
