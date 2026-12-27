#!/usr/bin/env python3
"""Same Git object at several new paths, with no usable working copy."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from rotated import BLOCK, ENV, commit, inode, payload, require, run, snapshot
from pool import unique


def check(root, binary, algorithm):
    src = root / algorithm
    run(root, "git", "init", "-q", "-b", "main", "--object-format=" + algorithm, src)
    # Keep a distinct revision with no files and no possible working donor.
    run(src, "git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
        "commit", "-qm", "empty", "--allow-empty")
    empty = run(src, "git", "rev-parse", "HEAD")
    a, b = payload("a", 128 * BLOCK + 99), payload("b", 128 * BLOCK + 99)
    first = ["-dash", "a space/\ttab", "binary/quote\"file", "edited", "leaf\nline"]
    second = [f"assets/{n:03}" for n in range(20)]
    other = {"third": payload("third", len(a)), "tiny": b"x"}
    target = {**dict.fromkeys(first, a), **dict.fromkeys(second, b), **other}
    executable = {first[0], first[3], second[-1]}
    rev = commit(src, target, "repeated blobs", executable)
    run(src, "git", "switch", "-q", "--detach", empty)
    # An untracked symlink must not become a source for an absent path.
    outside = root / f"{algorithm}-outside"
    outside.write_bytes(payload("outside", len(a)))
    (src / "edited").symlink_to(outside)
    watched = [outside, src / "edited"]
    start = snapshot(src, watched)
    for mode, args in [("linked", ["--linked"]), ("independent", []), ("copied", ["--copy", "--linked"])]:
        dest = root / f"{algorithm}-{mode}"
        report = run(src, binary, "add", dest, rev, *args)
        require(run(dest, "git", "rev-parse", "HEAD") == rev, "wrong revision")
        require(not run(dest, "git", "status", "--porcelain"), "dirty checkout")
        paths = [dest / name for name in target]
        require(len({inode(p) for p in paths}) == len(paths), "duplicate inode")
        for name, data in target.items():
            p = dest / name
            require(p.is_file() and not p.is_symlink() and p.stat().st_nlink == 1, p)
            require(p.read_bytes() == data and bool(p.stat().st_mode & 0o111) == (name in executable), p)
        for group in (first, second):
            files = [dest / n for n in group]
            cost = unique(files)
            expected = (len(files) if mode == "copied" else 1) * 129 * BLOCK
            require(cost == expected, f"{mode}: {cost} file bytes, expected {expected}; {report}")
        with (dest / "edited").open("r+b") as f:
            f.seek(BLOCK)
            f.write(payload("edit", BLOCK))
        require(all((dest / n).read_bytes() == a for n in first if n != "edited"), "edit leaked")
        require(run(dest, "git", "diff", "--name-only") == "edited", "missed isolated edit")
        require(snapshot(src, watched) == start, "changed source or external file")


def across_batches(root, binary):
    src = root / "many"
    run(root, "git", "init", "-q", "-b", "main", src)
    base = commit(src, {"initial": b"keep\n"}, "base", set())
    a, b = payload("ends", 2049), payload("middle", BLOCK)
    files = {f"assets/{i:04}": a if i in (0, 769) else b for i in range(770)}
    rev = commit(src, files, "spread over batches", set())
    run(src, "git", "switch", "-q", "--detach", base)
    dest = root / "wide"
    run(src, binary, "add", dest, rev, "--linked", "--compact-index")
    require(not run(dest, "git", "status", "--porcelain"), "dirty multi-batch output")
    paths = [dest / name for name in files]
    require(all(p.stat().st_nlink == 1 and p.read_bytes() == data
                for p, data in zip(paths, files.values())), "bad multi-batch files")
    require(unique(paths) == 2 * BLOCK, "wrote another copy across batches")
    st = paths[-1].stat()
    paths[-1].write_bytes(b[:len(a)])
    os.utime(paths[-1], ns=(st.st_atime_ns, st.st_mtime_ns))
    require(run(dest, "git", "diff", "--name-only") == "assets/0769", "missed restored-mtime edit")
    require(paths[0].read_bytes() == a, "cross-batch edit leaked")


SHIM = """#!/bin/sh
set -eu
case " $* " in
  *" core.bigFileThreshold=1m "*" checkout-index "*)
    touch "$CASE/streaming" ;;
