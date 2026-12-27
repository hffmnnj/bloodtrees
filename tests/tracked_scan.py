#!/usr/bin/env python3
"""Tracked listings are complete, NUL-framed and successful before any sharing."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from rotated import BLOCK, ENV, commit, payload, require, run, snapshot
from pool import unique


SHIM = """#!/usr/bin/env python3
import os, subprocess, sys
args = [os.environ["REAL"], *sys.argv[1:]]
if "ls-files" not in args or os.getcwd() != os.environ["TARGET"]:
    os.execv(args[0], args)
records = subprocess.check_output(args)
assert "-stz" in args and "--sparse" in args and records.endswith(b"\\0") and len(records) > 65536
mode = os.environ["CASE"]
if mode == "truncated":
    records = records[:-1]
if mode == "invalid":
    records += b"\\xff\\0"
if mode == "empty":
    records += b"\\0"
if mode == "long":
    records += b"a" * 65537 + b"\\0"
for start in range(0, len(records), 137):
    sys.stdout.buffer.write(records[start:start + 137])
    sys.stdout.buffer.flush()
if mode == "exit":
    sys.exit(37)
"""


def exercise(root, binary):
    src, tree = root / "src", root / "tree"
    run(root, "git", "init", "-q", "-b", "main", "--object-format=sha256", src)
    files = {f"set/{n}": payload(n, 65536) for n in ("-first", "t ab\tname", "ü\nend")}
    commit(src, files, "initial", set())
    run(src, "git", "worktree", "add", "-q", "--detach", tree)
    # Introduce real index entries with no work files. They span many
    # buffers before, between and after the existing files.
    oid = run(src, "git", "rev-parse", "HEAD:set/-first")
    records = "".join(f"100644 {oid}\t{d}/missing-☃-{j:04}\0"
                      for d in ("before", "set", "zz") for j in range(512))
    subprocess.run(["git", "update-index", "-z", "--index-info"], input=records.encode(), cwd=tree,
                   env=ENV, check=True, timeout=30)
    paths = [base / n for base in (src, tree) for n in files]
    before = unique(paths)
    require(before == 2 * sum(map(len, files.values())), "initial extents not private")

    def state():
        return [snapshot(p, [p / n for n in files]) for p in (src, tree)]

    start = state()
    shim = root / "git"
    shim.write_text(SHIM)
    shim.chmod(0o700)
    pool = ["compact", "--pool", tree]

    def invoke(mode, *args):
        env = dict(ENV, CASE=mode, REAL=shutil.which("git"), TARGET=str(tree), PATH=f"{root}:{ENV['PATH']}")
        return subprocess.run([binary, *args], cwd=src, env=env, capture_output=True, text=True, timeout=30)

    for mode in ("truncated", "empty", "long", "invalid", "exit"):
        p = invoke(mode, "space", "--json")
        doc = json.loads(p.stdout)
        require(p.returncode and not doc["complete"] and not doc["matched_bytes"], (mode, p))
        p = invoke(mode, *pool, "--apply")
        require(p.returncode and unique(paths) == before and state() == start, (mode, p))
    p = invoke("ok", "space", "--json")
    doc = json.loads(p.stdout)
    require(not p.returncode and doc["complete"] and doc["matched_bytes"] == before // 2, p)
    require(doc["scopes"][0]["candidates"] == len(files) and unique(paths) == before, "wrong eligibility")
    p = invoke("ok", *pool, "--apply")
    require(not p.returncode and unique(paths) == before // 2 and state() == start, p)
    repeat = json.loads(run(src, binary, "space", "--json"))
    require(repeat["complete"] and not repeat["matched_bytes"], repeat)


def repeated(root, binary):
    src = root / "primary"
    run(root, "git", "init", "-q", "-b", "main", src)
    base = commit(src, {"base": b"keep\n"}, "base", set())
    data = payload("same", 64 * BLOCK)
    files = dict.fromkeys(("a", "b", "c", "d", "e"), data)
    rev = commit(src, files, "new duplicates", {"b"})
    run(src, "git", "switch", "-q", "--detach", base)
    tree, untouched = root / "new", root / "not-selected"
    for dest in (tree, untouched):
        run(src, "git", "worktree", "add", "-q", "--detach", dest, rev)
    # A hard link is neither a seed nor a target. Change one page in
    # the first eligible copy and stage different bytes in the last.
    os.link(tree / "a", root / "external")
    with (tree / "b").open("r+b") as f:
        f.write(payload("dirty", BLOCK))
    (tree / "e").write_bytes(payload("staged", len(data)))
    run(tree, "git", "add", "--", "e")
    (tree / "e").write_bytes(data)
    paths = [tree / n for n in files]
    excluded = [untouched / n for n in files]
    initial = unique(paths)
    require(initial == len(files) * len(data) == unique(excluded), "fixture is not private")
    old = snapshot(tree, paths), snapshot(untouched, excluded)
    # b is not a target. c and d each have one differing page. e has
    # another index blob and cannot serve or match either group.
    expected = 2 * (len(data) - BLOCK)
    preview = json.loads(run(src, binary, "space", "--under", tree, "--json"))
    require(preview["complete"] and preview["matched_bytes"] == expected, preview)
    args = [binary, "compact", "--pool", tree]
    require(f"Preview only: {expected} matching" in run(src, *args) and unique(paths) == initial,
            "preview changed files or disagreed")
    require(f"Remapped {expected} matching" in run(src, *args, "--apply"), "wrong result")
    require(initial - unique(paths) == expected and unique(excluded) == initial, "wrong union")
    require("Preview only: 0 matching" in run(src, *args), "repeat was not a no-op")
    require(old == (snapshot(tree, paths), snapshot(untouched, excluded)), "contents or Git state changed")
    require((root / "external").samefile(tree / "a"), "hardlink changed")

    # The first copy is a source only, including in the native pass.
    # A hook changes its first block before the optimization begins.
    ref = snapshot(untouched, excluded)
    require("0 candidate files" in run(untouched, binary, "compact", "--against", src, "--apply"),
            "an explicit base used a local donor")
    require(unique(excluded) == initial, "explicit comparison changed extents")
    require("4 candidate files" in run(untouched, binary, "compact"), "local candidate count")
    run(untouched, binary, "compact", "--apply")
    require(unique(excluded) == len(data) and ref == snapshot(untouched, excluded), "plain compact")
    hook = src / ".git/hooks/post-checkout"
    hook.write_text("#!/bin/sh\nprintf Z | dd of=a bs=1 count=1 conv=notrunc status=none\n")
    hook.chmod(0o700)
    dest = root / "native"
    run(src, binary, "wt", "add", "-q", "--detach", dest, rev)
    require((dest / "a").read_bytes() == b"Z" + data[1:] and data[0:1] != b"Z", "hook edit lost")
    require(all((dest / n).read_bytes() == data for n in files if n != "a"), "hook edit leaked")
    require(run(dest, "git", "diff", "--name-only") == "a", "hook change not detected")
    require(unique([dest / n for n in files]) == len(data) + 4 * BLOCK, "native allocation")


if __name__ == "__main__":
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-tracked-scan-")).resolve()
    print("Retained fixture:", root)
    ENV.update(GIT_OPTIONAL_LOCKS="0", XDG_CONFIG_HOME=str(root / "isolated"))
    require(run(root, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to Btrfs")
    binary = Path(sys.argv[1]).resolve(strict=True)
    repeated(root, binary)
    exercise(root, binary)
    print("ok: new duplicate blobs, dirty and staged data, partial reads, SHA-256, malformed streams and late Git failure")
