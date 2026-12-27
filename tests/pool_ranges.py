#!/usr/bin/env python3
"""Two donors, unaligned EOFs and the 16 MiB remap limit on Linux Btrfs."""
import os
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bench"))
from run import ENV, digest, payload, require, run  # noqa: E402
from pool import unique  # noqa: E402

BLOCK, TAIL, PREFIX = 4096, 1234, 2000
# One letter per 4 KiB block. P/A: target matches primary/sibling;
# W: sibling matches primary, N: no match. The first rows cross 32 KiB
# and 64 KiB intact. Later rows switch donors exactly on those boundaries.
SWITCHES = ("PAPANPPA" "AAPNAAAP" "PPANNPPP" "AAPAPPPP"
            "AAPPAPPP" "AANNPPPP" "AAAPPANN" "PPPPAAAA" "PPAA")
LONG = (24 << 20) // BLOCK + 8
LAYOUT = SWITCHES + "W" * 4 + "N" * 8 + "P" * LONG + "N" * 8 + "P" * 16
SHORT = len(LAYOUT)  # primary ends PREFIX bytes into a full target block
LAYOUT += "N" * 9 + "A" * 17  # last block is a matching partial EOF


def contents():
    size = (len(LAYOUT) - 1) * BLOCK + TAIL
    p = bytearray(payload("pool-ranges:primary", SHORT * BLOCK + PREFIX))
    a = bytearray(payload("pool-ranges:sibling", size))
    b = bytearray(payload("pool-ranges:target", size))
    for i, match in enumerate(LAYOUT):
        block = slice(i * BLOCK, (i + 1) * BLOCK)
        if match == "P":
            b[block] = p[block]
        if match == "A":
            b[block] = a[block]
        if match == "W":
            a[block] = p[block]
        if i == SHORT:
            b[i * BLOCK:len(p)] = p[block]
        require((p[block] == b[block], a[block] == b[block], p[block] == a[block]) ==
                (match == "P", match == "A", match == "W"), f"wrong donors at {i}")
    require(p[-PREFIX:] == b[SHORT * BLOCK:len(p)] and len(b) % BLOCK == TAIL, "EOF fixture")
    return p, a, b


def fixture(root):
    primary, sibling, target = [root / name for name in ("primary", "sibling", "target")]
    run(root, "git", "init", "-q", "-b", "main", primary)
    p, a, b = contents()
    for tree, data in ((sibling, a), (target, b), (primary, p)):
        (primary / "ranges.bin").write_bytes(data)
        run(primary, "git", "add", "--", "ranges.bin")
        run(primary, "git", "-c", "user.name=PoolRanges", "-c", "user.email=pool-ranges@example.invalid",
            "commit", "-qm", tree.name)
        if tree != primary:
            run(primary, "git", "worktree", "add", "-q", "--detach", tree)
        require((tree / "ranges.bin").read_bytes() == data, f"wrong checkout: {tree}")
        require(not run(tree, "git", "status", "--porcelain"), f"dirty checkout: {tree}")
    return primary, sibling, target


def snapshot(files):
    records = []
    for path in files:
        st = path.stat()
        tree = path.parent
        admin = Path(run(tree, "git", "rev-parse", "--absolute-git-dir"))
        records.append((st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns, digest(path.read_bytes()),
                        digest((admin / "index").read_bytes()), run(tree, "git", "rev-parse", "HEAD"),
                        run(tree, "git", "--no-optional-locks", "status", "--porcelain")))
    return records


def check_extents(files, total, expected):
    # btrfs du can mark a whole donor extent shared when just a part is
    # cloned. Subtract the other files' physical union for exact counts.
    measured = unique(files)
    require(measured == total, f"extent union {measured} != {total}")
    for path, want in zip(files, expected, strict=True):
        actual = measured - unique([other for other in files if other != path])
        require(actual == want, f"{path}: {actual} private bytes, expected {want}")


def check(binary, root):
    primary, sibling, target = fixture(root)
    files = [tree / "ranges.bin" for tree in (primary, sibling, target)]
    before = snapshot(files)
    full = [(p.stat().st_size + BLOCK - 1) // BLOCK * BLOCK for p in files]
    check_extents(files, sum(full), full)
    p, a, w = [LAYOUT.count(key) * BLOCK for key in "PAW"]
    after = [full[0] - p - w, full[1] - a - w, full[2] - p - a]
    for apply, repeat in ((False, False), (True, False), (False, True), (True, True)):
        flags = ["--apply"] if apply else []
        result = run(primary, binary, "compact", "--pool", sibling, target, *flags)
        matches = (0, 0) if repeat else (w, p + a)
        prefix = "Remapped" if apply else "Preview only:"
        require(result.splitlines() == [
            f"{matches[0]} private bytes; 1 candidates; 0 unavailable: {sibling}",
            f"{matches[1]} private bytes; 1 candidates; 0 unavailable: {target}",
            f"{prefix} {sum(matches)} matching private bytes across 2 worktrees"], result)
        require(snapshot(files) == before, "bytes, identities or Git state changed")
        if apply or repeat:
            check_extents(files, sum(full) - p - a - w, after)
        else:
            check_extents(files, sum(full), full)
    print(f"ok: {p + a + w} bytes shared, exact donor boundaries, zero repeat matches")


if __name__ == "__main__":
    if len(sys.argv) != 2 or not sys.platform.startswith("linux") or not os.access(sys.argv[1], os.X_OK):
        sys.exit("usage: python3 tests/pool_ranges.py ./bloodtrees (Linux Btrfs)")
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-pool-ranges-")).resolve()
    print("Retained fixture:", scratch)
    ENV["XDG_CONFIG_HOME"] = str(scratch / "isolated")
    require(run(scratch, "stat", "-f", "-c", "%T", ".") == "btrfs", "scratch is not Btrfs")
    check(Path(sys.argv[1]).resolve(), scratch)
