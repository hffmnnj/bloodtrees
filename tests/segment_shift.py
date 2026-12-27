#!/usr/bin/env python3
"""Black-box checks for compact --segments --shifted.

Fixtures are first compressed privately with compact --zstd.  Without
--shifted only the same-offset control may match.  With it, full
128 KiB units moved by whole units between distinct files in the same
ignored scope may match; holes, changed bytes, short tails, plain
units, same-inode names and the other scope must stay private.
"""

import json
import os
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pack import (  # noqa: E402
    ENCODED,
    ENV,
    INLINE,
    MIN,
    SHARED,
    TAIL,
    extent_check,
    fiemap,
    packed,
    proc,
    put,
    repo,
    require,
    run,
    snapshot,
)
from segments import blob, private_units, require_changed, row_at, shared_unit, unit_row  # noqa: E402

FIELDS = ("files", "segments", "matched_bytes", "unavailable")
EMPTY = (0, 0, 0)


def repeated_donor(binary, scratch):
    # A contains two Xs, one already shared, and two private Zs.
    # The second Z can only use C after C receives the first one.
    root = scratch / "repeated"
    root.mkdir()
    primary = root / "primary"
    repo(primary)
    trees = [root / label for label in "abcd"]
    a, b, c, d = trees
    paths = []
    data = [blob("x", "x", "z", "z"), blob("b", "x"), blob("x", "c", "z"), blob("x", "d")]
    for tree, contents in zip(trees, data, strict=True):
        run(primary, "git", "worktree", "add", "-q", "--detach", tree)
        path = put(tree, "build/repeats.ignored", contents)
        extent_check(path, len(contents))
        paths.append(path)
    require(json.loads(run(primary, binary, "compact", "--zstd", *trees, "--apply", "--json"))["files"] == 4,
            "expected four compressed outputs")

    def count(*args):
        doc = json.loads(run(primary, binary, "compact", "--segments", *args, "--json"))
        require(doc["complete"] and not doc["unavailable"] and doc["matched_bytes"] == MIN * doc["segments"], doc)
        return doc["segments"]

    require(count(a, b, "--apply") == count(c, d, "--apply") == 1, "shared setup")
    before = snapshot(root, [primary, *trees], [primary])
    require(count(*trees) == 2, "aligned setup")
    require(count(*trees, "--shifted") == count(*reversed(trees), "--shifted") == 3, "order-dependent coverage")
    require(snapshot(root, [primary, *trees], [primary]) == before, "repeat preview changed files")
    require(count(*trees, "--shifted", "--apply") == 3, "shifted repeated donor")
    shared_unit(paths[0], paths[2], 2)
    require(unit_row(paths[0], 3)[1] == unit_row(paths[2], 2)[1], "missing repeated Z")
    require(unit_row(paths[0], 0)[3] & SHARED, "missing repeated X")
    require(count(*trees, "--shifted") == count(*reversed(trees), "--shifted") == 0, "second pass found repeats")
    require([p.read_bytes() for p in paths] == data, "repeated donor data changed")


