#!/usr/bin/env python3
"""Black-box checks for exact duplicate sharing in compact --zstd."""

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
    K,
    M,
    MIN,
    digest,
    extent_check,
    fiemap,
    packed,
    put,
    repo,
    require,
    run,
    snapshot,
    whole,
)

FIELDS = (
    "candidates",
    "files",
    "input_bytes",
    "estimated_savings_bytes",
    "reused_files",
    "reused_bytes",
    "unavailable",
)
CROSS = 2 * MIN
BIG = 16 * M + 4 * K


def shared_bytes(one, other):
    rows = fiemap(other)
    total = 0
    for logical, physical, length, flags in fiemap(one):
        if not flags & ENCODED:
            continue
        for other_logical, other_physical, other_length, _flags in rows:
            overlap = min(logical + length, other_logical + other_length) - max(logical, other_logical)
            if physical == other_physical and overlap > 0:
                total += overlap
    return total


def require_shared(one, other, size):
    require(one.stat().st_ino != other.stat().st_ino, f"duplicate copies share an inode: {one}")
    require(whole(fiemap(one), size) and whole(fiemap(other), size), f"shared copy has holes: {one} {other}")
    hits = (shared_bytes(one, other), shared_bytes(other, one))
    require(
        min(hits) >= max(size // 2, size - MIN - 4 * K),
        f"copies do not share compressed extents: {one} {other}: {hits}",
    )


def main(argv):
    if len(argv) != 2 or not sys.platform.startswith("linux"):
        print("usage: python3 -B tests/pack_peers.py ./bloodtrees (Linux Btrfs)", file=sys.stderr)
        return 2
    binary = Path(argv[1]).resolve(strict=True)
    require(binary.is_file() and os.access(binary, os.X_OK), "not executable")
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-pack-peers-")).resolve()
    print("Retained fixture:", scratch)
    require(run(scratch, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to a Btrfs directory")
    ENV.update(XDG_CONFIG_HOME=str(scratch / "xdg"), GIT_OPTIONAL_LOCKS="0")
    root = scratch / "fixture"
    root.mkdir()
    primary, a, b, c = root / "primary", root / "linked-a", root / "linked-b", root / "linked-unmentioned"
    repo(primary)
    for tree in (a, b, c):
        run(primary, "git", "worktree", "add", "-q", "--detach", tree)
    cross_data, within_data, scope_data = (
        packed("duplicate-cross", CROSS),
        packed("duplicate-within", MIN),
        packed("duplicate-scope", MIN),
    )
    big_data, decoy_data, hard_data = (
        packed("duplicate-big", BIG),
        packed("same-size-decoy", CROSS),
        packed("hardlink-control", MIN),
    )
    file = {}
    first = [
        ("cross_one", a, "target/cross-one.ignored", cross_data),
        ("within_one", a, "target/within-one.ignored", within_data),
        ("scope_target", a, "target/scope-target.ignored", scope_data),
        ("scope_build", a, "build/scope-build.ignored", scope_data),
        ("big_one", a, "target/big-one.ignored", big_data),
        ("decoy", b, "target/decoy.ignored", decoy_data),
        ("hard_twin", b, "target/hard-twin.ignored", hard_data),
    ]
    for label, tree, name, blob in first:
        file[label] = put(tree, name, blob)
        extent_check(file[label], len(blob))
    hard = put(a, "target/hard.ignored", hard_data)
    os.link(hard, root / "hard-external.ignored")
    put(primary, "target/primary-copy.ignored", cross_data)
    put(primary, "target/primary-only.ignored", packed("primary-only", MIN))
    put(c, "target/cross-copy.ignored", cross_data)
    put(c, "target/unmentioned-only.ignored", packed("unmentioned-only", MIN))

    def report(should_apply):
        args = [binary, "compact", "--zstd", a, b, "--json"] + (["--apply"] if should_apply else [])
        doc = json.loads(run(primary, *args))
        require(
            isinstance(doc, dict) and {"version", "complete", "apply", "worktrees", *FIELDS} <= doc.keys(),
            f"report missing fields: {doc!r}",
        )
        require(
            doc["version"] == 1 and doc["complete"] is True and doc["apply"] is should_apply,
            f"bad header: {doc!r}",
        )
        rows = doc["worktrees"]
        require(
            [row["path"] for row in rows] == [str(a), str(b)]
            and all({"error", *FIELDS} <= row.keys() and not row["error"] for row in rows),
            f"bad worktree rows: {doc!r}",
        )
        for field in FIELDS:
            require(
                type(doc[field]) is int and doc[field] >= 0 and doc[field] == sum(row[field] for row in rows),
                f"bad or unsummed {field}: {doc!r}",
            )
        return doc

    require(
        file["decoy"].stat().st_size == CROSS and digest(file["decoy"].read_bytes()) != digest(cross_data),
        "decoy fixture",
    )
    trees = (primary, a, b, c)
    before_first = snapshot(root, trees, (primary,))
    first_doc = report(False)
    require(snapshot(root, trees, (primary,)) == before_first, "first preview mutated the fixture")
    require(
        (first_doc["candidates"], first_doc["files"], first_doc["input_bytes"]) == (7, 7, BIG + 8 * MIN), first_doc
    )
    require(
        (first_doc["reused_files"], first_doc["reused_bytes"], first_doc["unavailable"]) == (0, 0, 0)
        and first_doc["estimated_savings_bytes"] > 0,
        first_doc,
    )
    unique_estimate = first_doc["estimated_savings_bytes"]
    second = [
        ("within_two", a, "target/within-two-renamed.ignored", within_data),
        ("cross_two", b, "target/cross-two-renamed.ignored", cross_data),
        ("big_two", b, "target/big-two-renamed.ignored", big_data),
    ]
    for label, tree, name, blob in second:
        file[label] = put(tree, name, blob)
        extent_check(file[label], len(blob))
    candidates = [file[label] for label, _tree, _name, _blob in first + second]
    before = snapshot(root, trees, (primary,))
    preview = report(False)
    require(snapshot(root, trees, (primary,)) == before, "preview mutated the fixture")
    reused_total = BIG + 3 * MIN
    require(
        (preview["candidates"], preview["files"], preview["input_bytes"]) == (10, 10, 2 * BIG + 11 * MIN), preview
    )
    require(
        (preview["reused_files"], preview["reused_bytes"], preview["unavailable"]) == (3, reused_total, 0)
        and preview["estimated_savings_bytes"] == unique_estimate + reused_total,
        preview,
    )
    row_a, row_b = preview["worktrees"]
    require(
        (row_a["candidates"], row_a["files"], row_a["input_bytes"], row_a["reused_files"], row_a["reused_bytes"])
        == (6, 6, BIG + 6 * MIN, 1, MIN),
        row_a,
    )
    require(
        (row_b["candidates"], row_b["files"], row_b["input_bytes"], row_b["reused_files"], row_b["reused_bytes"])
        == (4, 4, BIG + 5 * MIN, 2, BIG + CROSS),
        row_b,
    )
    applied = report(True)
    require(all(applied[field] == preview[field] for field in FIELDS), "preview and apply disagree")
    after = snapshot(root, trees, (primary,))
    require(before[1:] == after[1:] and before[0].keys() == after[0].keys(), "Git or paths changed")
    eligible = {str(path.relative_to(root)) for path in candidates}
    for name, old in before[0].items():
        require(
            old[:3] == after[0][name][:3] if name in eligible else old == after[0][name],
            f"metadata or bytes changed: {name}",
        )
    for one_label, other_label, size in (
        ("cross_one", "cross_two", CROSS),
        ("within_one", "within_two", MIN),
        ("big_one", "big_two", BIG),
    ):
        require_shared(file[one_label], file[other_label], size)
    for one, other in (
        (file["decoy"], file["cross_one"]),
        (file["scope_build"], file["scope_target"]),
        (file["hard_twin"], hard),
    ):
        require(shared_bytes(one, other) == 0, f"unexpected sharing: {one} {other}")
    for label in ("decoy", "scope_target", "scope_build", "hard_twin"):
        extent_check(file[label], file[label].stat().st_size, True)
    for should_apply in (False, True):
        repeated = report(should_apply)
        zeros = (
            repeated["files"],
            repeated["input_bytes"],
            repeated["estimated_savings_bytes"],
            repeated["reused_files"],
            repeated["reused_bytes"],
        )
        require(zeros == (0, 0, 0, 0, 0), f"repeat pass was not zero: {repeated!r}")
        require(snapshot(root, trees, (primary,)) == after, "repeat pass mutated the fixture")
    victim, partner = file["big_two"], file["big_one"]
    partner_rows, partner_digest = fiemap(partner), digest(partner.read_bytes())
    original, replacement = victim.read_bytes(), packed("edited-big-copy", 4 * K)
    require(replacement != original[: 4 * K], "edit fixture matches original prefix")
    with victim.open("r+b") as stream:
        require(stream.write(replacement) == 4 * K, "short edit")
    require(
        victim.read_bytes() == replacement + original[4 * K :] and digest(partner.read_bytes()) == partner_digest,
        "edit changed unexpected bytes",
    )
    require(
        [(x, y, z) for x, y, z, _flags in fiemap(partner)] == [(x, y, z) for x, y, z, _flags in partner_rows]
        and whole(fiemap(victim), BIG),
        "partner or edited extents changed unexpectedly",
    )
    require(shared_bytes(victim, partner) >= BIG - MIN - 4 * K, "remaining shared extents did not survive an edit")
    print("ok: exact duplicate sharing across and within linked worktrees, with scope and hardlink controls")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