esac
case " $* " in
  *" ls-files --deleted "*)
    if test "$MODE" = denied && test -d "$CASE/fired"; then
        chmod 600 one
        mkdir "$CASE/fallback"
    fi ;;
  *" checkout-index "*)
    if mkdir "$CASE/fired" 2>/dev/null; then
        if test "$MODE" = refused; then exit 67; fi
        "$REAL" "$@"
        case "$MODE" in
            leader) printf E | dd of=one bs=1 count=1 conv=notrunc status=none ;;
            collision) printf "keep" > two ;;
            rules) printf 'two text eol=crlf\\n' > "$ATTR" ;;
            denied) chmod 000 one ;;
        esac
        exit 0
    fi ;;
esac
exec "$REAL" "$@"
"""


def failure_cases(root, binary, large=False):
    src = root / "races"
    run(root, "git", "init", "-q", "-b", "main", src)
    base = commit(src, {"keep": b"untouched\n"}, "base", set())
    data = b"hello\n" * (200000 if large else 4096)
    rev = commit(src, {"one": data, "two": data}, "add twins", set())
    run(src, "git", "switch", "-q", "--detach", base)
    attr = src / ".git/info/attributes"
    config = (src / ".git/config").read_bytes()
    wrapper = root / "git"
    wrapper.write_text(SHIM)
    wrapper.chmod(0o700)
    # Root can still read a file with no read bits. Other users can
    # force a real clone miss, then restore access for final status.
    modes = ["refused", "leader", "collision", "rules"]
    if os.geteuid() != 0:
        modes.insert(0, "denied")
    for mode in modes:
        case = root / mode
        case.mkdir()
        dest = case / "dest"
        env = dict(ENV, MODE=mode, CASE=str(case), REAL=shutil.which("git"),
                   PATH=f"{root}:{ENV['PATH']}", ATTR=str(attr))
        p = subprocess.run([binary, "add", dest, rev, "--linked"], cwd=src, env=env,
                           text=True, capture_output=True, timeout=60)
        admin = Path(run(dest, "git", "rev-parse", "--absolute-git-dir"))
        require((case / "streaming").exists() == large, "wrong checkout reader")
        require((src / ".git/config").read_bytes() == config, "local Git options persisted")
        if mode == "denied":
            require(not p.returncode and (case / "fallback").exists(), p)
            require(all((dest / n).read_bytes() == data for n in ("one", "two")), "wrong fallback bytes")
            require(not run(dest, "git", "status", "--porcelain"), "dirty fallback")
            continue
        require((case / "fired").exists() and p.returncode and not (admin / "bloodtrees/created").exists(), p)
        if mode == "leader":
            require((dest / "one").read_bytes() == b"E" + data[1:], "overwrote edited file")
            peer = dest / "two"
            require(not peer.exists() or peer.read_bytes() == data, "copied an editor change")
        if mode == "collision":
            require((dest / "two").read_bytes() == b"keep", "overwrote collision")
        if mode == "rules":
            require("attributes changed" in p.stderr, p)
    # With conversion enabled, identical blobs can require different working bytes.
    dest = root / "converted"
    run(src, binary, "add", dest, rev, "--linked")
    require((dest / "one").read_bytes() == data and
            (dest / "two").read_bytes() == data.replace(b"\n", b"\r\n"), "bypassed conversion")
    require(not run(dest, "git", "status", "--porcelain"), "dirty conversion")
    require((src / ".git/config").read_bytes() == config, "changed Git configuration")


if __name__ == "__main__":
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-twins-")).resolve()
    print("Retained fixture:", root)
    ENV.update(GIT_OPTIONAL_LOCKS="0", XDG_CONFIG_HOME=str(root / "isolated"))
    require(run(root, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to Btrfs")
    binary = Path(sys.argv[1]).resolve(strict=True)
    for fmt in ("sha1", "sha256"):
        check(root, binary, fmt)
    across_batches(root, binary)
    failure_cases(root, binary)
    (root / "large").mkdir()
    failure_cases(root / "large", binary, large=True)
    print("ok: repeated absent blobs across batches, modes, unions, copy, SHA-256, collisions, edits and conversion")
