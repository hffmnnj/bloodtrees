#!/usr/bin/env python3
"""Live Btrfs compact --against on a dirty file with scattered edits.
Usage: python3 tests/scattered.py ./bloodtrees
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bench"))
from run import ENV, digest, exclusive, payload, require, run  # noqa: E402

SIZE = 16 << 20
BLOCK = 4096
# 63 evenly scattered blocks plus the final block, so the EOF range counts too.
OFFSETS = [i * 64 * BLOCK for i in range(63)] + [SIZE - BLOCK]


def commit(cwd, message):
    run(cwd, "git", "-c", "user.name=Scattered", "-c", "user.email=scattered@example.invalid", "commit", "-qm", message)


def status(tree):
    return run(tree, "git", "--no-optional-locks", "status", "--porcelain")


def index_digest(tree):
    admin = Path(run(tree, "git", "rev-parse", "--absolute-git-dir"))
    return digest((admin / "index").read_bytes())


def identity(path):
    st = path.stat()
    require(st.st_size == SIZE and st.st_nlink == 1, f"unexpected file shape: {path}")
    return (st.st_dev, st.st_ino)


def checks(binary, scratch):
    source, dest = scratch / "source", scratch / "dest"
    source.mkdir()
    run(source, "git", "init", "-q", "-b", "main")
    original = payload("scattered-original", SIZE)
    (source / "big.bin").write_bytes(original)
    run(source, "git", "add", "--", "big.bin")
    commit(source, "base")
    run(source, "git", "worktree", "add", "-q", "--detach", dest)
    src_big, dst_big = source / "big.bin", dest / "big.bin"
    expected = bytearray(original)
    with dst_big.open("r+b") as fh:
        for offset in OFFSETS:
            edit = payload(f"scattered-{offset}", BLOCK)
            require(edit != original[offset:offset + BLOCK], "edit matches original block")
            fh.seek(offset)
            require(fh.write(edit) == BLOCK, "short scattered write")
            expected[offset:offset + BLOCK] = edit
    require(status(source) == "" and status(dest) == "M big.bin", "fixture status")
    src_id, dst_id = identity(src_big), identity(dst_big)
    src_index, dst_index = index_digest(source), index_digest(dest)
    before = exclusive([dst_big])
    require(before == SIZE, f"dirty file not fully private before compact: {before}")
    run(dest, binary, "compact", "--against", source, "--apply")
    after = exclusive([dst_big])
    require(after == len(OFFSETS) * BLOCK, f"scattered ranges not shared: private={after}")
    require(dst_big.read_bytes() == bytes(expected), "dirty contents changed")
    require(src_big.read_bytes() == original, "source contents changed")
    require(identity(dst_big) == dst_id and identity(src_big) == src_id, "inode identity changed")
    require(status(dest) == "M big.bin" and status(source) == "", "Git status changed")
    require(index_digest(dest) == dst_index and index_digest(source) == src_index, "Git index changed")


def patched_checkout(binary, scratch):
    src = scratch / "sha256"
    run(scratch, "git", "init", "-q", "-b", "main", "--object-format=sha256", src)
    (src / "group").mkdir()
    files = {f"group/{i:02}": payload(f"group-{i}", 262144 + i) for i in range(10)}
    for name, data in files.items():
        (src / name).write_bytes(data)
    (src / "group/00").chmod(0o755)
    run(src, "git", "add", "group")
    commit(src, "plain binary files")
    # Multiple patches, a partial last page, a same-length complete miss
    # and a length mismatch should coexist in one published directory.
    for i in (0, 1, 2):
        with (src / f"group/{i:02}").open("r+b") as f:
            f.seek(-1, 2)
            f.write(bytes([files[f"group/{i:02}"][-1] ^ 1]))
    (src / "group/03").write_bytes(payload("unrelated", 262147))
    (src / "group/04").write_bytes(b"short")
    run(src, "git", "add", "group/01")
    before = status(src), index_digest(src), [digest((src / p).read_bytes()) for p in files]
    good = scratch / "patched"
    report = run(src, binary, "add", good, "--linked")
    require("8/10 paths cloned" in report, report)
    require(not status(good) and os.access(good / "group/00", os.X_OK), "dirty tree or lost mode")
    for name, data in files.items():
        target = good / name
        require(target.read_bytes() == data and target.stat().st_nlink == 1, name)

    wrapper = scratch / "bin/git"
    wrapper.parent.mkdir()
    wrapper.write_text("""#!/bin/sh
set -eu
if [ "$1" = cat-file ]; then
    touch "$PROBE"
    case "$FAULT" in
        truncate) printf short; exit 0 ;;
        collision) ln "$OUTSIDE" siblings-0/00 ;;
    esac
fi
if [ "$1" = hash-object ] && [ -f "$PROBE" ]; then
    "$REAL_GIT" "$@"
    if [ "$FAULT" = tamper ]; then printf x >> siblings-0/00; fi
    exit 0
fi
exec "$REAL_GIT" "$@"
""")
    wrapper.chmod(0o755)
    outside = scratch / "outside"
    outside.write_bytes(b"keep")
    for fault in ("truncate", "collision", "tamper"):
        probe = scratch / f"probe-{fault}"
        dest = scratch / fault
        env = dict(ENV, FAULT=fault, PROBE=str(probe), OUTSIDE=str(outside),
                   REAL_GIT=shutil.which("git"), PATH=f"{wrapper.parent}:{ENV['PATH']}")
        result = subprocess.run([binary, "add", dest, "--linked"], cwd=src, env=env,
                                capture_output=True, timeout=60)
        require(probe.exists() and result.returncode > 0 and not (dest / "group").exists(), str(result))
        require(outside.read_bytes() == b"keep", "modified outside file")
    require(before == (status(src), index_digest(src), [digest((src / p).read_bytes()) for p in files]),
            "source state changed")


def main(argv):
    if len(argv) != 2 or not Path(argv[1]).is_file() or not os.access(argv[1], os.X_OK):
        print("usage: python3 tests/scattered.py ./bloodtrees", file=sys.stderr)
        return 2
    if not sys.platform.startswith("linux"):
        print("tests/scattered.py requires Linux Btrfs", file=sys.stderr)
        return 2
    binary = Path(argv[1]).resolve()
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-scattered-")).resolve()
    print("Retained fixture:", scratch)
    ENV["XDG_CONFIG_HOME"] = str(scratch / "isolated")
    require(run(scratch, "stat", "-f", "-c", "%T", ".") == "btrfs", "scratch is not Btrfs")
    checks(binary, scratch)
    patched_checkout(binary, scratch)
    print("ok: scattered dirty ranges shared in place; bytes, inodes, status and index preserved")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
