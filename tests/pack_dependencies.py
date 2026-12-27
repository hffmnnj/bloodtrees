#!/usr/bin/env python3
"""Check opt-in compact --zstd --dependencies (ignored node_modules only) on Btrfs."""

import json
import os
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pack import ENV, MIN, digest, extent_check, fiemap, packed, proc, put, repo, require, run, snapshot, whole  # noqa: E402
from pack_peers import require_shared, shared_bytes  # noqa: E402
from pack_rebuild import counts, late_add  # noqa: E402

FIELDS = (
    "candidates",
    "files",
    "input_bytes",
    "reused_files",
    "reused_bytes",
    "estimated_savings_bytes",
    "unavailable",
)


def seq(tag, size):
    unit = tag.encode()
    return (unit * (size // len(unit) + 1))[:size]


def main(argv):
    if len(argv) != 2 or not sys.platform.startswith("linux"):
        print("usage: python3 -B tests/pack_dependencies.py ./bloodtrees (Linux Btrfs)", file=sys.stderr)
        return 2
    binary = Path(argv[1]).resolve(strict=True)
    require(binary.is_file() and os.access(binary, os.X_OK), "not executable")
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-pack-deps-")).resolve()
    print("Retained fixture:", scratch)
    require(run(scratch, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to Btrfs")
    ENV.update(
        XDG_CONFIG_HOME=str(scratch / "xdg"), GIT_OPTIONAL_LOCKS="0", GIT_CEILING_DIRECTORIES=str(scratch.parent)
    )
    root = scratch / "fixture"
    root.mkdir()
    primary, a, b, c = root / "primary", root / "a", root / "b", root / "c-omitted"
    repo(primary)
    for tree in (a, b, c):
        run(primary, "git", "worktree", "add", "-q", "--detach", tree)
    dup, blob = seq("dup-dep-", 8192), seq("dep-blob-", 8192)
    dep_spec = [
        (a, "node_modules/dup.bin", dup),
        (a, "node_modules/pkg/uniq.bin", seq("uniq-a-", 8192)),
        (a, "node_modules/big.bin", packed("dep-big", MIN)),
        (b, "node_modules/dup.bin", dup),
        (b, "node_modules/dup-copy.bin", dup),
        (b, "app/node_modules/deep/nested.bin", seq("nested-b-", 8192)),
    ]
    deps = [(t, n, put(t, n, d), len(d)) for t, n, d in dep_spec]
    a_dup, b_dup = a / "node_modules/dup.bin", b / "node_modules/dup.bin"
    dup_paths = {a_dup, b_dup, b / "node_modules/dup-copy.bin"}
    ordinary = [put(a, "target/ord.ignored", seq("ord-a-", 8192)), put(b, "build/ord.ignored", seq("ord-b-", 8192))]
    ctl_spec = [
        (a, "node_modules/cache.lock", blob),
        (a, "node_modules/cache.part.bin", blob),
        (a, "node_modules/tiny.ignored", seq("tiny-", 4096)),
        (a, "node_modules/hard.bin", seq("hard-dep-", 8192)),
        (a, "node_modules/tracked.bin", seq("tracked-", 8192)),
        (a, "node_modules/visible.bin", seq("visible-", 8192)),
        (c, "node_modules/dup.bin", dup),
        (c, "node_modules/c-only.bin", seq("c-only-", 8192)),
        (primary, "node_modules/dup.bin", dup),
        (primary, "node_modules/primary.bin", seq("primary-", 8192)),
    ]
    controls = [put(t, n, d) for t, n, d in ctl_spec]
    hard, c_dup = a / "node_modules/hard.bin", c / "node_modules/dup.bin"
    os.link(hard, root / "hard-external.bin")
    run(a, "git", "add", "-f", "--", "node_modules/tracked.bin")
    put(a, ".gitignore", b"*.ignored\n*.lock\n*.part.bin\nnode_modules/*\n!node_modules/visible.bin\n")
    link = a / "node_modules/link.bin"
    link.symlink_to(put(root, "outside.bin", seq("outside-", 8192)))
    controls.append(link)
    listings = {
        t: set(run(t, "git", "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--").split("\0"))
        for t in (a, b, c)
    }
    for tree, name, path, size in deps:
        ok = (
            path.stat().st_size == size
            and path.stat().st_nlink == 1
            and name in listings[tree]
            and proc("git", tree, "check-ignore", "-q", "--", name).returncode == 0
        )
        require(ok, f"bad dep fixture: {path}")
        extent_check(path, size)
    require("target/ord.ignored" in listings[a] and "build/ord.ignored" in listings[b], "ordinary fixture")
    require(
        all(
            n in listings[a]
            for n in (
                "node_modules/cache.lock",
                "node_modules/cache.part.bin",
                "node_modules/tiny.ignored",
                "node_modules/hard.bin",
                "node_modules/link.bin",
            )
        ),
        "control not listed",
    )
    require(
        "node_modules/tracked.bin" not in listings[a]
        and run(a, "git", "ls-files", "--", "node_modules/tracked.bin") == "node_modules/tracked.bin"
        and proc("git", a, "check-ignore", "-q", "--", "node_modules/visible.bin").returncode != 0
        and "node_modules/visible.bin" not in listings[a],
        "tracked/visible fixture",
    )
    require(hard.stat().st_nlink == 2 and link.is_symlink(), "hard/symlink fixture")
    trees = (primary, a, b, c)

    def snap():
        return snapshot(root, trees, (primary,))

    def doc_of(args, apply_flag, want=None):
        result = proc(binary, primary, *args)
        require(
            result.returncode == 0, f"compact refused {args}: {result.returncode} {result.stdout!r} {result.stderr!r}"
        )
        doc = json.loads(result.stdout)
        require(
            {"version", "complete", "apply", "worktrees", *FIELDS} <= doc.keys()
            and doc["version"] == 1
            and doc["complete"] is True
            and doc["apply"] is apply_flag
            and doc["unavailable"] == 0,
            f"bad doc: {doc!r}",
        )
        rows = doc["worktrees"]
        require(
            [r["path"] for r in rows] == [str(a), str(b)] and all(not r["error"] for r in rows), f"bad rows: {doc!r}"
        )
        for field in FIELDS:
            require(
                type(doc[field]) is int and doc[field] >= 0 and doc[field] == sum(r[field] for r in rows),
                f"bad {field}: {doc!r}",
            )
        if want is not None:
            for row in rows:
                got = counts(row)
                require(got == want[row["path"]], f"{args} {row['path']}: {got} != {want[row['path']]}")
            require(0 < doc["estimated_savings_bytes"] <= doc["input_bytes"], f"bad estimate: {doc!r}")
        return doc

    dep_small = {str(a): (3, 3, 8192 * 2 + MIN, 0, 0), str(b): (3, 3, 8192 * 3, 2, 16384)}
    dep_big = {str(a): (1, 1, MIN, 0, 0), str(b): (0, 0, 0, 0, 0)}
    default = {str(a): (1, 1, 8192, 0, 0), str(b): (1, 1, 8192, 0, 0)}
    dep_args = ["compact", "--zstd", "--small-files", "--dependencies", a, b]
    before = snap()
    doc_of(["compact", "--zstd", "--small-files", a, b, "--json"], False, default)
    doc_of(["compact", "--zstd", "--dependencies", a, b, "--json"], False, dep_big)
    preview = doc_of([*dep_args, "--json"], False, dep_small)
    text = proc(binary, primary, *dep_args)
    require(
        text.returncode == 0 and "Preview only: 6 files" in text.stdout,
        f"text preview: {text.stdout!r} {text.stderr!r}",
    )
    require(snap() == before, "previews mutated the fixture")
    refused = [
        ["compact", "--zstd", "--link-pairs", "--dependencies", a, b, "--json", "--apply"],
        ["compact", "--segments", "--dependencies", a, b, "--json", "--apply"],
        ["compact", "--zstd", "--dependencies", "--dependencies", a, "--json", "--apply"],
        ["compact", "--zstd", "--small-files", "--small-files", "--dependencies", a, "--json", "--apply"],
        ["compact", "--zstd", "--link-pairs", "--link-pairs", "--dependencies", a, "--json"],
        ["compact", "--dependencies", a, b, "--json", "--apply"],
        ["compact", "--zstd", "--dependencies", primary, a, "--json", "--apply"],
        ["compact", "--zstd", "--dependencies", a, a, "--json", "--apply"],
    ]
    for args in refused:
        result = proc(binary, primary, *args)
        require(
            result.returncode != 0 and snap() == before,
            f"accepted/mutated {args}: {result.stdout!r} {result.stderr!r}",
        )
    linked = proc(binary, a, "compact", "--zstd", "--dependencies", b, "--json", "--apply")
    require(linked.returncode != 0 and snap() == before, "linked caller accepted")
    applied = doc_of([*dep_args, "--apply", "--json"], True, dep_small)
    require(applied == dict(preview, apply=True), "apply disagrees with preview")
    after = snap()
    require(before[1:] == after[1:] and before[0].keys() == after[0].keys(), "Git state or paths changed")
    applied_keys = {str(p.relative_to(root)) for _t, _n, p, _s in deps}
    for name, old in before[0].items():
        require(
            old[:3] == after[0][name][:3] if name in applied_keys else old == after[0][name],
            f"metadata/content changed: {name}",
        )
    for _t, _n, path, size in deps:  # Duplicate donors/copies are verified via require_shared below (shared extents).
        if path not in dup_paths:
            extent_check(path, size, True)
    for path in ordinary + controls:
        if not path.is_symlink():
            extent_check(path, path.stat().st_size)
    require_shared(a_dup, b_dup, 8192)
    require_shared(a_dup, b / "node_modules/dup-copy.bin", 8192)
    require(shared_bytes(a_dup, c_dup) == 0, "omitted tree copy shared compressed data")
    for args, flag in (
        ([*dep_args, "--json"], False),
        ([*dep_args, "--apply", "--json"], True),
        (["compact", "--zstd", "--dependencies", a, b, "--apply", "--json"], True),
    ):
        repeat = doc_of(args, flag)
        zeros = tuple(
            repeat[f] for f in ("files", "input_bytes", "reused_files", "reused_bytes", "estimated_savings_bytes")
        )
        require(zeros == (0, 0, 0, 0, 0) and snap() == after, f"repeat not no-op: {repeat!r}")
    partner_rows = [(x, y, z) for x, y, z, _f in fiemap(a_dup)]
    partner_digest = digest(a_dup.read_bytes())
    original, replacement = b_dup.read_bytes(), seq("edited-dep-", 4096)
    require(replacement != original[:4096], "edit fixture matches original prefix")
    with b_dup.open("r+b") as stream:
        require(stream.write(replacement) == 4096, "short edit")
    require(
        b_dup.read_bytes() == replacement + original[4096:]
        and digest(a_dup.read_bytes()) == partner_digest
        and [(x, y, z) for x, y, z, _f in fiemap(a_dup)] == partner_rows
        and whole(fiemap(b_dup), 8192),
        "sibling dependency changed when one copy was edited",
    )
    guarded = scratch / "registration"
    guarded.mkdir()
    src = guarded / "primary"
    repo(src)
    fresh = [guarded / name for name in ("recipient", "donor", "last")]
    for path in fresh:
        run(src, "git", "worktree", "add", "-q", "--detach", path)
    late_add(binary, guarded, src, *fresh, dependencies=True)
    print("ok: --dependencies scope, exclusions, duplicate reuse, idempotence, late staging and sibling isolation")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
