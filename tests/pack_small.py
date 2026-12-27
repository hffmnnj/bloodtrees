#!/usr/bin/env python3
"""Check the opt-in 4,097-byte floor against compact, space and physical extents."""

import json
import os
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pack import ENV, extent_check, payload, proc, put, repo, require, run, snapshot  # noqa: E402
from pack_peers import require_shared, shared_bytes  # noqa: E402

DEFAULT_MIN = 131072
SMALL_MIN = 4097
FIELDS = ("candidates", "files", "input_bytes", "reused_files", "reused_bytes",
          "estimated_savings_bytes", "unavailable")


def seq(tag, size):
    unit = tag.encode()
    return (unit * (size // len(unit) + 1))[:size]


def rnd(name, size):
    return payload("pack-small:" + name, size)


def main(argv):
    if len(argv) != 2 or not sys.platform.startswith("linux"):
        print("usage: python3 -B tests/pack_small.py ./bloodtrees (Linux Btrfs)", file=sys.stderr)
        return 2
    binary = Path(argv[1]).resolve(strict=True)
    require(binary.is_file() and os.access(binary, os.X_OK), "not executable")
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-pack-small-")).resolve()
    print("Retained fixture:", scratch)
    require(run(scratch, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to Btrfs")
    ENV.update(XDG_CONFIG_HOME=str(scratch / "xdg"), GIT_OPTIONAL_LOCKS="0",
               GIT_CEILING_DIRECTORIES=str(scratch.parent))
    root = scratch / "fixture"
    root.mkdir()
    primary, a, b, c = root / "primary", root / "a", root / "b", root / "c"
    repo(primary)
    for tree in (a, b, c):
        run(primary, "git", "worktree", "add", "-q", "--detach", tree)

    dup4097 = seq("dup4097-", 4097)
    dup8191 = seq("dup8191-", 8191)
    uniq8192 = seq("uniq8192-", 8192)
    scope12288 = seq("scope12288-", 12288)
    decoy_base = b"H" * 4096 + b"M" * 8192 + b"T" * 4096
    decoy_bytes = bytearray(decoy_base)
    decoy_bytes[8192] = ord("X")  # Middle differs; head and tail are identical.
    decoy_bytes = bytes(decoy_bytes)

    spec = []

    def add(tree, name, size, cls, content, mode=0o644):
        path = put(tree, name, content, mode)
        spec.append({"tree": tree, "name": name, "size": size, "cls": cls, "path": path})
        return path

    def skip(tree, name, size, content):
        return add(tree, name, size, "skip", content)

    # Equal prefixes and suffixes are not sufficient for reuse.
    add(a, "target/boundary131072.ignored", 131072, "file", seq("bound131072-", 131072), 0o755)
    add(a, "target/a-decoy-original.ignored", 16384, "orig", decoy_base)
    add(a, "target/m-decoy.ignored", 16384, "file", decoy_bytes)
    add(a, "target/min4097.ignored", 4097, "orig", dup4097, 0o640)
    add(a, "target/overlap8191.ignored", 8191, "orig", dup8191)
    add(a, "target/random131072.ignored", 131072, "random", rnd("a131072", 131072))
    add(a, "target/random8192.ignored", 8192, "random", rnd("a8192", 8192))
    add(a, "target/scope.ignored", 12288, "file", scope12288)
    add(a, "build/scope.ignored", 12288, "file", scope12288)
    add(a, "build/unique8192.ignored", 8192, "file", uniq8192)
    add(a, "target/exact4096.ignored", 4096, "file", seq("exact4096-", 4096))
    pair_main = add(a, "target/pair.ignored", 8192, "pair", seq("pair8192-", 8192))
    pair_alias = a / "target/deps/pair-alias.ignored"
    pair_alias.parent.mkdir(parents=True)
    os.link(pair_main, pair_alias)
    # Linked checkout b: exact duplicates, other boundary, nested scope.
    add(b, "target/dup4097.ignored", 4097, "dup", dup4097)
    add(b, "target/dup8191.ignored", 8191, "dup", dup8191)
    add(b, "target/decoy-exact.ignored", 16384, "dup", decoy_base)
    add(b, "target/boundary131071.ignored", 131071, "file", seq("bound131071-", 131071))
    add(b, "target/random4097.ignored", 4097, "random", rnd("b4097", 4097))
    add(b, "target/unique8192.ignored", 8192, "file", uniq8192)
    add(b, "app/target/nested.ignored", 16384, "file", seq("nested16384-", 16384), 0o600)
    # Never counted: primary and the unmentioned linked checkout must not
    # count or donate, even for exact copies of eligible small files.
    skip(primary, "target/dup4097-primary.ignored", 4097, dup4097)
    skip(primary, "target/primary8192.ignored", 8192, seq("primary8192-", 8192))
    skip(c, "target/dup4097-copy.ignored", 4097, dup4097)
    skip(c, "target/conly8192.ignored", 8192, seq("conly8192-", 8192))
    # Scope and Git-membership controls in a.
    skip(a, "other/outside.ignored", 8192, seq("outside-", 8192))
    skip(a, "target/node_modules/hidden.ignored", 8192, seq("nmhidden-", 8192))
    skip(a, "target/cache.lock", 8192, seq("lockfile-", 8192))
    skip(a, "target/cache.part.bin", 8192, seq("partfile-", 8192))
    skip(a, "target/visible.bin", 8192, seq("visible-", 8192))
    skip(a, "target/staged.ignored", 8192, seq("staged-", 8192))
    run(a, "git", "add", "-f", "--", "target/staged.ignored")
    put(root, "outside.bin", seq("outside-bin-", 8192))
    (a / "target/link.ignored").symlink_to(root / "outside.bin")
    # Alias rules: only a complete two-name pair in one checkout and scope
    # may count (once); every group below stays out in every mode.
    invalid_mains = []
    for name, aliases in (
        ("extlink", [root / "extlink-outside"]),
        ("xscope", [a / "build/xscope-alias.ignored"]),
        ("vistwin", [a / "target/vistwin.txt"]),
        ("triple", [a / "target/triple-b.ignored", a / "target/triple-c.ignored"]),
        ("xtree", [b / "target/xtree-alias.ignored"]),
    ):
        original = skip(a, f"target/{name}.ignored", 8192, seq(name + "-", 8192))
        for alias in aliases:
            os.link(original, alias)
        require(original.stat().st_nlink == len(aliases) + 1, f"bad alias fixture: {name}")
        invalid_mains.append(original)
    for tree in (primary, a, b, c):
        run(tree, "git", "status", "--porcelain")

    require(decoy_bytes[:4096] == decoy_base[:4096] and decoy_bytes[-4096:] == decoy_base[-4096:]
            and decoy_bytes[8192] != decoy_base[8192] and decoy_bytes != decoy_base, "decoy fixture")
    listings = {}
    for tree in (a, b):
        listings[tree] = set(run(tree, "git", "ls-files", "-z", "--others", "--ignored",
                                 "--exclude-standard", "--").split("\0"))
    for row in spec:
        if row["tree"] not in (a, b) or row["cls"] == "skip":
            continue
        path = row["path"]
        require(path.stat().st_size == row["size"] and path.stat().st_nlink == (2 if row["cls"] == "pair" else 1),
                f"bad fixture {path}")
        require(row["name"] in listings[row["tree"]], f"not listed: {path}")
        extent_check(path, row["size"])
    require("target/staged.ignored" not in listings[a]
            and run(a, "git", "ls-files", "--", "target/staged.ignored") == "target/staged.ignored",
            "staged fixture")
    require(pair_main.stat().st_ino == pair_alias.stat().st_ino and pair_main.stat().st_nlink == 2, "pair fixture")

    trees_all = (primary, a, b, c)

    def snap():
        return snapshot(root, trees_all, (primary,))

    def expected(small, pairs):
        minimum = SMALL_MIN if small else DEFAULT_MIN
        rows = {str(t): {"candidates": 0, "files": 0, "input_bytes": 0,
                         "reused_files": 0, "reused_bytes": 0} for t in (a, b)}
        rounded = 0
        for row in spec:
            if row["cls"] == "skip" or str(row["tree"]) not in rows or row["size"] < minimum:
                continue
            if row["cls"] == "pair" and not pairs:
                continue
            got = rows[str(row["tree"])]
            got["candidates"] += 1
            if row["cls"] == "random":
                continue
            got["files"] += 1
            got["input_bytes"] += row["size"]
            rounded += (row["size"] + 4095) // 4096 * 4096
            if row["cls"] == "dup":
                got["reused_files"] += 1
                got["reused_bytes"] += row["size"]
        return rows, rounded

    def must_compact(args, apply_flag, mode=None):
        result = proc(binary, primary, *args)
        require(result.returncode == 0,
                f"compact refused {args}: exit={result.returncode} {result.stdout!r} {result.stderr!r}")
        doc = json.loads(result.stdout)
        require(isinstance(doc, dict) and {"version", "complete", "apply", "worktrees", *FIELDS} <= doc.keys(),
                f"bad fields: {doc!r}")
        require(doc["version"] == 1 and doc["complete"] is True and doc["apply"] is apply_flag
                and doc["unavailable"] == 0, f"bad header: {doc!r}")
        rows = doc["worktrees"]
        require([row["path"] for row in rows] == [str(a), str(b)], f"wrong worktrees: {doc!r}")
        for field in FIELDS:
            require(type(doc[field]) is int and doc[field] >= 0
                    and doc[field] == sum(row[field] for row in rows), f"bad {field}: {doc!r}")
        for row in rows:
            require(not row["error"], f"worktree error: {row!r}")
        if mode is not None:
            want, rounded = expected(*mode)
            for row in rows:
                for field in ("candidates", "files", "input_bytes", "reused_files", "reused_bytes"):
                    require(row[field] == want[row["path"]][field],
                            f"{args} {row['path']} {field}: {row[field]} != {want[row['path']][field]} ({row!r})")
            require(doc["files"] > 0 and 0 < doc["estimated_savings_bytes"] <= rounded,
                    f"bad estimate: {doc!r} rounded={rounded}")
        return doc

    def must_space(extra):
        args = ["space", "--include-ignored", *extra, "--under", a, "--under", b, "--json"]
        result = proc(binary, primary, *args)
        require(result.returncode == 0,
                f"space refused {args}: exit={result.returncode} {result.stdout!r} {result.stderr!r}")
        return json.loads(result.stdout)

    def check_space(extra, compact_doc):
        doc = must_space(extra)
        require(set(doc) == {"version", "complete", "estimated_savings_bytes", "pool", "compression"},
                f"space keys: {sorted(doc)}")
        require(doc["version"] == 1 and doc["complete"] is True, f"space header: {doc!r}")
        require(doc["pool"] == plain_scope, "space pool changed with --zstd options")
        require(doc["compression"] == compact_doc, "space compression differs from compact preview")
        scopes = {s["name"]: s["matched_bytes"] for s in doc["pool"]["scopes"]}
        want = scopes["tracked"] + scopes["node_modules"] + doc["compression"]["estimated_savings_bytes"]
        require(doc["estimated_savings_bytes"] == want, f"space estimate: {doc!r}")

    before = snap()
    plain_scope = must_space([])
    require(plain_scope["version"] == 1 and plain_scope["complete"] is True, plain_scope)
    # Baseline on the default minimum, before any --small-files use.
    base_doc = must_compact(["compact", "--zstd", a, b, "--json"], False, (False, False))
    pairs_doc = must_compact(["compact", "--zstd", "--link-pairs", a, b, "--json"], False, (False, True))
    check_space(["--zstd"], base_doc)
    check_space(["--zstd", "--link-pairs"], pairs_doc)
    require(snap() == before, "baseline previews mutated the fixture")
    refused = [
        ["compact", "--zstd", a, "--small-files", "--small-files", "--json"],
        ["compact", "--zstd", a, "--small-files=yes", "--json"],
        ["compact", a, "--small-files", "--json"],
        ["compact", "--segments", a, "--small-files", "--json"],
        ["compact", "--pool", a, "--small-files"],
        ["compact", "--zstd", "--small-files", primary, "--json"],
        ["space", "--include-ignored", "--small-files", "--json"],
        ["space", "--zstd", "--small-files", "--json"],
        ["space", "--include-ignored", "--zstd", "--small-files", "--small-files", "--json"],
        ["space", "--include-ignored", "--zstd", "--small-files=yes", "--json"],
        ["add", "--small-files", str(root / "newtree")],
        ["run", "--small-files", "--", "true"],
        ["clean", "--small-files"],
        ["status", "--small-files"],
    ]
    for args in refused:
        result = proc(binary, primary, *args)
        require(result.returncode != 0, f"accepted {args}: {result.stdout!r} {result.stderr!r}")
        require(snap() == before, f"refused invocation mutated the fixture: {args}")
    small_doc = must_compact(["compact", "--zstd", a, "--small-files", "--json", b], False, (True, False))
    small_pairs_doc = must_compact(
        ["compact", "--zstd", "--link-pairs", a, b, "--small-files", "--json"], False, (True, True))
    text = proc(binary, primary, "compact", "--zstd", "--small-files", "--link-pairs", a, b)
    require(text.returncode == 0, f"text preview refused: {text.stdout!r} {text.stderr!r}")
    require(f"Preview only: {small_pairs_doc['files']} files" in text.stdout, text.stdout)
    require(must_compact(["compact", "--zstd", a, b, "--json"], False, (False, False)) == base_doc,
            "default preview changed after --small-files existed")
    check_space(["--zstd", "--small-files"], small_doc)
    check_space(["--small-files", "--zstd", "--link-pairs"], small_pairs_doc)
    require(snap() == before, "--small-files previews mutated the fixture")

    applied_doc = must_compact(
        ["compact", "--zstd", a, "--link-pairs", b, "--small-files", "--apply", "--json"],
        True, (True, True))
    require(applied_doc == dict(small_pairs_doc, apply=True), "apply disagrees with preview")
    after = snap()
    require(before[1:] == after[1:] and before[0].keys() == after[0].keys(), "Git state or paths changed")
    applied_paths = set()
    for row in spec:
        if row["tree"] in (a, b) and row["cls"] in ("file", "orig", "dup", "pair") and row["size"] >= SMALL_MIN:
            applied_paths.add(str(row["path"].relative_to(root)))
    applied_paths.add(str(pair_alias.relative_to(root)))
    for name, old in before[0].items():
        new = after[0][name]
        if name in applied_paths:
            require(old[:3] == new[:3], f"metadata/content/policy changed: {name}")
        else:
            require(old == new, f"uncompressed fixture changed: {name}")
    for row in spec:
        if row["cls"] in ("file", "pair") and str(row["path"].relative_to(root)) in applied_paths:
            extent_check(row["path"], row["size"], True)
    extent_check(pair_alias, 8192, True)
    require(pair_main.stat().st_ino == pair_alias.stat().st_ino and pair_main.stat().st_nlink == 2, "pair receipt")
    for row in spec:
        if row["cls"] == "random" or (row["cls"] == "file" and row["size"] == 4096):
            extent_check(row["path"], row["size"])
    for path in invalid_mains:
        extent_check(path, 8192)
    require_shared(a / "target/min4097.ignored", b / "target/dup4097.ignored", 4097)
    require_shared(a / "target/overlap8191.ignored", b / "target/dup8191.ignored", 8191)
    require_shared(a / "target/a-decoy-original.ignored", b / "target/decoy-exact.ignored", 16384)
    for one, other in (
        (a / "target/a-decoy-original.ignored", a / "target/m-decoy.ignored"),
        (b / "target/decoy-exact.ignored", a / "target/m-decoy.ignored"),
        (a / "target/scope.ignored", a / "build/scope.ignored"),
        (a / "build/unique8192.ignored", b / "target/unique8192.ignored"),
    ):
        require(shared_bytes(one, other) == 0, f"unexpected sharing: {one} {other}")
    for args, apply_flag in (
        (["compact", "--zstd", "--link-pairs", a, b, "--small-files", "--json"], False),
        (["compact", "--zstd", a, b, "--small-files", "--apply", "--json"], True),
        (["compact", "--zstd", "--small-files", "--link-pairs", a, b, "--apply", "--json"], True),
    ):
        repeat = must_compact(args, apply_flag)
        zeros = (repeat["files"], repeat["input_bytes"], repeat["reused_files"],
                 repeat["reused_bytes"], repeat["estimated_savings_bytes"])
        require(zeros == (0, 0, 0, 0, 0), f"repeat was not zero: {repeat!r}")
        require(snap() == after, "repeat mutated the fixture")
    # A later build leaves a two-name output at the exact lower bound.
    # Only the already compressed files can supply its contents.
    fresh = put(b, "target/rebuilt.ignored", dup4097)
    alias = b / "target/alias.ignored"
    os.link(fresh, alias)
    extent_check(fresh, 4097)
    before = snap()
    flags = ["--zstd", "--small-files", "--link-pairs"]
    args = ["compact", *flags, a, b, "--json"]
    plan = must_compact(args, False)
    require((plan["files"], plan["reused_files"], plan["reused_bytes"]) == (1, 1, 4097), plan)
    require(must_space(["--from-primary", *flags])["compression"] == plan, "primary affected compression")
    require(snap() == before, "rolling preview changed the build")
    require(must_compact([*args, "--apply"], True) == dict(plan, apply=True), "rolling apply")
    require_shared(a / "target/min4097.ignored", fresh, 4097)
    require(fresh.samefile(alias) and alias.read_bytes() == dup4097 and snap()[1:] == before[1:], "rolling pair")
    print("ok: --small-files boundaries, decoy, aliases, space, apply, idempotence and rolling pairs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
