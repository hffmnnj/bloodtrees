#!/usr/bin/env python3
"""Reuse compressed donors from an earlier run, even when listed last. Retain the fixture."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pack import (  # noqa: E402
    ENCODED, ENV, MIN, MTIME, PROP, digest, extent_check, fiemap, packed,
    payload, proc, prop, put, repo, require, run, snapshot,
)
from pack_peers import require_shared, shared_bytes  # noqa: E402
from space_zstd import assembled, compact_preview, must_json  # noqa: E402


def apply(binary, cwd, trees, *options):
    doc = must_json(binary, cwd, "compact", "--zstd", *trees, *options, "--json", "--apply")
    require(doc["version"] == 1 and doc["complete"] and doc["apply"] and not doc["unavailable"], doc)
    return doc


def counts(row):
    return tuple(row[f] for f in ("candidates", "files", "input_bytes", "reused_files", "reused_bytes"))


def rolling_batch(binary, root, primary):
    """One exact match, a late match, a miss and multiple new outputs of the same size."""
    old, first, second = (root / name for name in ("older", "current", "next"))
    for path in (old, first, second):
        run(primary, "git", "worktree", "add", "-q", "--detach", path)
    originals = {}

    def output(tree, group, number, tail):
        # Decoys agree up to the last 128 KiB, including their headers.
        data = packed("common", (group - 1) * MIN) + packed(tail, MIN)
        path = put(tree, f"target/{group}-{number}.ignored", data)
        extent_check(path, group * MIN)
        originals[path] = (path.stat().st_ino, digest(data))
        return path

    hot, last, miss, mixed = (
        [output(old, group, i, tail) for i, tail in enumerate(tails)]
        for group, tails in enumerate((("A", "A", "A"), ("A", "B", "C"), ("A", "B"), ("A", "B")), 4)
    )
    setup = apply(binary, primary, [old])
    require((setup["files"], setup["reused_files"]) == (10, 2), setup)
    early = output(first, 4, 0, "A")
    late = output(first, 5, 0, "C")
    absent = output(first, 6, 0, "C")
    older = output(first, 7, 0, "B")
    fresh = output(first, 7, 1, "C")
    newer = output(second, 7, 0, "A")
    repeat = output(second, 7, 1, "C")
    trees = [first, second, old]
    before = snapshot(root, trees, [primary])
    plan = compact_preview(binary, primary, trees)
    require(counts(plan) == (17, 7, 43 * MIN, 5, 30 * MIN), plan)
    require(snapshot(root, trees, [primary]) == before, "mixed preview changed the fixture")
    require(apply(binary, primary, trees) == dict(plan, apply=True), "mixed preview/apply diverged")
    require(snapshot(root, trees, [primary])[1:] == before[1:], "mixed apply changed Git state")
    for path, info in originals.items():
        require((path.stat().st_ino, digest(path.read_bytes())) == info and path.stat().st_mtime_ns == MTIME, path)
    for new, source in ((early, hot[0]), (late, last[-1]), (older, mixed[1]), (newer, mixed[0]), (repeat, fresh)):
        require_shared(new, source, new.stat().st_size)
    extent_check(absent, 6 * MIN, True)
    require(not any(shared_bytes(absent, path) for path in miss), "shared a decoy")
    require(counts(apply(binary, primary, trees)) == (17, 0, 0, 0, 0), "second pass was not empty")


def batch_edges(binary, root, primary):
    """Across 128-name stat chunks, 256-result comparisons and multiple trees."""
    a, b, old = trees = [root / f"batch-{i}" for i in range(3)]
    for tree in trees:
        run(primary, "git", "worktree", "add", "-q", "--detach", tree)
    first = {}
    saved = {}

    def output(tree, i, key):
        data = payload(key, 1024) * 12
        path = put(tree, f"build/pkg-{i // 32:02}/{i:04}.ignored", data)
        extent_check(path, len(data))
        saved[path] = first.setdefault(key, path), path.stat().st_ino, digest(data)

    output(old, 0, "prior")
    require(apply(binary, primary, [old], "--small-files")["files"] == 1, "prior output")
    keys = list(range(521))
    for i in (0, 127, 255, 256, 511, 520):
        keys[i] = "prior"
    keys[257] = keys[256] = "new"
    keys[513] = keys[128]
    for i, key in enumerate(keys):
        output(a, i, key)
    for i, key in enumerate(("prior", "new", keys[128], keys[512], keys[519], "only-here")):
        output(b, i, key)
    before = snapshot(root, trees, [primary])
    plan = compact_preview(binary, primary, trees, "--small-files")
    projected = must_json(binary, primary, "space", "--include-ignored", "--zstd", "--small-files",
                          "--under", a, "--under", b, "--under", old, "--json")
    require(projected["complete"] and projected["compression"] == plan, projected)
    require(plan["files"] == len(saved) - 1 and plan["reused_files"] == len(saved) - len(first), plan)
    require([r["reused_files"] for r in plan["worktrees"]] == [7, 5, 0], plan)
    require(before == snapshot(root, trees, [primary]), "batch preview mutated fixture")
    require(apply(binary, primary, trees, "--small-files") == dict(plan, apply=True), "batch divergence")
    require(before[1:] == snapshot(root, trees, [primary])[1:], "batch Git state changed")
    for path, (source, inode, content) in saved.items():
        require(path.stat().st_ino == inode and digest(path.read_bytes()) == content, path)
        if path != source:
            require_shared(path, source, path.stat().st_size)
    require(not compact_preview(binary, primary, trees, "--small-files")["files"], "repeat batch")


def late_add(binary, root, primary, recipient, donor, last, *, dependencies=False, web=False):
    scope = "dist" if web else "node_modules" if dependencies else "target"
    flags = ["--web"] if web else ["--dependencies"] if dependencies else []
    suffix = "js" if web else "ignored"
    # Stage a file after its tree was scanned, as Git starts listing the last tree.
    wrapper = put(root, "bin/git", b"""#!/bin/sh
