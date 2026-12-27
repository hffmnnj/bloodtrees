#!/usr/bin/env python3
"""Older revisions with block insertions, holes and unaligned edits."""
from pathlib import Path
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from pool import unique
from run import ENV, digest, exclusive, inode, payload, require, run, verify
from stream import BLOCK, fixture, layouts


def changed():
    for tag, case in layouts():
        (_, target, donor), = case
        # In this combined repo, the unmodified delete donor would be an
        # exact match for the insert target. Keep testing both deltas.
        if tag == "delete":
            prefix = payload("delete-only", BLOCK)
            target, donor = prefix + target[BLOCK:], prefix + donor[BLOCK:]
        yield tag, target, donor
    # The one-block shift begins on the last block of a pipe window.
    # Preserve two equal regions separated by one edited page.
    body = payload("edge", 161 * BLOCK)
    yield "edge", (body[:7 * BLOCK] + payload("insert", BLOCK) + body[7 * BLOCK:80 * BLOCK]
                   + payload("edit", BLOCK) + body[81 * BLOCK:]), body
    yield "empty", bytes(257 * BLOCK + 1), body
    yield "aligned-eof", body[BLOCK:], body
    # A partial block can move only if it ends both files.
    chunk = body + b"x"
    yield "short-tail", chunk[BLOCK:], chunk
    yield "new-tail", chunk[BLOCK:-1] + b"y", chunk
    yield "long-tail", body[:-1], body[BLOCK:-1]
    # Move in both directions across many read windows and ring wraps.
    # Keep an odd-sized last page at its original address.
    data = payload("neighbors", 768 * BLOCK)
    tail = payload("partial", 97)
    stride = 32 * BLOCK
    swapped = bytearray(b"".join(data[i + stride:i + 2 * stride] + data[i:i + stride]
                                 for i in range(0, len(data), 2 * stride)))
    swapped[359 * BLOCK + 131] ^= 1
    yield "neighbors", data + tail, bytes(swapped) + tail
    # Roll the full pages but leave the short tail at the same offset.
    yield "rolled", data + tail, payload("header", stride) + data[:-stride] + tail
    yield "removed", data, data[stride:] + payload("append", stride)
    # All sampled bytes predict a 32-page move. Change an unsampled
    # byte in every page so no hint can authorize a range clone.
    for i in range(0, len(swapped), BLOCK):
        swapped[i + 64] ^= 1
    yield "false-hints", data, bytes(swapped)


def test(binary, root):
    ENV.update(XDG_CONFIG_HOME=str(root / "xdg"), GIT_OPTIONAL_LOCKS="0")
    require(run(root, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to Btrfs")
    src, info, expected, current = fixture(root, "layouts", changed())
    require(not set(expected.values()).intersection(current.values()), "exact copy bypasses delta test")
    before = [(inode(src / p), (src / p).stat().st_mtime_ns) for p in current]
    index = (src / ".git/index").read_bytes()
    want = {"insert": 16, "delete": 0, "clear": 0, "extend": 1,
            "one-byte": 1025 - 127, "replace": 1025, "edge": 2, "empty": 0, "aligned-eof": 0,
            "short-tail": 0, "new-tail": 1, "long-tail": 1, "neighbors": 1,
            "rolled": 32, "removed": 32, "false-hints": 768}
    for mode in ("linked", "standalone"):
        tree = root / mode
        run(src, binary, "add", tree, info["target_revision"], *(["--linked"] if mode == "linked" else []))
        verify(tree, info["target_revision"], expected)
        for name, blocks in want.items():
            source, dest = src / name, tree / name
            require(inode(source) != inode(dest), f"hardlinked {dest}")
            private = exclusive([dest])
            require(private == BLOCK * blocks, f"{name}: {private} private bytes, expected {BLOCK * blocks}")
            require(unique([source, dest]) - unique([source]) == private, f"extent union: {name}")
        require((tree / "empty").stat().st_blocks == 0, "zero-only file allocated blocks")
        edited = {"edge", "insert", "empty", "neighbors"}
        for name in edited:
            with (tree / name).open("r+b") as stream:
                stream.seek(9 * BLOCK)
                stream.write(payload(("change", name), BLOCK))
            require(digest((tree / name).read_bytes()) != expected[name], f"edit did not change {name}")
        require(set(run(tree, "git", "diff", "--name-only").splitlines()) == edited,
                "Git missed an edit")
        verify(src, info["donor_revision"], current)
        require(before == [(inode(src / p), (src / p).stat().st_mtime_ns) for p in current]
                and index == (src / ".git/index").read_bytes(), "source metadata changed")


if __name__ == "__main__":
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-layouts-")).resolve()
    print("Retained fixture:", scratch)
    test(Path(sys.argv[1]).resolve(strict=True), scratch)
    print("ok: aligned shifts, partial blocks, holes, unaligned and unrelated controls, isolation")
