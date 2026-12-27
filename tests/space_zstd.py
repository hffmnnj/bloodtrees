#!/usr/bin/env python3
"""Black-box checks for read-only space --include-ignored --zstd; fixtures retained.

The pool half must equal a plain space --include-ignored --json report and
the compression half must equal compact --zstd --json previews assembled
per repository. A wrong implementation here would double-count target/build
pool bytes, share compressed peers across repositories, seed peers from a
primary, or mutate files while merely estimating.
"""

import json
import os
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pack import ENV, MIN, IGNORE, packed, proc, put, require, run, snapshot  # noqa: E402

TOTALS = ("candidates", "files", "input_bytes", "reused_files", "reused_bytes",
          "estimated_savings_bytes", "unavailable")
X = packed("dup-app", 2 * MIN)        # target/debug/app.ignored, duplicated everywhere
Y = packed("dup-build", MIN)          # build/generated/out.ignored, duplicated everywhere
NM = packed("node-modules", MIN)      # node_modules/pkg/data.bin
NM2 = packed("node-modules-nested", MIN)  # node_modules/nested/deep.bin


def build_repo(scratch, name, tag, mirror):
    primary = scratch / name
    primary.mkdir(parents=True)
    run(scratch, "git", "init", "-q", "-b", "main", str(primary))
    put(primary, ".gitignore", IGNORE)
    put(primary, "tracked.bin", packed(f"tracked:{tag}", 4 * MIN))
    run(primary, "git", "add", "--", ".gitignore", "tracked.bin")
    run(primary, "git", "-c", "user.name=SpaceZstd", "-c",
        "user.email=space-zstd@example.invalid", "commit", "-qm", tag)
    a, b = mirror
    for tree in (a, b):
        run(primary, "git", "worktree", "add", "-q", "--detach", str(tree))
    made = [primary / "tracked.bin"]

    def add(tree, rel, data):
        made.append(put(tree, rel, data))

    for tree in (primary, a, b):
        add(tree, "node_modules/pkg/data.bin", NM)
        add(tree, "node_modules/nested/deep.bin", NM2)
    add(primary, "target/primary-copy.ignored", X)
    add(primary, "target/primary-only.ignored", packed(f"primary:{tag}", MIN))
    for tree in (a, b):
        add(tree, "target/debug/app.ignored", X)
        add(tree, "build/generated/out.ignored", Y)
    add(a, "app/target/nested.ignored", packed(f"nested:{tag}", MIN))
    add(b, "target/decoy.ignored", packed(f"decoy:{tag}", 2 * MIN))
    add(a, "target/tiny.ignored", packed("tiny", MIN - 1))
    add(a, "other/outside.ignored", packed(f"outside:{tag}", MIN))
    return primary, made


def must_json(binary, cwd, *args):
    result = proc(binary, cwd, *args)
    require(result.returncode == 0, f"{args}: exit={result.returncode} {result.stdout!r} {result.stderr!r}")
    return json.loads(result.stdout)


def compact_preview(binary, primary, trees, *options):
    doc = json.loads(run(primary, binary, "compact", "--zstd", *map(str, trees), *options, "--json"))
    require(doc["apply"] is False and doc["complete"] is True and doc["unavailable"] == 0, f"preview: {doc!r}")
    require([r["path"] for r in doc["worktrees"]] == [str(t) for t in trees], "preview rows")
    return doc


def assembled(previews):
    want = dict(previews[0])
    for field in TOTALS:
        want[field] = sum(p[field] for p in previews)
    want["worktrees"] = [row for p in previews for row in p["worktrees"]]
    return want


def verify_outer(doc, pool, compression):
    require(set(doc) == {"version", "complete", "estimated_savings_bytes", "pool", "compression"}, f"keys: {sorted(doc)}")
    require(doc["version"] == 1 and doc["complete"] is True, f"header: {doc!r}")
    require(doc["pool"] == pool, "pool differs from space --include-ignored preview")
    require(doc["compression"] == compression, "compression differs from compact --zstd previews")
    scopes = {s["name"]: s["matched_bytes"] for s in pool["scopes"]}
    want = scopes["tracked"] + scopes["node_modules"] + compression["estimated_savings_bytes"]
    require(doc["estimated_savings_bytes"] == want, f"estimate: {doc['estimated_savings_bytes']} != {want}")
    return scopes


