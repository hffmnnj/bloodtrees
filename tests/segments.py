#!/usr/bin/env python3
"""Black-box checks for segment sharing in compact --segments.

Every fixture file is first compressed privately with compact --zstd.
Only aligned, identical 128 KiB units at the same offset in the same
scope may then be shared.  Each control pair below is otherwise
eligible (ignored, untracked, encoded, same offset) except for the one
exclusion it names, so a failure localizes the broken rule.
"""

import fcntl
import json
import os
import struct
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
    packed,
    proc,
    put,
    repo,
    require,
    run,
    snapshot,
)
from pack_peers import shared_bytes  # noqa: E402

FIELDS = ("files", "matched_bytes", "segments", "unavailable")


def blob(*keys, tail=None):
    data = b"".join(packed(f"segments:{key}", MIN) for key in keys)
    return (data + packed(f"segments:{tail}", TAIL)) if tail else data


def row_at(path, offset):
    # A full-file FIEMAP request can merge adjacent compressed units.
    data = bytearray(32 + 56)
    struct.pack_into("=QQIIII", data, 0, offset, 1, 0, 0, 1, 0)
    with path.open("rb") as f:
        fcntl.ioctl(f, 0xC020660B, data)
    require(struct.unpack_from("=I", data, 20)[0] == 1, f"offset not mapped: {path}@{offset}")
    return struct.unpack_from("=QQQ16xI", data, 32)


def unit_row(path, index):
    row = row_at(path, index * MIN)
    require(row[0] == index * MIN and row[2] == MIN, f"not one 128 KiB unit: {path}#{index}: {row}")
    return row


def private_units(path, units, tail=False):
    rows = [row_at(path, index * MIN) for index in range(units + int(tail))]
    want = [(index * MIN, MIN) for index in range(units)]
    if tail:
        want.append((units * MIN, TAIL))
    require([(row[0], row[2]) for row in rows] == want, f"unit extents differ: {path}: {rows}")
    require(
        all(row[3] & ENCODED and not row[3] & (SHARED | INLINE) for row in rows),
        f"not privately encoded: {path}: {rows}",
    )


def distinct_units(one, other, index):
    first, second = unit_row(one, index), unit_row(other, index)
    require(
        first[1] != second[1]
        and all(row[3] & ENCODED and not row[3] & (SHARED | INLINE) for row in (first, second)),
        f"units already share or are not encoded: {one} {other}#{index}: {first} {second}",
    )


def shared_unit(one, other, index):
    first, second = unit_row(one, index), unit_row(other, index)
    require(
        first[1] == second[1]
        and all(row[3] & ENCODED and row[3] & SHARED for row in (first, second)),
        f"units do not share an encoded extent: {one} {other}#{index}: {first} {second}",
    )


def require_changed(before, after, changed):
    require(before[1:] == after[1:] and before[0].keys() == after[0].keys(), "Git state or paths changed")
    for name, old in before[0].items():
        new = after[0][name]
        if name in changed:
            require(old[:3] == new[:3], f"identity, timestamps, contents or policy changed: {name}")
        else:
            require(old == new, f"unexpected change: {name}")


