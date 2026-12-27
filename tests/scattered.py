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


def streamed_delta(binary, scratch):
    # An older revision against newer/dirty donors: grow and shrink the
    # donor relative to the blob, keep one same-length file, and cross a
    # non-block EOF in every case. Same-length-only patching would fall
    # back to a full private checkout for the length changes.
    src = scratch / "stream-src"
    run(scratch, "git", "init", "-q", "-b", "main", src)
    identical = payload("stream-identical", 280_003)
    grow = payload("stream-grow", 320_001)
    grow_src = bytearray(grow)
    grow_src[64 * BLOCK:65 * BLOCK] = payload("stream-grow-edit", BLOCK)
    grow_src += payload("stream-grow-tail", 65_538)
    shrink = payload("stream-shrink", 340_007)
    shrink_src = bytearray(shrink[:300_005])
    shrink_src[10 * BLOCK:11 * BLOCK] = payload("stream-shrink-edit", BLOCK)
    same = payload("stream-same", 1_048_579)
    same_src = bytearray(same)
    same_src[200 * BLOCK:201 * BLOCK] = payload("stream-same-head", BLOCK)
    same_head = bytes(same_src)
    same_src[240 * BLOCK:241 * BLOCK] = payload("stream-same-dirty", BLOCK)
    tail = payload("stream-tail", 300_007)
    tail_src = bytearray(tail[:-123])
    tail_src[20 * BLOCK:21 * BLOCK] = payload("stream-tail-edit", BLOCK)
    target = {"stream/00": identical, "stream/01": grow, "stream/02": shrink,
              "stream/03": same, "stream/04": tail}
    working = {"stream/00": identical, "stream/01": bytes(grow_src),
               "stream/02": bytes(shrink_src), "stream/03": bytes(same_src),
               "stream/04": bytes(tail_src)}
    for name, data in target.items():
        path = src / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (src / "stream/01").chmod(0o755)
    run(src, "git", "add", "stream")
    commit(src, "older revision")
    older = run(src, "git", "rev-parse", "HEAD")
    head = dict(working)
    head["stream/03"] = same_head
    for name, data in head.items():
        (src / name).write_bytes(data)
    run(src, "git", "add", "stream")
    commit(src, "newer revision")
    (src / "stream/03").write_bytes(working["stream/03"])
    fixture_status = status(src)
    require(fixture_status == "M stream/03", f"fixture status: {fixture_status!r}")

    def source_state():
        paths = [src / p for p in working]
        return (status(src), index_digest(src),
                [digest(p.read_bytes()) for p in paths],
                [(p.stat().st_dev, p.stat().st_ino) for p in paths])

    before = source_state()
    def check(dest, report):
        require("5/5 paths cloned" in report, report)
        require(run(dest, "git", "rev-parse", "HEAD") == older and not status(dest),
                "destination revision or status")
        for name, data in target.items():
            got = dest / name
            require(got.read_bytes() == data and got.stat().st_nlink == 1, name)
            require(not got.samefile(src / name), f"shared inode: {name}")
            require(exclusive([got]) <= 128 * 1024, f"streamed file mostly private: {name}")
        require(os.access(dest / "stream/01", os.X_OK) and
                not os.access(dest / "stream/00", os.X_OK), "executable bit changed")
        private = exclusive([dest / p for p in target])
        require(private <= 192 * 1024, f"streamed group mostly private: {private}")
        require(before == source_state(), "source state changed")

    for mode, args in (("linked", ["--linked"]), ("independent", [])):
        dest = scratch / mode
        check(dest, run(src, binary, "add", dest, older, *args))
        require((dest / ".git").is_dir() == (mode == "independent"), "wrong Git ownership")

    wrapper = blob_proxy(scratch / "stream-bin/git")
    for fault, message in (("oversize", "oversized Git blob"), ("nonzero", "unexpected Git blob"),
                           ("corrupt", "failed to verify patched candidate"), ("fragment", "")):
        probe = scratch / f"stream-probe-{fault}"
        dest = scratch / f"stream-{fault}"
        env = dict(ENV, FAULT=fault, PROBE=str(probe), REAL_GIT=shutil.which("git"),
                   PATH=f"{wrapper.parent}:{ENV['PATH']}")
        result = subprocess.run([binary, "add", dest, older, "--linked"], cwd=src,
                                env=env, capture_output=True, text=True, timeout=60)
        require(probe.exists(), f"no cat-file for {fault}: {result}")
        if message:
            require(result.returncode > 0 and message in result.stderr and
                    not (dest / "stream").exists(), f"{fault}: {result}")
        else:
            require(result.returncode == 0, str(result))
            check(dest, result.stdout)
    require(before == source_state(), "source state changed")