def main(argv):
    if len(argv) != 2 or not sys.platform.startswith("linux"):
        print("usage: python3 -B tests/segment_shift.py ./bloodtrees (Linux Btrfs)", file=sys.stderr)
        return 2
    binary = Path(argv[1]).resolve(strict=True)
    require(binary.is_file() and os.access(binary, os.X_OK), "not executable")
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-segment-shifted-")).resolve()
    print("Retained fixture:", scratch)
    require(run(scratch, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to a Btrfs directory")
    ENV.update(XDG_CONFIG_HOME=str(scratch / "xdg"), GIT_OPTIONAL_LOCKS="0")
    root = scratch / "fixture"
    root.mkdir()
    primary, a, b = root / "primary", root / "linked-a", root / "linked-b"
    repo(primary)
    for tree in (a, b):
        run(primary, "git", "worktree", "add", "-q", "--detach", tree)
    trees, registries = (primary, a, b), (primary,)

    encoded = []

    def add(tree, name, data):
        path = put(tree, name, data)
        encoded.append(path)
        return path

    # Same-offset control: the only match allowed without --shifted.
    base_src = add(a, "target/base-src.ignored", blob("shift-base", "base-src-1"))
    base_dst = add(b, "target/base-dst.ignored", blob("shift-base", "base-dst-1"))
    # Insertion: the shared unit moves from offset 0 to offset MIN.
    insert_src = add(a, "target/insert-src.ignored", blob("shift-insert", "insert-src-1"))
    insert_dst = add(b, "target/insert-dst.ignored", blob("insert-dst-0", "shift-insert", "insert-dst-2"))
    # Deletion: the shared unit moves from offset MIN to offset 0.
    delete_src = add(a, "target/delete-src.ignored", blob("delete-src-0", "shift-delete", "delete-src-2"))
    delete_dst = add(b, "target/delete-dst.ignored", blob("shift-delete", "delete-dst-1"))
    # Two adjacent units move together, by two whole units.
    run_src = add(a, "target/run-src.ignored", blob("shift-run-0", "shift-run-1", "run-src-2"))
    run_dst = add(
        b, "target/run-dst.ignored",
        blob("run-dst-0", "run-dst-1", "shift-run-0", "shift-run-1", "run-dst-4"),
    )
    # Controls: every key below is otherwise unique.
    changed_src = add(a, "target/changed-src.ignored", blob("changed-src-0", "changed-src-1"))
    changed_dst = add(b, "target/changed-dst.ignored", blob("changed-dst-0", "changed-dst-1", "changed-dst-2"))
    tail_src = add(a, "target/tail-src.ignored", blob("tail-src-0", tail="shift-tail"))
    tail_dst = add(b, "target/tail-dst.ignored", blob("tail-dst-0", "tail-dst-1", tail="shift-tail"))
    scope_src = add(a, "target/scope-src.ignored", blob("shift-scope", "scope-src-1"))
    scope_dst = add(b, "build/scope-dst.ignored", blob("scope-dst-0", "shift-scope"))
    zero = b"\x00" * MIN
    hole_src = add(a, "target/hole-src.ignored", zero + packed("hole-src-1", MIN))
    hole_dst = add(b, "target/hole-dst.ignored", packed("hole-dst-0", MIN) + zero + packed("hole-dst-2", MIN))
    # Repeated unit: copies moved within this one inode must not self-match.
    twin_one = add(b, "target/twin-one.ignored", blob("twin-uniq-0", "twin-uniq-0"))
    same_src = add(a, "target/same-src.ignored", blob("same-uniq-0", "same-uniq-1"))
    for path in encoded:
        extent_check(path, path.stat().st_size)

    zstd = json.loads(run(primary, binary, "compact", "--zstd", a, b, "--apply", "--json"))
    require(zstd["complete"] and not zstd["unavailable"] and zstd["files"] == len(encoded), zstd)
    for path in encoded:
        private_units(path, path.stat().st_size // MIN, tail=path in (tail_src, tail_dst))

    # A new hole where the recipient unit would be: it still reads as
    # the donor's zero unit, but has no encoded extent to remap.
    run(b, "fallocate", "-p", "-o", str(MIN), "-l", str(MIN), hole_dst)
    # Same inode under a second name (cross-tree, and a link-pair twin).
    twin_two = b / "target/twin-two.ignored"
    twin_two.hardlink_to(twin_one)
    same_dst = b / "target/same-dst.ignored"
    same_dst.hardlink_to(same_src)
    require(twin_two.samefile(twin_one) and same_dst.samefile(same_src), "same-inode fixtures")
    # A plain (never compressed) copy of a shifted unit.
    plain_dst = put(b, "target/plain-dst.ignored", blob("plain-dst-0", "shift-insert"))
    extent_check(plain_dst, plain_dst.stat().st_size)
    require(
        all(row[0] + row[2] <= MIN or row[0] >= 2 * MIN for row in fiemap(hole_dst))
        and hole_dst.read_bytes()[MIN:2 * MIN] == zero,
        "hole fixture",
    )

    def doc_of(args):
        doc = json.loads(run(primary, binary, *args))
        require(isinstance(doc, dict) and {"version", "complete", "apply", "worktrees", *FIELDS} <= doc.keys(), doc)
        require(
            type(doc["version"]) is int and doc["version"] == 1
            and doc["complete"] is True and doc["apply"] is ("--apply" in args),
            doc,
        )
        for field in FIELDS:
            require(type(doc[field]) is int and doc[field] >= 0, doc)
        require(doc["matched_bytes"] == doc["segments"] * MIN and doc["unavailable"] == 0, doc)
        rows = doc["worktrees"]
        require([row["path"] for row in rows] == [str(a), str(b)], doc)
        for row in rows:
            require({"path", "error", *FIELDS} <= row.keys() and not row["error"], row)
            for field in FIELDS:
                require(type(row[field]) is int and row[field] >= 0, row)
            require(row["matched_bytes"] == row["segments"] * MIN, row)
        for field in FIELDS:
            require(doc[field] == sum(row[field] for row in rows), f"wrong {field} sum: {doc}")
        return doc

    def totals(doc):
        return (
            doc["files"], doc["segments"], doc["matched_bytes"],
            [(row["files"], row["segments"], row["matched_bytes"]) for row in doc["worktrees"]],
        )

    def rel(path):
        return str(path.relative_to(root))

    def private_row(row):
        return bool(row[3] & ENCODED and not row[3] & (SHARED | INLINE))

    def moved_shared_bytes(one, other):
        # Per-unit FIEMAP (one-byte queries, as in segments.unit_row):
        # logical bytes in whole units whose physical extent appears in
        # other, at any file offset.  Slots with no encoded extent (a
        # hole or a plain unit) contribute nothing.
        def physicals(path):
            found = []
            for off, _, length, flags in fiemap(path):
                if flags & ENCODED:
                    for at in range(off, off + length - MIN + 1, MIN):
                        found.append(unit_row(path, at // MIN)[1])
            return found

        other_physical = set(physicals(other))
        return MIN * sum(1 for physical in physicals(one) if physical in other_physical)

    def require_matrix(one, other, expected):
        for si in range(one.stat().st_size // MIN):
            for di in range(other.stat().st_size // MIN):
                first, second = unit_row(one, si), unit_row(other, di)
                same = first[1] == second[1]
                require(same == ((si, di) in expected), f"physical matrix {one}#{si} {other}#{di}: {same}")
                if same:
                    require(
                        all(row[3] & ENCODED and row[3] & SHARED for row in (first, second)),
                        f"shared unit not encoded/shared: {one}#{si} {other}#{di}",
                    )

    before = snapshot(root, trees, registries)

    # The opt-in pass includes both aligned and shifted matches.
    superset = doc_of(["compact", "--segments", "--shifted", a, b, "--json"])
    require(totals(superset) == (4, 5, 5 * MIN, [(0, 0, 0), (4, 5, 5 * MIN)]), superset)
    require(snapshot(root, trees, registries) == before, "shifted preview mutated the fixture")

    base_expect = (1, 1, MIN, [(0, 0, 0), (1, 1, MIN)])
    preview = doc_of(["compact", "--segments", a, b, "--json"])
    require(totals(preview) == base_expect, preview)
    require(snapshot(root, trees, registries) == before, "unflagged preview mutated the fixture")
    applied = doc_of(["compact", "--segments", a, b, "--json", "--apply"])
    require(totals(applied) == base_expect, applied)
    after_base = snapshot(root, trees, registries)
    require_changed(before, after_base, {rel(base_src), rel(base_dst)})
    shared_unit(base_src, base_dst, 0)
    require(moved_shared_bytes(base_src, base_dst) == MIN, "same-offset control")
    # The shifted units are still private after the unflagged pass.
    require_matrix(insert_src, insert_dst, set())
    require(insert_dst.stat().st_size == 3 * MIN, "insert fixture changed size")

    bad = [
        ["compact", "--shifted", "--segments", a, b, "--json", "--apply"],
        ["compact", "--shifted", a, b, "--json", "--apply"],
        ["compact", "--segments", "--shifted", "--shifted", a, b, "--json", "--apply"],
        ["compact", "--segments", a, b, "--shifted", "--json", "--shifted", "--apply"],
        ["compact", "--segments", "--shifted", "--segments", a, b, "--json", "--apply"],
        ["compact", "--segments", "--shifted", "--json", "--apply"],
        ["compact", "--segments", a, b, "--shifted=yes", "--json", "--apply"],
        ["compact", "--zstd", "--shifted", a, b, "--json", "--apply"],
        ["compact", "--zstd", a, b, "--shifted", "--json", "--apply"],
        ["compact", "--zstd", a, "--shifted", b, "--json", "--apply"],
    ]
    for args in bad:
        result = proc(binary, primary, *args)
        require(result.returncode != 0, f"accepted {args}: {result.stdout!r} {result.stderr!r}")
        require(snapshot(root, trees, registries) == after_base, f"invalid apply mutated: {args}")

    shifted_expect = (3, 4, 4 * MIN, [(0, 0, 0), (3, 4, 4 * MIN)])
    variants = [
        ["compact", "--segments", "--shifted", a, b, "--json"],
        ["compact", "--segments", a, "--shifted", b, "--json"],
        ["compact", "--segments", a, b, "--shifted", "--json"],
        ["compact", "--segments", a, b, "--json", "--shifted"],
        ["compact", "--segments", "--link-pairs", a, b, "--shifted", "--json"],
        ["compact", "--segments", a, b, "--shifted", "--link-pairs", "--json"],
    ]
    for args in variants:
        doc = doc_of(args)
        require(totals(doc) == shifted_expect, (args, doc))
        require(snapshot(root, trees, registries) == after_base, f"shifted preview mutated: {args}")

    human = proc(binary, primary, "compact", "--segments", a, "--shifted", b)
    require(human.returncode == 0 and "4 compressed segments" in human.stdout, human)
    require(snapshot(root, trees, registries) == after_base, "human preview mutated the fixture")

    applied_shifted = doc_of(["compact", "--segments", a, b, "--json", "--apply", "--shifted"])
    require(totals(applied_shifted) == shifted_expect, applied_shifted)
    after = snapshot(root, trees, registries)
    require_changed(after_base, after, {rel(insert_src), rel(insert_dst), rel(delete_src), rel(delete_dst), rel(run_src), rel(run_dst)})

    # JSON totals match the actual shared physical extents, pair by pair.
    require_matrix(insert_src, insert_dst, {(0, 1)})
    require_matrix(delete_src, delete_dst, {(1, 0)})
    require_matrix(run_src, run_dst, {(0, 2), (1, 3)})
    require(moved_shared_bytes(insert_src, insert_dst) == MIN, "insert sharing")
    require(moved_shared_bytes(delete_src, delete_dst) == MIN, "delete sharing")
    require(moved_shared_bytes(run_src, run_dst) == 2 * MIN, "run sharing")

    require_matrix(changed_src, changed_dst, set())
    require(moved_shared_bytes(changed_src, changed_dst) == 0, "changed unit shared")
    require_matrix(scope_src, scope_dst, set())
    require(moved_shared_bytes(scope_src, scope_dst) == 0, "cross-scope unit shared")
    require_matrix(tail_src, tail_dst, set())
    tail_rows = (row_at(tail_src, MIN), row_at(tail_dst, 2 * MIN))
    require(
        all(row[2] == TAIL and private_row(row) for row in tail_rows) and tail_rows[0][1] != tail_rows[1][1],
        f"short tail shared: {tail_rows}",
    )
    require(unit_row(hole_src, 0)[3] & ENCODED, "hole donor not encoded")
    require(
        moved_shared_bytes(hole_src, hole_dst) == 0
        and all(row[0] + row[2] <= MIN or row[0] >= 2 * MIN for row in fiemap(hole_dst))
        and hole_dst.read_bytes()[MIN:2 * MIN] == zero,
        "hole was filled or shared",
    )
    require(
        all(private_row(unit_row(hole_dst, index)) for index in (0, 2))
        and unit_row(hole_dst, 0)[1] != unit_row(hole_src, 0)[1],
        "hole neighbours changed",
    )
    require(
        moved_shared_bytes(insert_src, plain_dst) == 0
        and all(not row[3] & (ENCODED | SHARED) for row in fiemap(plain_dst)),
        "plain unit was compressed or shared",
    )
    require(twin_two.samefile(twin_one) and same_dst.samefile(same_src), "same-inode names diverged")

    empty_expect = (0, 0, 0, [EMPTY, EMPTY])
    for args in (
        ["compact", "--segments", a, b, "--json"],
        ["compact", "--segments", a, b, "--json", "--apply"],
        ["compact", "--segments", "--shifted", a, b, "--json"],
        ["compact", "--segments", a, b, "--json", "--shifted"],
        ["compact", "--segments", a, b, "--shifted", "--link-pairs", "--json", "--apply"],
        ["compact", "--segments", "--link-pairs", "--shifted", a, b, "--json"],
    ):
        doc = doc_of(args)
        require(totals(doc) == empty_expect, (args, doc))
        require(snapshot(root, trees, registries) == after, f"repeat pass mutated: {args}")
    # The twin's repeated unit survived every --link-pairs pass private
    # and distinct: moved copies inside one inode never self-matched.
    twin_rows = (unit_row(twin_one, 0), unit_row(twin_one, 1))
    twin_data = twin_one.read_bytes()
    require(
        twin_data[:MIN] == twin_data[MIN:2 * MIN]
        and twin_rows[0][1] != twin_rows[1][1]
        and all(private_row(row) for row in twin_rows),
        "repeated unit in the hardlink twin self-matched",
    )
    repeated_donor(binary, scratch)
    print("ok: --shifted insertion, deletion, runs, privacy controls, JSON/FIEMAP, repeated donors and idempotence")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
