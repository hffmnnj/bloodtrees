#!/usr/bin/env python3
"""Only selected linked files may be targets of --from-primary."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from pool import ranges, unique
from run import ENV, digest, payload, require, run

K = 1024
M = K * K
SCOPES = {"node_modules": "--dependencies", "target": "--artifacts", "build": "--artifacts=build"}


def put(root, name, data):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def fixture(root):
    primary, linked = root / "primary", root / "linked"
    run(root, "git", "init", "-qb", "main", primary)
    put(primary, ".gitignore", b"node_modules/\ntarget/\nbuild/\n")
    exact = payload("exact", M)
    tracked = payload("tracked", 512 * K)
    put(primary, "node_modules/tracked-donor", tracked)
    put(primary, "node_modules/tracked-target", exact)
    run(primary, "git", "add", "-f", ".gitignore", "node_modules")
    run(primary, "git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "seed")
    run(primary, "git", "worktree", "add", "-q", "--detach", linked)

    # A same-size decoy, renamed match and partial same-name match.
    put(primary, "node_modules/a/decoy", payload("decoy", M))
    put(primary, "node_modules/pkg/exact", exact)
    put(linked, "node_modules/other/renamed", exact)
    put(linked, "node_modules/other/not-from-tracked", tracked)
    head = payload("head", 384 * K)
    for tree in (primary, linked):
        put(tree, "node_modules/pkg/part", head + payload(tree.name, len(head)))
        for scope in ("build", "target"):
            put(tree, f"{scope}/{tree.name}/renamed-{tree.name}", payload(scope, M))
    for i, tree in enumerate((primary, linked)):
        # One renamed library within a size bucket and a larger cache
        # from a different session. Tail data must stay private.
        put(tree, f"target/debug/libtest-{i:016x}.rlib", payload("lib", 320 * K) + b"x" * (i * 16))
        put(tree, f"target/debug/incremental/pkg/run-{i}/dep-graph.bin",
            payload("graph", 192 * K) + payload("tail", i * 4096))

    # Large, equal primary files without a target must never be remapped.
    for name in ("dup-a", "nested/dup-b"):
        put(primary, "node_modules/" + name, payload("dups", 384 * K))
    for i, tree in enumerate((primary, linked)):
        for target in (primary, linked):
            file = put(target, f"node_modules/trap-{i}", payload(i, (640 + i * 256) * K))
            if tree == target:
                os.link(file, root / f"external-{i}")
    (linked / "node_modules/soft").symlink_to(primary / "node_modules/pkg", target_is_directory=True)
    return primary, linked


def snapshot(tree, files, physical):
    require(not run(tree, "git", "status", "--porcelain"), "fixture changed")
    index = Path(run(tree, "git", "rev-parse", "--absolute-git-dir")) / "index"
    data = [digest(index.read_bytes())]
    for path in files:
        st = path.lstat()
        stamp = st.st_ino, st.st_nlink, st.st_mode, st.st_size, st.st_mtime_ns
        data.append((stamp, digest(path.read_bytes()), list(ranges(path)) if physical else []))
    return data


def complementary(binary, root, primary, first):
    # One block matches the primary, another only the earlier worktree.
    # The opt-in must not mask a sibling's match with a same-name decoy.
    second = root / "second"
    run(primary, "git", "worktree", "add", "-q", "--detach", second)
    files = []
    for tree, pattern in ((primary, "ABC"), (first, "DEF"), (second, "AEG")):
        content = b"".join(payload(x, 4096) for x in pattern)
        files.append(put(tree, "build/partial.bin", content))
    before = unique(files)
    cmd = [binary, "compact", "--pool", first, second, "--artifacts=build"]
    require("Preview only: 4096 matching" in run(primary, *cmd), "missing sibling match")
    require("Preview only: 8192 matching" in run(primary, *cmd, "--from-primary"), "masked sibling match")
    require("Remapped 8192 matching" in run(primary, *cmd, "--from-primary", "--apply"), "wrong remap")
    require(before - unique(files) == 8192, "two-donor extent union")


def test(binary, root):
    ENV.update(XDG_CONFIG_HOME=str(root / "xdg"), GIT_OPTIONAL_LOCKS="0")
    require(run(root, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to Btrfs")
    primary, linked = fixture(root)
    files = {tree: [p for scope in SCOPES for p in (tree / scope).rglob("*")
                    if not p.is_symlink() and p.is_file()] for tree in (primary, linked)}
    all_files = files[primary] + files[linked]
    initial = unique(all_files)
    require(initial == sum((p.stat().st_size + 4095) // 4096 * 4096 for p in all_files), "fixture already shared")
    before = snapshot(primary, files[primary], True), snapshot(linked, files[linked], False)

    def check(remaining):
        require(unique(all_files) == remaining, "unexpected extent union")
        require(before == (snapshot(primary, files[primary], True), snapshot(linked, files[linked], False)),
                "primary extents, index, metadata or contents changed")
        require(os.readlink(linked / "node_modules/soft") == str(primary / "node_modules/pkg"), "symlink changed")

    def estimate(*args):
        report = json.loads(run(linked, binary, "space", "--include-ignored", "--json", *args))
        require(report["complete"] and report["worktrees"] == 1, report)
        return {s["name"]: s["matched_bytes"] for s in report["scopes"]}

    def compact(flag, *args):
        result = run(primary, binary, "compact", "--pool", linked, flag, *args)
        require("0 unavailable:" in result, result)
        return int(result.split()[0])

    extra = "--from-primary"
    for args in (["space", extra], ["space", extra, "--include-ignored", extra],
                 ["compact", extra], ["compact", "--pool", linked, extra, "--apply"],
                 ["compact", "--pool", extra, linked, "--artifacts", extra, "--apply"]):
        p = subprocess.run([binary, *args], cwd=primary, env=ENV, capture_output=True, timeout=30)
        require(p.returncode == 1, f"accepted {args}")
    base = {"tracked": M + 512 * K, "node_modules": 0, "build": 0, "target": 0}
    expected = dict(base, node_modules=M + 384 * K, target=M + 512 * K, build=M)
    require(estimate() == base and estimate(extra, "--under", linked) == expected, "incorrect survey")
    remaining = initial
    for name, flag in SCOPES.items():
        require(compact(flag) == 0 and compact(extra, flag) == expected[name], f"{name}: preview")
        check(remaining)
        require(compact(flag, "--apply", extra) == expected[name], f"{name}: remap")
        remaining -= expected[name]
        check(remaining)
        require(compact(extra, flag) == compact(flag, extra, "--apply") == 0, f"{name}: not idempotent")
    require(estimate(extra) == base, "wrong final estimate")
    check(remaining)
    complementary(binary, root, primary, linked)


if __name__ == "__main__":
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-primary-")).resolve()
    print("Retained fixture:", scratch)
    test(Path(sys.argv[1]).resolve(strict=True), scratch)
    print("ok: --from-primary survey, previews and extents agree; primary unchanged")