def main(argv):
    if len(argv) != 2 or not sys.platform.startswith("linux"):
        print("usage: python3 -B tests/segments.py ./bloodtrees (Linux Btrfs)", file=sys.stderr)
        return 2
    binary = Path(argv[1]).resolve(strict=True)
    require(binary.is_file() and os.access(binary, os.X_OK), "not executable")
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-segments-")).resolve()
    print("Retained fixture:", scratch)
    require(run(scratch, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to a Btrfs directory")
    ENV.update(XDG_CONFIG_HOME=str(scratch / "xdg"), GIT_OPTIONAL_LOCKS="0")
    root = scratch / "fixture"
    root.mkdir()
    primary, a, b, c = root / "primary", root / "linked-a", root / "linked-b", root / "linked-unmentioned"
    foreign_primary, foreign = root / "foreign-primary", root / "foreign-linked"
    repo(primary)
    repo(foreign_primary)
    for tree in (a, b, c):
        run(primary, "git", "worktree", "add", "-q", "--detach", tree)
    run(foreign_primary, "git", "worktree", "add", "-q", "--detach", foreign)
    trees = (primary, a, b, c, foreign_primary, foreign)
    registries = (primary, foreign_primary)

    made = []

    def add(tree, name, data):
        path = put(tree, name, data)
        made.append(path)
        return path

    # The main pair shares whole units 0 and 2 at matching offsets and
    # nothing else: units 1 and 3 differ, and the identical 32 KiB tail
    # is a partial unit that must stay private.
    main_src = add(a, "target/main-src.ignored",
                   blob("shared-0", "main-src-1", "shared-2", "main-src-3", tail="main-tail"))
    main_dst = add(b, "target/main-dst.ignored",
                   blob("shared-0", "main-dst-1", "shared-2", "main-dst-3", tail="main-tail"))
    # Each control pair has matching first units and exactly one exclusion.
    controls = {}
    for name in ("scope", "track", "visible", "modules", "outside", "pair"):
        dest = "build" if name == "scope" else "target"
        one = add(a, f"target/{name}-src.ignored", blob(name, f"{name}-src"))
        two = add(b, f"{dest}/{name}-dst.ignored", blob(name, f"{name}-dst"))
        controls[name] = [one, two]
    rawtgt_src = add(a, "target/rawtgt-src.ignored", blob("raw-target", "rawtgt-src"))
    rawsrc_dst = add(b, "target/rawsrc-dest.ignored", blob("raw-source", "rawsrc-dest"))
    for path in made:
        extent_check(path, path.stat().st_size)

    zstd = json.loads(run(primary, binary, "compact", "--zstd", a, b, "--apply", "--json"))
    require(zstd["complete"] and not zstd["unavailable"] and zstd["files"] == len(made), zstd)
    for path in made:
        private_units(path, path.stat().st_size // MIN, tail=path in (main_src, main_dst))

    # Change classification without rewriting the compressed data.
    run(b, "git", "add", "-f", "--", "target/track-dst.ignored")
    for key, new in (("visible", b / "target/visible.bin"),
                     ("modules", b / "target/node_modules/pkg.ignored"),
                     ("outside", c / "target/not-named.ignored")):
        new.parent.mkdir(parents=True, exist_ok=True)
        controls[key][1] = controls[key][1].rename(new)
    pair_src, pair_dst = controls["pair"]
    pair_twin = b / "target/twin.ignored"
    pair_twin.hardlink_to(pair_dst)
    require(pair_twin.samefile(pair_dst) and pair_dst.stat().st_nlink == 2, "invalid pair")
    rawsrc_src = put(a, "target/rawsrc-src.ignored", blob("raw-source", "rawsrc-src"))
    rawtgt_dst = put(b, "target/rawtgt-dest.ignored", blob("raw-target", "rawtgt-dest"))
    for plain, encoded in ((rawsrc_src, rawsrc_dst), (rawtgt_dst, rawtgt_src)):
        extent_check(plain, 2 * MIN)
        require(row_at(plain, 0)[1] != unit_row(encoded, 0)[1], "plain counterpart already shared")

    for tree in (a, b, c):
        listed = run(tree, "git", "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--")
        ignored = {tree / name for name in listed.split("\0") if name}
        for path in tree.rglob("*"):
            if path.is_file() and path.name.endswith(".ignored"):
                require((path in ignored) == (path != controls["track"][1]), f"wrong classification: {path}")
    require(run(b, "git", "ls-files", "--", "target/track-dst.ignored") == "target/track-dst.ignored", "not staged")
    require(proc("git", b, "check-ignore", "-q", "--", "target/visible.bin").returncode == 1, "ignored")
    for index in (0, 2):
        distinct_units(main_src, main_dst, index)
    for one, other in controls.values():
        distinct_units(one, other, 0)

    def segments(apply, pairs_flag=False):
        args = [str(binary), "compact", "--segments", str(a), str(b)]
        if pairs_flag:
            args.append("--link-pairs")
        args.append("--json")
        if apply:
            args.append("--apply")
        doc = json.loads(run(primary, *args))
        require(isinstance(doc, dict) and {"version", "complete", "apply", "worktrees", *FIELDS} <= doc.keys(), doc)
        require(
            type(doc["version"]) is int and doc["version"] == 1
            and doc["complete"] is True and doc["apply"] is apply,
            doc,
        )
        for field in FIELDS:
            require(type(doc[field]) is int and doc[field] >= 0, doc)
        require(doc["matched_bytes"] == doc["segments"] * MIN, f"matched bytes are not logical units: {doc}")
        require(doc["unavailable"] == 0, doc)
        rows = doc["worktrees"]
        require([row["path"] for row in rows] == [str(a), str(b)], doc)
        for row in rows:
            require({"path", *FIELDS} <= row.keys(), row)
            for field in FIELDS:
                require(type(row[field]) is int and row[field] >= 0, row)
            require(row["matched_bytes"] == row["segments"] * MIN, row)
        for field in FIELDS:
            require(doc[field] == sum(row[field] for row in rows), f"wrong {field} sum: {doc}")
        return doc

    def totals(doc):
        return (doc["files"], doc["segments"], doc["matched_bytes"],
                [(row["files"], row["segments"], row["matched_bytes"]) for row in doc["worktrees"]])

    empty = (0, 0, 0, [(0, 0, 0), (0, 0, 0)])
    before = snapshot(root, trees, registries)
    preview = segments(False)
    require(totals(preview) == (1, 2, 2 * MIN, [(0, 0, 0), (1, 2, 2 * MIN)]), preview)
    require(snapshot(root, trees, registries) == before, "preview mutated the fixture")

    bad = [
        ["compact", "--segments"],
        ["compact", "--segments", "--json", "--apply"],
        ["compact", "--segments", a, "--unknown", "--apply"],
        ["compact", "--segments", a, "--json=yes", "--apply"],
        ["compact", "--segments", a, b, "--json", "--json", "--apply"],
        ["compact", "--segments", a, b, "--apply", "--apply", "--json"],
        ["compact", "--segments", a, b, "--link-pairs", "--link-pairs", "--json", "--apply"],
        ["compact", "--segments", "--segments", a, b, "--json", "--apply"],
        ["compact", "--segments", "--zstd", a, b, "--json", "--apply"],
        ["compact", "--zstd", "--segments", a, b, "--json", "--apply"],
        ["compact", "--segments", a, primary, "--json", "--apply"],
        ["compact", "--segments", a, a, "--json", "--apply"],
        ["compact", "--segments", a, str(a) + "/.", "--json", "--apply"],
        ["compact", "--segments", a, root / "missing", "--json", "--apply"],
        ["compact", "--segments", a, foreign, "--json", "--apply"],
        ["compact", "--segments", a, main_src, "--json", "--apply"],
        ["compact", "--segments", a, "", b, "--json", "--apply"],
        ["compact", "--segments", a, "--", "--json", "--apply"],
    ]
    for args in bad:
        result = proc(binary, primary, *args)
        require(result.returncode != 0, f"accepted {args}: {result.stdout!r} {result.stderr!r}")
        require(snapshot(root, trees, registries) == before, f"invalid apply mutated: {args}")
    result = proc(binary, a, "compact", "--segments", b, "--json", "--apply")
    require(result.returncode != 0 and snapshot(root, trees, registries) == before, "linked caller accepted")

    applied = segments(True)
    require(totals(applied) == totals(preview), applied)
    after = snapshot(root, trees, registries)
    require_changed(before, after, {str(main_src.relative_to(root)), str(main_dst.relative_to(root))})
    for index in (0, 2):
        shared_unit(main_src, main_dst, index)
    require(shared_bytes(main_src, main_dst) == shared_bytes(main_dst, main_src) == 2 * MIN, "shared main units")
    for index in (1, 3):
        distinct_units(main_src, main_dst, index)
    tail_src, tail_dst = row_at(main_src, 4 * MIN), row_at(main_dst, 4 * MIN)
    require(
        tail_src[2] == tail_dst[2] == TAIL and tail_src[1] != tail_dst[1]
        and all(row[3] & ENCODED and not row[3] & SHARED for row in (tail_src, tail_dst)),
        f"partial tail was shared: {tail_src} {tail_dst}",
    )
    for one, other in controls.values():
        distinct_units(one, other, 0)
        require(shared_bytes(one, other) == 0, f"control pair shares: {one} {other}")

    for should_apply in (False, True):
        repeated = segments(should_apply)
        require(totals(repeated) == empty, repeated)
        require(snapshot(root, trees, registries) == after, "repeat pass mutated the fixture")

    pair_preview = segments(False, pairs_flag=True)
    require(totals(pair_preview) == (1, 1, MIN, [(0, 0, 0), (1, 1, MIN)]), pair_preview)
    require(snapshot(root, trees, registries) == after, "pair preview mutated the fixture")
    pair_applied = segments(True, pairs_flag=True)
    require(pair_applied["apply"] is True
            and (pair_applied["files"], pair_applied["segments"], pair_applied["matched_bytes"]) == (1, 1, MIN),
            pair_applied)
    after_pair = snapshot(root, trees, registries)
    require_changed(after, after_pair, {
        str(pair_src.relative_to(root)), str(pair_dst.relative_to(root)), str(pair_twin.relative_to(root)),
    })
    shared_unit(pair_src, pair_dst, 0)
    require(pair_twin.stat().st_ino == pair_dst.stat().st_ino, "pair names diverged")
    require(shared_bytes(pair_src, pair_dst) == MIN, "pair segment not shared")
    distinct_units(pair_src, pair_dst, 1)
    repeated_pair = segments(True, pairs_flag=True)
    require(totals(repeated_pair) == empty, repeated_pair)
    require(snapshot(root, trees, registries) == after_pair, "pair repeat mutated the fixture")
    print("ok: compact --segments sharing, exclusions, counts, metadata, Git state and idempotence")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