def checks(binary, scratch):
    p1, a1, b1 = scratch / "repo-one", scratch / "r1-a", scratch / "r1-b"
    p2, a2, b2 = scratch / "repo-two", scratch / "r2-a", scratch / "r2-b"
    _, made1 = build_repo(scratch, "repo-one", "one", (a1, b1))
    _, made2 = build_repo(scratch, "repo-two", "two", (a2, b2))
    made = made1 + made2
    for path in made:  # fsync first so every duplicate is a materialised private extent
        with path.open("rb") as stream:
            os.fsync(stream.fileno())
    linked = (a1, b1, a2, b2)
    for rel in ("target/debug/app.ignored", "build/generated/out.ignored"):
        copies = [t / rel for t in linked]
        require(len({p.stat().st_ino for p in copies}) == 4, f"duplicate inodes for {rel}")
    primaries = [p1 / "target/primary-copy.ignored", p2 / "target/primary-copy.ignored"]
    require(len({p.stat().st_ino for p in primaries + [t / "target/debug/app.ignored" for t in linked]}) == 6,
            "primary X copies share an inode")
    trees = (p1, a1, b1, p2, a2, b2)
    before = snapshot(scratch, trees, (p1, p2))
    repos = [(p2, (a2, b2)), (p1, (a1, b1))]  # repo order is the reverse of path order
    previews = [compact_preview(binary, primary, wts) for primary, wts in repos]
    for preview in previews:  # oracle: B reuses A app+build within its repo; decoy is fresh
        require((preview["files"], preview["input_bytes"]) == (6, 9 * MIN), preview)
        require((preview["reused_files"], preview["reused_bytes"]) == (2, 3 * MIN), preview)
        require([(r["reused_files"], r["reused_bytes"]) for r in preview["worktrees"]] == [(0, 0), (2, 3 * MIN)], preview)
    repo_args = [arg for primary, _ in repos for arg in ("--repo", str(primary))]
    pool = must_json(binary, scratch, "space", "--include-ignored", *repo_args, "--json")
    scopes = verify_outer(
        must_json(binary, scratch, "space", "--zstd", *repo_args, "--json", "--include-ignored"),
        pool, assembled(previews))
    require(scopes["tracked"] > 0 and scopes["node_modules"] > 0
            and scopes["target"] + scopes["build"] > 0, f"fixture pool scopes too weak: {scopes}")
    doc = must_json(binary, p1, "space", "--include-ignored", "--zstd", *repo_args, "--json")
    verify_outer(doc, pool, assembled(previews))
    rows = doc["compression"]["worktrees"]
    require([r["path"] for r in rows] == [str(t) for t in (a2, b2, a1, b1)], "flat repo-order rows")
    require((doc["compression"]["files"], doc["compression"]["input_bytes"]) == (12, 18 * MIN), doc["compression"])
    require((doc["compression"]["reused_files"], doc["compression"]["reused_bytes"]) == (4, 6 * MIN),
            "peers leaked across repositories or came from a primary")
    require([(r["reused_files"], r["reused_bytes"]) for r in rows] == [(0, 0), (2, 3 * MIN)] * 2, rows)
    # --from-primary may feed the pool only; compression must not use the primary.
    pool_fp = must_json(binary, scratch, "space", "--from-primary", "--include-ignored", *repo_args, "--json")
    fp_scopes = verify_outer(
        must_json(binary, scratch, "space", "--from-primary", "--zstd", *repo_args, "--include-ignored", "--json"),
        pool_fp, assembled(previews))
    require(fp_scopes["node_modules"] > scopes["node_modules"], "primary donor did not feed the pool")
    deps = assembled([compact_preview(binary, p, ts, "--dependencies") for p, ts in repos])
    require(deps["files"] == 8 and deps["reused_files"] == 4, deps)
    for flags, expected_pool in (([], pool), (["--from-primary"], pool_fp)):
        full = must_json(binary, scratch, "space", "--dependencies", "--include-ignored", "--zstd",
                         *repo_args, *flags, "--json")
        require(full["version"] == 2 and full["complete"] and full["pool"] == expected_pool, full)
        require(full["compression"] == assembled(previews) and full["dependency_compression"] == deps, full)
        expected = scopes["tracked"] + deps["estimated_savings_bytes"] + doc["compression"]["estimated_savings_bytes"]
        require(full["estimated_savings_bytes"] == expected, "counted pooled dependencies twice")
    # --under selects one tree: its unselected duplicate cannot be reused.
    under_pool = must_json(binary, scratch, "space", "--include-ignored", *repo_args, "--under", str(a2), "--json")
    verify_outer(
        must_json(binary, scratch, "space", "--include-ignored", "--under", str(a2), "--zstd", *repo_args, "--json"),
        under_pool, assembled([compact_preview(binary, p2, (a2,))]))
    refused = [
        ("space", "--include-ignored", "--dependencies", "--json"),
        ("space", "--include-ignored", "--zstd", "--dependencies", "--dependencies"),
        ("space", "--zstd", "--json"),
        ("space", "--zstd"),
        ("space", "--include-ignored", "--zstd", "--apply", "--json"),
        ("space", "--include-ignored", "--zstd", "--apply"),
        ("space", "--include-ignored", "--zstd", "--zstd", "--json"),
        ("space", "--zstd", "--include-ignored", "--zstd", "--json"),
    ]
    for args in refused:
        require(proc(binary, p1, *args).returncode != 0, f"space {args} accepted")
    require(snapshot(scratch, trees, (p1, p2)) == before, "read-only probes mutated the fixture")

    args = ("space", "--include-ignored", "--zstd")
    text = run(p1, binary, *args)
    pool_bytes = sum(s["matched_bytes"] for tree in pool["repositories"][1]["worktrees"]
                     for s in tree["scopes"] if s["name"] in ("tracked", "node_modules"))
    amount = previews[1]["estimated_savings_bytes"] + pool_bytes
    require("Sharing only" in text and "Combined estimate:" in text and f"({amount} bytes)" in text, text)
    require(all(f"from 3 build files  {tree}" in text for tree in (a1, b1)), text)
    expanded = run(p1, binary, *args, "--dependencies")
    require("Dependencies:" in expanded and "Build outputs:" in expanded, expanded)
    # Keep a stale registration alongside a readable tree. A missing directory
    # must not look like a successful zero or hide the other tree's result.
    parked = scratch / "parked"
    b1.rename(parked)
    try:
        result = proc(binary, p1, *args, "--json")
        require(result.returncode == 1, result)
        partial = json.loads(result.stdout)
        require(not any(x["complete"] for x in (partial, partial["pool"], partial["compression"])), partial)
        good, missing = partial["compression"]["worktrees"]
        require(good == previews[1]["worktrees"][0], good)
        require(missing["path"] == str(b1) and missing["unavailable"] == 1 and missing["error"], missing)
        require(partial["estimated_savings_bytes"] == good["estimated_savings_bytes"] + 4 * MIN, partial)
        result = proc(binary, p1, *args, "--json", "--dependencies")
        require(result.returncode == 1, result)
        partial = json.loads(result.stdout)
        require(not partial["complete"] and not partial["dependency_compression"]["complete"], partial)
        require(partial["dependency_compression"]["worktrees"][1] == missing, partial)
    finally:
        parked.rename(b1)
    require(snapshot(scratch, trees, (p1, p2)) == before, "partial report changed files")


def main(argv):
    if len(argv) != 2 or not sys.platform.startswith("linux"):
        print("usage: python3 -B tests/space_zstd.py ./bloodtrees (Linux Btrfs)", file=sys.stderr)
        return 2
    binary = Path(argv[1]).resolve(strict=True)
    require(binary.is_file() and os.access(binary, os.X_OK), "not executable")
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-space-zstd-")).resolve()
    print("Retained fixture:", scratch)
    require(run(scratch, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to Btrfs")
    ENV.update(XDG_CONFIG_HOME=str(scratch / "isolated"), GIT_OPTIONAL_LOCKS="0",
               GIT_CEILING_DIRECTORIES=str(scratch.parent))
    checks(binary, scratch)
    print("ok: space --zstd matches pool and per-repo compact previews without writing")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
