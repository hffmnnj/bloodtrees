#!/usr/bin/env python3
"""Tracked inventory must not expand excluded directories to discover they are skipped."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from pool import ranges, unique
from run import ENV, digest, payload, require, run, seed

SIZE = 128 * 1024
NAMES = ("data/common", "data/dirty", "data/staged")
WRAPPER = """#!/bin/sh
set -eu
case " $* " in
  *" --others "*|*" -o "*) ;;
  *" ls-files "*) printf '%s\\n' "$*" >> "$SCAN_LOG" ;;
esac
exec "$REAL_GIT" "$@"
"""


def fixture(root):
    primary = seed(root, [(name, name, SIZE) for name in NAMES])
    trees = (primary, root / "first", root / "second")
    for tree in trees:
        if tree != primary:
            run(primary, "git", "worktree", "add", "-q", "--detach", tree)
        run(tree, "git", "sparse-checkout", "set", "--cone", "--sparse-index", "--", "data")
        for name in NAMES[1:]:
            (tree / name).write_bytes(payload(f"work:{name}", SIZE))
        (tree / "local").write_bytes(payload("untracked", SIZE))
        # Same working bytes, different contents staged.
        staged, dirty = NAMES[1:] if tree == trees[1] else NAMES[1:][::-1]
        run(tree, "git", "add", "--", staged)
        run(tree, "git", "update-index", "--index-version=4")
        require(run(tree, "git", "diff", "--name-only") == dirty and
                run(tree, "git", "diff", "--cached", "--name-only") == staged, "bad dirty fixture")
    return trees


def state(trees, paths):
    entries = []
    for tree in trees:
        admin = Path(run(tree, "git", "rev-parse", "--absolute-git-dir"))
        index = (admin / "index").read_bytes()
        records = run(tree, "git", "ls-files", "--sparse", "-stz").strip("\0").split("\0")
        dirs = [r.split("\t", 1)[1] for r in records if r.startswith("S 040000 ")]
        visible = {r.split("\t", 1)[1] for r in records if r.startswith("H ")}
        require(index[:8] == b"DIRC\0\0\0\4" and visible == {*NAMES, ".gitignore"} and dirs == ["src/"]
                and not os.path.lexists(tree / "src"), "not a sparse v4 checkout")
        entries.append((index, records, run(tree, "git", "status", "--porcelain", "-z", "-uall"),
                        run(tree, "git", "sparse-checkout", "list"), run(tree, "git", "rev-parse", "HEAD")))
    files = []
    for path in paths:
        st = path.lstat()
        files.append((st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_nlink, st.st_mtime_ns,
                      digest(path.read_bytes())))
    return entries, files, run(trees[0], "git", "worktree", "list", "--porcelain", "-z"), run(trees[0], "git", "show-ref")


def checks(binary, root):
    trees = fixture(root)
    primary, first, second = trees
    selected = [tree / name for tree in trees for name in NAMES]
    local = [tree / "local" for tree in trees]
    files = selected + local
    before = unique(files)
    require(before == len(files) * SIZE, "fixture did not start with private extents")
    initial = state(trees, files)
    extents = {path: list(ranges(path)) for path in files}
    shim = root / "git"
    shim.write_text(WRAPPER)
    shim.chmod(0o755)
    log = root / "scans"
    env = dict(ENV, REAL_GIT=shutil.which("git"), SCAN_LOG=str(log), PATH=f"{root}:{ENV['PATH']}")

    def call(cwd, *args):
        log.write_text("")
        result = subprocess.run([binary, *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=90)
        converting = args[0] == "convert"
        if converting:
            require(result.returncode and "requires a full, merged index" in result.stderr, result)
        else:
            require(result.returncode == 0, result)
        rows = [r.split() for r in log.read_text().splitlines()]
        flag = "-svz" if converting else "-stz"
        require(rows and all(flag in words and "--sparse" in words for words in rows), rows)
        require(state(trees, files) == initial, "changed bytes, identity or Git state")
        unchanged = local + selected[:len(NAMES)] if "--apply" in args else files
        require(all(list(ranges(p)) == extents[p] for p in unchanged), "changed protected extents")
        return result.stdout

    predicted = 2 * len(NAMES) * SIZE
    doc = json.loads(call(primary, "space", "--json"))
    require(doc["complete"] and doc["worktrees"] == 2 and doc["matched_bytes"] == predicted, doc)
    args = ["compact", "--pool", first, second]
    preview = call(primary, *args)
    require(f"Preview only: {predicted} matching private bytes across 2 worktrees" in preview and
            preview.count(" 0 unavailable:") == 2, preview)
    pairs = call(first, "compact", "--against", primary)
    require("3 candidate files against " in pairs and "Preview only" in pairs, pairs)
    dest = root / "converted"
    call(primary, "convert", "--to", "standalone", dest)
    require(not os.path.lexists(dest), "refused conversion created a destination")
    result = call(primary, *args, "--apply")
    require(f"Remapped {predicted} matching private bytes across 2 worktrees" in result and
            before - unique(files) == predicted and unique(local) == len(local) * SIZE, result)


if __name__ == "__main__":
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-sparse-scan-")).resolve()
    print("Retained fixture:", scratch)
    ENV.update(GIT_OPTIONAL_LOCKS="0", XDG_CONFIG_HOME=str(scratch / "xdg"))
    require(run(scratch, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to Btrfs")
    checks(Path(sys.argv[1]).resolve(strict=True), scratch)
    print("ok: sparse scans preserve Git state and bytes; pool preview matches real extents")
