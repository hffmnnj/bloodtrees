#!/usr/bin/env python3
"""Deferred shared-donor checks for compact --pool --dependencies.

Fully shared single-extent files may be skipped until a private file of
the same size needs a donor. This fixture keeps several distinct shared
contents waiting across an earlier tree and a 128-item batch flush, then
requires exact private coverage: clones match by content (not leaf or
physical identity), a mixed shared/private file counts only its private
half, and a same-leaf variant counts all but its one different block.

Usage: python3 tests/deferred.py ./bloodtrees
Scratch directories come from tempfile.mkdtemp (TMPDIR) and are retained.
"""

import os
import re
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bench"))
from run import digest, payload, require, run  # noqa: E402
from pool import unique  # noqa: E402

SIZE = 1 << 18  # >= the 256 KiB large-file threshold in pool_ignored
FILLERS = 140  # sub-threshold files spanning a 128-item batch flush
EXPECTED = SIZE + SIZE + SIZE // 2 + (SIZE - 4096)


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    with path.open("rb") as stream:
        os.fsync(stream.fileno())


def reflink(source, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    run(dest.parent, "cp", "--reflink=always", str(source), str(dest))


def record(path):
    st = os.lstat(path)
    return (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_nlink, st.st_size,
            digest(path.read_bytes()))


def snapshot(trees, files):
    indexes = [(run(tree, "git", "status", "--porcelain"),
                run(tree, "git", "ls-files", "-s")) for tree in trees]
    return ([record(path) for path in files], indexes)


def build(scratch):
    repo = scratch / "repo"
    repo.mkdir()
    run(repo, "git", "init", "-q", "-b", "main")
    write(repo / ".gitignore", b"node_modules/\n")
    run(repo, "git", "add", "--", ".gitignore")
    run(repo, "git", "-c", "user.name=Deferred", "-c",
        "user.email=deferred@example.invalid", "commit", "-qm", "seed")
    a, b = scratch / "a", scratch / "b"
    for tree in (a, b):
        run(repo, "git", "worktree", "add", "-q", "--detach", tree)

    data = {key: payload(f"deferred-{key}", SIZE) for key in "abc"}
    groups = {
        "a": [a / "node_modules/00-a/shared-a.bin",
              a / "node_modules/00-a/shared-a-copy.bin"],
        "b": [a / "node_modules/00-b/shared-b.bin",
              a / "node_modules/00-b/shared-b-copy.bin"],
        "c": [a / "node_modules/00-c/variant.bin",
              a / "node_modules/00-c/variant-copy.bin"],
    }
    for key, (original, copy) in groups.items():
        write(original, data[key])
        reflink(original, copy)  # same extent, distinct inode and leaf

    b_copy = b / "node_modules/00-a/a-copy.bin"
    reflink(groups["a"][0], b_copy)  # duplicate mapping, another name/tree
    targets = [b / "node_modules/02-target/a-clone.bin",
               b / "node_modules/02-target/b-clone.bin",
               b / "node_modules/02-target/mixed.bin",
               b / "node_modules/02-target/variant.bin"]
    write(targets[0], data["a"])
    write(targets[1], data["b"])  # differently named clone of non-first B
    reflink(groups["b"][0], targets[2])
    with targets[2].open("r+b") as stream:  # COW: private second half, same bytes
        stream.seek(SIZE // 2)
        require(stream.write(data["b"][SIZE // 2:]) == SIZE // 2, "mixed write")
    write(targets[3], payload("deferred-variant-diff", 4096) + data["c"][4096:])
    fillers = [b / "node_modules/01-filler" / f"f{i:03}.bin" for i in range(FILLERS)]
    for i, path in enumerate(fillers):
        write(path, payload(f"deferred-filler-{i}", SIZE // 2))

    donors = [path for group in groups.values() for path in group]
    for group in groups.values():
        require(len({path.stat().st_ino for path in group}) == 2
                and all(path.stat().st_nlink == 1 for path in group), "reflink fixture")
        require(unique(group) == SIZE, "shared group is not one extent")
    require(unique(donors) == 3 * SIZE, "shared contents are not distinct")
    require(unique(groups["b"] + [targets[2]]) == SIZE + SIZE // 2, "mixed fixture")
    return repo, (a, b), donors + [b_copy] + targets, donors + [b_copy] + fillers + targets


def matched(output, label):
    found = re.search(label + r":? (\d+) matching private bytes", output)
    require(found, f"bad pool output: {output!r}")
    return int(found.group(1))


def check(binary, scratch):
    repo, trees, main_files, all_files = build(scratch)
    args = [str(binary), "compact", "--pool", *map(str, trees), "--dependencies"]
    before = snapshot((repo, *trees), all_files)
    before_union = unique(main_files)
    preview = run(repo, *args)
    require(matched(preview, "Preview only") == EXPECTED, f"preview bytes: {preview}")
    require(snapshot((repo, *trees), all_files) == before
            and unique(main_files) == before_union, "preview wrote files")
    applied = run(repo, *args, "--apply")
    require(matched(applied, "Remapped") == EXPECTED, f"remapped bytes: {applied}")
    require(snapshot((repo, *trees), all_files) == before, "apply changed bytes/inodes/index")
    require(before_union - unique(main_files) == EXPECTED, "union reduction mismatch")
    repeat = run(repo, *args)
    require(matched(repeat, "Preview only") == 0, f"repeat counted shared bytes: {repeat}")
    require(snapshot((repo, *trees), all_files) == before
            and unique(main_files) == before_union - EXPECTED, "repeat preview wrote files")


def main(argv):
    if len(argv) != 2 or not Path(argv[1]).is_file() or not os.access(argv[1], os.X_OK):
        print("usage: python3 tests/deferred.py ./bloodtrees", file=sys.stderr)
        return 2
    if not sys.platform.startswith("linux"):
        print("tests/deferred.py requires Linux Btrfs", file=sys.stderr)
        return 2
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-deferred-")).resolve()
    print("Retained fixture:", scratch)
    require(run(scratch, "stat", "-f", "-c", "%T", ".") == "btrfs", "scratch is not Btrfs")
    check(Path(argv[1]).resolve(), scratch)
    print(f"ok: deferred --dependencies preview/remap {EXPECTED} bytes, union verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