def blob_proxy(wrapper):
    # Packet-mode writes force unaligned reads without relying on timing.
    wrapper.parent.mkdir()
    wrapper.write_text("""#!/usr/bin/env python3
import fcntl, os, subprocess, sys
from pathlib import Path

real = os.environ["REAL_GIT"]
args = [real, *sys.argv[1:]]
batch = args[-2:] == ["cat-file", "--batch"]
probe = Path(os.environ["PROBE"])
if "cat-file" not in args or batch != probe.is_dir():
    os.execv(real, args)
if batch:
    ids = sys.stdin.buffer.read()
    (probe / str(os.getpid())).write_bytes(ids)
    data = bytearray(subprocess.check_output(args, input=ids))
else:
    probe.touch()
    data = bytearray(subprocess.check_output(args))
fault = os.environ["FAULT"]
if fault == "header":
    # Break the second frame, after a complete first blob.
    end = data.index(10)
    data[end + int(data[:end].split()[-1]) + 2] ^= 1
elif fault == "delimiter":
    data[-1] = ord("!")
elif fault == "short":
    del data[-2:]
elif fault == "corrupt":
    data[-2 if batch else -1] ^= 1
if fault == "fragment":
    fcntl.fcntl(1, fcntl.F_SETFL, fcntl.fcntl(1, fcntl.F_GETFL) | os.O_DIRECT)
    for pos in range(0, len(data), 3001):
        packet = data[pos:pos + 3001]
        if os.write(1, packet) != len(packet):
            sys.exit(8)
else:
    sys.stdout.buffer.write(data)
    if fault == "oversize":
        sys.stdout.buffer.write(b"x")
    if fault == "nonzero":
        sys.exit(7)
""")
    wrapper.chmod(0o755)
    return wrapper


def mixed_batch(binary, scratch):
    # Exercise the streaming hash workers with both real hashes and deferred
    # checks. Some edited donors cross below the target-size threshold.
    src = scratch / "batch"
    run(scratch, "git", "init", "-q", "-b", "main", "--object-format=sha256", src)
    (src / "data").mkdir()
    names = [f"data/{i:03}.bin" for i in range(72)]
    for i, name in enumerate(names):
        (src / name).write_bytes(payload(i, 262144 + 73 if i % 4 == 0 else 8192))
    run(src, "git", "add", "--", "data")
    commit(src, "older")
    revision = run(src, "git", "rev-parse", "HEAD")
    target = {p: digest((src / p).read_bytes()) for p in names}
    for i in range(0, len(names), 4):
        with (src / names[i]).open("r+b") as stream:
            stream.seek(2 * BLOCK)
            stream.write(payload(f"new-{i}", BLOCK))
            if i % 8 == 0:
                stream.truncate(262144 - 1)
    run(src, "git", "add", "--", "data")
    commit(src, "newer")
    current = {p: digest((src / p).read_bytes()) for p in names}
    dest = scratch / "batch-tree"
    report = run(src, binary, "add", dest, revision, "--linked")
    require("72/72 paths cloned" in report, report)
    require(run(dest, "git", "rev-parse", "HEAD") == revision, "wrong batch revision")
    require(not status(dest) and not status(src), "dirty batch checkout")
    for name in names:
        require(digest((dest / name).read_bytes()) == target[name], name)
        require((dest / name).stat().st_nlink == 1 and digest((src / name).read_bytes()) == current[name],
                f"source mutation or link: {name}")
    changed_bytes = (18 + 9 * 2) * BLOCK
    require(exclusive([dest / p for p in names]) == changed_bytes, "unexpected batch extents")

    wrapper = blob_proxy(scratch / "group-bin/git")
    index = index_digest(src)
    for fault, error in (("fragment", ""), ("header", "unexpected Git batch header"),
                         ("delimiter", "missing Git batch delimiter"), ("short", "unexpected Git blob"),
                         ("oversize", "oversized Git blob"), ("nonzero", "unexpected Git blob"),
                         ("corrupt", "failed to verify patched candidate")):
        probe = scratch / f"requests-{fault}"
        probe.mkdir()
        dest = scratch / f"batch-{fault}"
        env = dict(ENV, REAL_GIT=shutil.which("git"), PROBE=str(probe), FAULT=fault,
                   PATH=f"{wrapper.parent}:{ENV['PATH']}")
        result = subprocess.run([binary, "add", dest, "--linked", revision], cwd=src,
                                env=env, text=True, capture_output=True, timeout=60)
        groups = [f.read_bytes().splitlines() for f in probe.iterdir()]
        require(groups and all(1 < len(g) <= 32 for g in groups), f"missing batched requests: {result}")
        if error:
            require(result.returncode > 0 and error in result.stderr and not (dest / "data").exists(), str(result))
        else:
            require(result.returncode == 0 and not status(dest), str(result))
            require({k: digest((dest / k).read_bytes()) for k in names} == target, "bad batch data")
        require(index_digest(src) == index and not status(src), "batch changed source Git state")
    require({k: digest((src / k).read_bytes()) for k in names} == current, "batch changed source files")

    # Restrict only the new CLI process. Test both early cloning at HEAD
    # and patching an older revision without silently falling back to copies.
    import resource

    def restrict():
        resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))

    for label, rev, expected, private in (("clean", "HEAD", current, 0),
                                         ("older", revision, target, changed_bytes)):
        dest = scratch / f"limited-{label}"
        result = subprocess.run([binary, "add", dest, "--linked", rev], cwd=src, preexec_fn=restrict,
                                env=dict(ENV, BLOOD_THREADS="8"), text=True, capture_output=True, timeout=60)
        require(result.returncode == 0 and "72/72 paths cloned" in result.stdout, str(result))
        require(not status(dest) and index_digest(src) == index, "limited checkout changed Git state")
        require({k: digest((dest / k).read_bytes()) for k in names} == expected, "limited checkout bytes")
        require(exclusive([dest / p for p in names]) == private, "limited checkout lost sharing")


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
    streamed_delta(binary, scratch)
    mixed_batch(binary, scratch)
    print("ok: scattered dirty ranges shared in place; streamed grow/shrink "
          "deltas shared; bytes, inodes, status and index preserved")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