set -eu
case " $* " in
  *" ls-files "*) if test "$PWD" = "$LAST"; then
    if test -z "${SECOND:-}"; then
      "$REAL" -C "$CHANGED" add -f -- "$SCOPE/late.$SUFFIX"
    elif ! mkdir "$SECOND" 2>/dev/null; then
      "$REAL" -C "$CHANGED" add -f -- "$SCOPE/older.$SUFFIX"
    fi
  fi ;;
esac
exec "$REAL" "$@"
""", 0o755)
    rel = f"{scope}/late.{suffix}"
    data = packed("late", 2 * MIN)
    src = put(donor, rel, data)
    extent_check(src, len(data))
    require(apply(binary, primary, [donor], *flags)["files"] == 1, "donor setup")
    dst = put(recipient, rel, data)
    extent_check(dst, len(data))
    later = root / "later"
    run(primary, "git", "worktree", "add", "-q", "--detach", later)
    extra = put(later, rel, packed("independent", 5 * MIN))
    extent_check(extra, 5 * MIN)
    original = (fiemap(src), fiemap(dst), fiemap(extra))
    # Staging a later, unrelated destination must stop the earlier remap
    # as well. Once staged, omit it in the donor and recipient cases.
    for tree in (later, donor, recipient):
        env = dict(ENV, REAL=shutil.which("git"), LAST=str(last), CHANGED=str(tree), SCOPE=scope, SUFFIX=suffix,
                   PATH=f"{wrapper.parent}:{ENV['PATH']}")
        paths = [recipient, donor, later, last] if tree == later else [recipient, donor, last]
        result = subprocess.run([binary, "compact", "--zstd", *flags, *paths, "--apply", "--json"],
                                cwd=primary, env=env, text=True, capture_output=True, timeout=60)
        require(run(tree, "git", "ls-files", "--", rel) == rel, "handoff not reached")
        doc = json.loads(result.stdout)
        require(result.returncode == 1 and not doc["complete"] and not doc["files"], doc)
        require(src.read_bytes() == dst.read_bytes() == data and extra.read_bytes() == packed("independent", 5 * MIN), doc)
        require(original == (fiemap(src), fiemap(dst), fiemap(extra)), doc)

    # The donor already passed its own second listing when another tree
    # stages it. Catch that change before even the unrelated first write.
    rel = f"{scope}/older.{suffix}"
    src = put(donor, rel, data)
    extent_check(src, len(data))
    require(apply(binary, primary, [donor], *flags)["files"] == 1, "old donor setup")
    paths = [src, put(later, rel, packed("other", MIN)), put(recipient, rel, data)]
    before = [fiemap(p) for p in paths]
    plan = compact_preview(binary, primary, [donor, later, recipient], *flags)
    require(plan["files"] == 2 and plan["reused_files"] == 1, plan)
    env = dict(ENV, REAL=shutil.which("git"), LAST=str(recipient), SECOND=str(root / "first-listing"),
               CHANGED=str(donor), SCOPE=scope, SUFFIX=suffix, PATH=f"{wrapper.parent}:{ENV['PATH']}")
    result = subprocess.run([binary, "compact", "--zstd", *flags, donor, later, recipient, "--apply", "--json"],
                            cwd=primary, env=env, text=True, capture_output=True, timeout=60)
    require(run(donor, "git", "ls-files", "--", rel) == rel, "second-listing handoff not reached")
    doc = json.loads(result.stdout)
    require(result.returncode == 1 and not doc["complete"] and not doc["files"], doc)
    require(before == [fiemap(p) for p in paths], "remapped despite staged donor")


def main(argv):
    if len(argv) != 2 or not sys.platform.startswith("linux"):
        print("usage: python3 -B tests/pack_rebuild.py ./bloodtrees (Linux Btrfs)", file=sys.stderr)
        return 2
    binary = Path(argv[1]).resolve(strict=True)
    require(binary.is_file() and os.access(binary, os.X_OK), "not executable")
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-pack-rebuild-")).resolve()
    print("Retained fixture:", scratch)
    require(run(scratch, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to a Btrfs directory")
    ENV.update(XDG_CONFIG_HOME=str(scratch / "xdg"), GIT_OPTIONAL_LOCKS="0")
    root = scratch / "fixture"
    root.mkdir()
    # linked-a sorts and is passed before linked-z, the donor tree below.
    p1, a, u, z = root / "primary", root / "linked-a", root / "linked-u", root / "linked-z"
    p2, f = root / "foreign-primary", root / "foreign-linked"
    repo(p1)
    repo(p2)
    for tree in (a, u, z):
        run(p1, "git", "worktree", "add", "-q", "--detach", tree)
    run(p2, "git", "worktree", "add", "-q", "--detach", f)
    priv_d, shared_d, build_d, prim_d, unm_d, for_d, decoy_d = (
        packed("cross-run-private", MIN), packed("cross-run-shared", MIN),
        packed("cross-run-build", MIN), packed("cross-run-primary", MIN),
        packed("cross-run-unmentioned", MIN), packed("cross-run-foreign", MIN),
        packed("same-size-decoy", MIN),
    )
    blobs = (priv_d, shared_d, build_d, prim_d, unm_d, for_d, decoy_d)
    require(all(len(b) == MIN for b in blobs) and len({digest(b) for b in blobs}) == 7, "blob fixture")
    priv = put(z, "target/priv-donor.ignored", priv_d)
    sh1, sh2 = put(z, "target/shared-one.ignored", shared_d), put(z, "target/shared-two.ignored", shared_d)
    bd = put(z, "build/build-donor.ignored", build_d)
    ud = put(u, "target/unmentioned-donor.ignored", unm_d)
    fd = put(f, "target/foreign-donor.ignored", for_d)
    prim = put(p1, "target/primary-donor.ignored", b"")  # Compressed by hand: a tempting donor.
    os.setxattr(prim, PROP, b"zstd")
    prim.write_bytes(prim_d)
    os.utime(prim, ns=(MTIME, MTIME))
    encoded = sum(n for _l, _p, n, flags in fiemap(prim) if flags & ENCODED)
    require(prop(prim) == b"zstd" and encoded >= MIN // 2 and digest(prim.read_bytes()) == digest(prim_d),
            "primary donor fixture is not encoded")
    for donor in (priv, sh1, sh2, bd, ud, fd):
        extent_check(donor, MIN)
    # First run: one private donor, one shared pair, one build donor.
    doc = apply(binary, p1, (a, z, u))
    require(counts(doc) == (5, 5, 5 * MIN, 1, MIN) and doc["estimated_savings_bytes"] > 0, doc)
    require(counts(apply(binary, p2, (f,))) == (1, 1, MIN, 0, 0), "foreign first run")
    for donor in (priv, bd, ud, fd):
        extent_check(donor, MIN, True)
    require_shared(sh1, sh2, MIN)
    require(digest(prim.read_bytes()) == digest(prim_d), "first run touched the primary donor")
    # New private outputs in linked-a, added after the donors were compressed.
    specs = [
        ("priv", "target/priv-recipient.ignored", priv_d),
        ("shared", "target/shared-recipient.ignored", shared_d),
        ("primary", "target/primary-recipient.ignored", prim_d),
        ("unmentioned", "target/unmentioned-recipient.ignored", unm_d),
        ("decoy", "target/decoy.ignored", decoy_d),
        ("foreign", "target/foreign-recipient.ignored", for_d),
        ("buildcross", "target/buildcross.ignored", build_d),
        ("build", "build/build-recipient.ignored", build_d),
        ("cross-scope", "build/cross-scope.ignored", priv_d),
    ]
    recip = {}
    for label, name, data in specs:
        recip[label] = put(a, name, data)
        extent_check(recip[label], MIN)
    donors = {"priv": priv, "shared1": sh1, "shared2": sh2, "build": bd,
              "unmentioned": ud, "foreign": fd, "primary": prim}
    stray = put(root, "unnamed-checkout/target/stray.ignored", priv_d)
    trees, regs = (p1, a, u, z, p2, f), (p1, p2)
    before = snapshot(root, trees, regs)
    for bad in ((p1,), (root / "unnamed-checkout",), (a, root / "unnamed-checkout")):
        result = proc(binary, p1, "compact", "--zstd", *bad, "--apply", "--json")
        require(result.returncode != 0, f"accepted {bad}")
    require(snapshot(root, trees, regs) == before, "rejected arguments mutated the fixture")
    named = list(recip.values()) + list(donors.values())
    inodes = {path: path.stat().st_ino for path in named}
    # Recipients are named first; donors in linked-z must still supply them.
    preview = compact_preview(binary, p1, (a, z))
    foreign = compact_preview(binary, p2, (f,))
    require(counts(preview) == (13, 9, 9 * MIN, 3, 3 * MIN) and preview["estimated_savings_bytes"] > 0, preview)
    require(counts(preview["worktrees"][0]) == (9, 9, 9 * MIN, 3, 3 * MIN), preview)
    require(counts(preview["worktrees"][1]) == (4, 0, 0, 0, 0), preview)
    require(counts(foreign) == (1, 0, 0, 0, 0), foreign)
    space = (binary, p1, "space", "--include-ignored", "--zstd", "--json",
             "--repo", p2, "--repo", p1, "--under", f, "--under", a, "--under", z)
    doc = must_json(*space)
    require(doc["complete"] and doc["compression"] == assembled([foreign, preview]), doc)
    require(snapshot(root, trees, regs) == before, "preview or space mutated the fixture")
    applied = apply(binary, p1, (a, z))
    require(applied == dict(preview, apply=True), "preview and apply disagree")
    after = snapshot(root, trees, regs)
    require(before[1:] == after[1:] and before[0].keys() == after[0].keys(), "Git or paths changed")
    affected = {str(path.relative_to(root)) for path in named if path not in (prim, ud, fd)}
    for name, old in before[0].items():
        new = after[0][name]
        require(old[:3] == new[:3] if name in affected else old == new, name)
    require(all(path.stat().st_ino == inodes[path] for path in named), "an inode was replaced")
    for label, _name, data in specs:
        require(recip[label].read_bytes() == data, label)
    for path, data in ((priv, priv_d), (sh1, shared_d), (sh2, shared_d), (bd, build_d),
                       (ud, unm_d), (fd, for_d), (prim, prim_d)):
        require(path.read_bytes() == data, path)
    require_shared(recip["priv"], priv, MIN)
    require_shared(recip["shared"], sh1, MIN)
    require_shared(recip["build"], bd, MIN)
    require_shared(sh1, sh2, MIN)
    tempted = {"primary": prim, "unmentioned": ud, "decoy": priv, "foreign": fd,
               "buildcross": bd, "cross-scope": priv}
    for label, donor in tempted.items():
        extent_check(recip[label], MIN, True)  # Fresh compression: encoded, never shared.
        require(shared_bytes(recip[label], donor) == 0, f"unexpected sharing: {label}")
    for command in (compact_preview, apply):
        repeated = command(binary, p1, (a, z))
        zeros = (repeated["files"], repeated["input_bytes"], repeated["estimated_savings_bytes"],
                 repeated["reused_files"], repeated["reused_bytes"])
        require(zeros == (0, 0, 0, 0, 0) and repeated["candidates"] == 13, repeated)
        require(snapshot(root, trees, regs) == after, "repeat pass mutated the fixture")
    comp = must_json(*space)["compression"]
    require((comp["files"], comp["input_bytes"], comp["reused_files"], comp["reused_bytes"]) == (0, 0, 0, 0), comp)
    require(stray.read_bytes() == priv_d, "unnamed stray changed")
    rolling_batch(binary, root, p1)
    batch_edges(binary, root, p1)
    late_add(binary, scratch, p1, a, z, u)
    print("ok: new outputs reuse compressed donors from earlier runs, same repo and scope only")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
