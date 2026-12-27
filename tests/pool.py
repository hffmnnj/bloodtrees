#!/usr/bin/env python3
"""Black-box compact --pool CLI checks on Linux Btrfs.

Usage: python3 tests/pool.py ./bloodtrees
"""

import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bench"))
from run import ENV, digest, exclusive, payload, require, run, seed  # noqa: E402
from pool import unique  # noqa: E402

SIZE = 1 << 20
NAMES = [
    "common.bin",
    "shared.bin",
    "rename-src.bin",
    "renamed-dst.bin",
    "dirty-source.bin",
    "dirty-dest.bin",
    "staged.bin",
    "hardlink.bin",
    "link-common",
    "link-hidden",
    ".hidden-cache.bin",
]
PRIMARY = [".gitignore", "common.bin", "hardlink.bin", "link-common"]


def commit(cwd, message):
    run(cwd, "git", "-c", "user.name=Pool", "-c", "user.email=pool@example.invalid", "commit", "-qm", message)


def proc(binary, cwd, *args):
    return subprocess.run([str(binary), *args], cwd=str(cwd), env=ENV, capture_output=True, timeout=300)


def must(binary, cwd, *args):
    result = proc(binary, cwd, *args)
    require(result.returncode == 0, f"{args}: exit={result.returncode} {result.stdout!r} {result.stderr!r}")
    return result


def build(scratch):
    repo, foreign_repo = scratch / "repo", scratch / "foreign-repo"
    for path in (repo, foreign_repo):
        path.mkdir()
        run(path, "git", "init", "-q", "-b", "main")
    data = {
        key: payload(key, SIZE)
        for key in (
            "common",
            "shared",
            "rename",
            "dirty_source",
            "dirty_dest",
            "staged_old",
            "staged_new",
            "hardlink",
            "hidden",
            "foreign",
        )
    }
    data["dirty_source_work"] = (
        bytes(b ^ 0x5A for b in data["dirty_source"][:4096]) + data["dirty_source"][4096:]
    )
    data["dirty_dest_work"] = bytes(b ^ 0xA5 for b in data["dirty_dest"][:4096]) + data["dirty_dest"][4096:]
    (repo / ".gitignore").write_text(".hidden-cache.bin\n")
    (repo / "common.bin").write_bytes(data["common"])
    (repo / "hardlink.bin").write_bytes(data["hardlink"])
    os.symlink("common.bin", repo / "link-common")
    run(repo, "git", "add", "--", ".gitignore", "common.bin", "hardlink.bin", "link-common")
    commit(repo, "base")
    run(repo, "git", "switch", "-q", "-c", "pool-a")
    for name, key in (
        ("shared.bin", "shared"),
        ("rename-src.bin", "rename"),
        ("dirty-source.bin", "dirty_source"),
        ("dirty-dest.bin", "dirty_dest"),
        ("staged.bin", "staged_old"),
    ):
        (repo / name).write_bytes(data[key])
    os.symlink(".hidden-cache.bin", repo / "link-hidden")
    run(
        repo,
        "git",
        "add",
        "--",
        "shared.bin",
        "rename-src.bin",
        "dirty-source.bin",
        "dirty-dest.bin",
        "staged.bin",
        "link-hidden",
    )
    commit(repo, "pool-a")
    run(repo, "git", "switch", "-q", "-c", "pool-b")
    run(repo, "git", "mv", "--", "rename-src.bin", "renamed-dst.bin")
    commit(repo, "rename")
    run(repo, "git", "switch", "-q", "main")
    wt1, wt2 = scratch / "wt1", scratch / "wt2"
    run(repo, "git", "worktree", "add", "-q", str(wt1), "pool-a")
    run(repo, "git", "worktree", "add", "-q", str(wt2), "pool-b")
    (foreign_repo / "foreign.txt").write_bytes(data["foreign"])
    run(foreign_repo, "git", "add", "--", "foreign.txt")
    commit(foreign_repo, "foreign")
    foreign = scratch / "foreign-wt"
    run(foreign_repo, "git", "worktree", "add", "-q", "-b", "foreign-branch", str(foreign))

    for wt, dirty, work in (
        (wt1, "dirty-source.bin", data["dirty_source_work"]),
        (wt2, "dirty-dest.bin", data["dirty_dest_work"]),
    ):
        with (wt / dirty).open("r+b") as fh:
            fh.write(work[:4096])
        staged = wt / "staged.bin"
        ino = staged.stat().st_ino
        with staged.open("r+b") as fh:
            fh.write(data["staged_new"])
        require(staged.stat().st_ino == ino, "staged inode")
        run(wt, "git", "add", "--", "staged.bin")
        (wt / ".hidden-cache.bin").write_bytes(data["hidden"])
        run(wt, "git", "check-ignore", "-q", ".hidden-cache.bin")
        require(
            run(wt, "git", "diff", "--name-only") == dirty
            and run(wt, "git", "diff", "--cached", "--name-only") == "staged.bin",
            f"fixture status {wt}",
        )
        require(
            (os.readlink(wt / "link-common"), os.readlink(wt / "link-hidden"))
            == ("common.bin", ".hidden-cache.bin"),
            "symlink fixture",
        )
    external = scratch / "external-hardlink.bin"
    os.link(wt2 / "hardlink.bin", external)
    hl, ext = (wt2 / "hardlink.bin").stat(), external.stat()
    require(hl.st_nlink == 2 and (hl.st_dev, hl.st_ino) == (ext.st_dev, ext.st_ino), "hardlink fixture")
    require(
        run(repo, "git", "symbolic-ref", "--short", "HEAD") == "main"
        and run(wt1, "git", "symbolic-ref", "--short", "HEAD") == "pool-a"
        and run(wt2, "git", "symbolic-ref", "--short", "HEAD") == "pool-b",
        "branch fixture",
    )
    require(
        not (repo / "shared.bin").exists() and not (repo / "rename-src.bin").exists(),
        "branch payload in primary",
    )
    require(
        str(foreign.resolve()) not in run(repo, "git", "worktree", "list", "--porcelain"), "foreign registered"
    )

    def oid(tree, name):
        return run(tree, "git", "ls-files", "-s", "--", name).split()[1]

    require(
        oid(wt1, "shared.bin") == oid(wt2, "shared.bin")
        and oid(wt1, "rename-src.bin") == oid(wt2, "renamed-dst.bin"),
        "fixture OIDs",
    )
    return dict(
        repo=repo, wt1=wt1, wt2=wt2, foreign_repo=foreign_repo, foreign=foreign, external=external, data=data
    )


def record(path):
    if not os.path.lexists(path):
        return None
    st = os.lstat(path)
    rec = (st.st_dev, st.st_ino, st.st_mode, st.st_nlink, st.st_size)
    if stat.S_ISLNK(st.st_mode):
        return rec + (os.readlink(path),)
    return rec + (digest(path.read_bytes()),) if stat.S_ISREG(st.st_mode) else rec


def state(fx):
    trees = {
        "repo": (fx["repo"], PRIMARY),
        "wt1": (fx["wt1"], NAMES),
        "wt2": (fx["wt2"], NAMES),
        "foreign_repo": (fx["foreign_repo"], ["foreign.txt"]),
        "foreign": (fx["foreign"], ["foreign.txt"]),
    }
    out = {
        key: (
            {name: record(tree / name) for name in names},
            run(tree, "git", "status", "--porcelain"),
            run(tree, "git", "ls-files", "-s"),
        )
        for key, (tree, names) in trees.items()
    }
    out["external"] = record(fx["external"])
    return out


def usages(fx):
    w1, w2 = fx["wt1"], fx["wt2"]
    items = (
        ("common", w1 / "common.bin"),
        ("shared1", w1 / "shared.bin"),
        ("shared2", w2 / "shared.bin"),
        ("rename1", w1 / "rename-src.bin"),
        ("rename2", w2 / "renamed-dst.bin"),
        ("hidden1", w1 / ".hidden-cache.bin"),
        ("hidden2", w2 / ".hidden-cache.bin"),
        ("hardlink", w2 / "hardlink.bin"),
    )
    return {key: exclusive([path]) for key, path in items}


def checks(binary, scratch):
    fx = build(scratch)
    repo, wt1, wt2, foreign, data = fx["repo"], fx["wt1"], fx["wt2"], fx["foreign"], fx["data"]
    rep, w1, w2, fr = str(repo), str(wt1), str(wt2), str(foreign)
    baseline, base_usage = state(fx), usages(fx)
    fail_cases = [
        ("missing", ["compact", "--pool"]),
        ("missing apply", ["compact", "--pool", "--apply"]),
        ("duplicate", ["compact", "--pool", w1, w1, "--apply"]),
        ("primary", ["compact", "--pool", rep, "--apply"]),
        ("primary later", ["compact", "--pool", w1, rep, "--apply"]),
        ("foreign", ["compact", "--pool", fr, "--apply"]),
        ("foreign later", ["compact", "--pool", w1, fr, "--apply"]),
        ("missing later", ["compact", "--pool", w1, str(scratch / "no-such-wt"), "--apply"]),
        ("build", ["compact", "--pool", w1, "--build", "--apply"]),
        ("overlapping", ["compact", "--pool", w1, "--dependencies", "--artifacts", "--apply"]),
        ("two outputs", ["compact", "--pool", w1, "--artifacts", "--artifacts=build", "--apply"]),
        ("unknown output", ["compact", "--pool", w1, "--artifacts=cache", "--apply"]),
        ("against", ["compact", "--pool", w1, "--against", w2, "--apply"]),
        ("build against", ["compact", "--pool", w1, "--build", "--against", w2, "--apply"]),
    ]
    for label, args in fail_cases:
        result = proc(binary, repo, *args)
        require(result.returncode != 0, f"{label}: expected failure: {result.stdout!r} {result.stderr!r}")
        require(state(fx) == baseline and usages(fx) == base_usage, f"{label}: mutated fixture")

    require(proc(binary, wt1, "compact", "--pool", w2, "--apply").returncode != 0, "linked caller")
    preview = must(binary, repo, "compact", "--pool", w1, w2)
    require(b"Preview" in preview.stdout + preview.stderr, "preview output")
    require(state(fx) == baseline and usages(fx) == base_usage, "preview mutated fixture")

    must(binary, repo, "compact", "--pool", w1, "--apply")
    after_primary, primary_usage = state(fx), usages(fx)
    require(after_primary == baseline, "primary-only apply changed bytes/inodes/Git state")
    require(primary_usage == dict(base_usage, common=0), "primary-only extent outcomes")

    must(binary, repo, "compact", "--pool", w1, w2, "--apply")
    after_pool, pool_usage = state(fx), usages(fx)
    require(after_pool == baseline, "pool apply changed bytes/inodes/Git state")
    require(
        pool_usage["shared1"] == pool_usage["shared2"] == pool_usage["rename1"] == pool_usage["rename2"] == 0,
        "payload not shared",
    )
    require(pool_usage["hidden1"] == pool_usage["hidden2"] == SIZE, "ignored hidden file changed")
    require(pool_usage["hardlink"] == base_usage["hardlink"], "external hardlink destination changed")
    require(
        (wt1 / "dirty-source.bin").read_bytes() == data["dirty_source_work"]
        and (wt2 / "dirty-dest.bin").read_bytes() == data["dirty_dest_work"],
        "dirty bytes lost",
    )
    require(
        (wt2 / "dirty-source.bin").read_bytes() == data["dirty_source"]
        and (wt1 / "dirty-dest.bin").read_bytes() == data["dirty_dest"],
        "clean sibling bytes changed",
    )
    require(
        (wt1 / "staged.bin").read_bytes() == data["staged_new"] == (wt2 / "staged.bin").read_bytes(),
        "staged bytes lost",
    )
    hl, ext = (wt2 / "hardlink.bin").stat(), fx["external"].stat()
    require(hl.st_nlink == 2 and (hl.st_dev, hl.st_ino) == (ext.st_dev, ext.st_ino), "hardlink identity lost")
    require(
        os.path.islink(wt2 / "link-common") and os.readlink(wt2 / "link-common") == "common.bin",
        "symlink changed",
    )

    must(binary, repo, "compact", "--pool", w1, w2, "--apply")
    require(state(fx) == after_pool and usages(fx) == pool_usage, "second apply not idempotent")


def check_redirect(binary, scratch):
    source = seed(scratch, [("data/file", "redirect", SIZE)])
    target = scratch / "redirect"
    run(source, "git", "worktree", "add", "-q", "--detach", target)
    outside = scratch / "outside"
    (target / "data").rename(outside)
    (target / "data").symlink_to(outside, target_is_directory=True)
    path = outside / "file"
    original = record(path), exclusive([path])
    for args in ([], ["--apply"]):
        result = proc(binary, source, "compact", "--pool", target, *args)
        require(result.returncode != 0, "followed a symlink in the target's ancestors")
        require((record(path), exclusive([path])) == original, "remapped file outside worktree")


def check_dependencies(binary, scratch):
    repo = scratch / "packages"
    repo.mkdir()
    run(repo, "git", "init", "-qb", "main")
    (repo / ".gitignore").write_text("node_modules/\ncache/\ntarget/\nbuild/\n")
    data = payload("dependency", SIZE)
    tracked = "node_modules/tracked/file.js"
    (repo / tracked).parent.mkdir(parents=True)
    (repo / tracked).write_bytes(data)
    run(repo, "git", "add", "-f", ".gitignore", tracked)
    commit(repo, "tracked exception")
    a, b = scratch / "one", scratch / "two"
    for tree in (a, b):
        run(repo, "git", "worktree", "add", "-q", "--detach", tree)
    donor = a / "node_modules/first/file.js"
    target = b / "app/node_modules/deep/file.js"
    unrelated = b / "cache/file.js"
    private = b / "node_modules/else/file.js"
    hard = b / "node_modules/hard/file.js"
    duplicate = b / "node_modules/last/file.js"
    renamed = b / "node_modules/addon/bundle.js"
    for path in (donor, target, unrelated, hard, private):
        path.parent.mkdir(parents=True)
        path.write_bytes(data if path != private else payload("different", SIZE))
    os.link(hard, scratch / "external.js")
    duplicate.parent.mkdir()
    duplicate.write_bytes(private.read_bytes())
    renamed.parent.mkdir()
    renamed.write_bytes(data)
    (b / "node_modules/soft").symlink_to(unrelated.parent, target_is_directory=True)
    files = [donor, target, private, duplicate, renamed, unrelated, hard, b / tracked, a / tracked]
    original = [record(p) for p in files]
    require(exclusive(files) == len(files) * SIZE, "unexpected initial sharing")
    args = ["compact", "--pool", a, b, "--dependencies"]
    require(b"Preview only:" in must(binary, repo, *args).stdout, "missing package preview")
    require(exclusive(files) == len(files) * SIZE, "package preview wrote files")
    must(binary, repo, *args, "--apply")
    require([record(p) for p in files] == original, "dependency contents or identities changed")
    require(exclusive([donor, target, renamed]) == 0, "nested or renamed dependency was not shared")
    require(exclusive([private, duplicate]) == 0, "same-size decoy suppressed another group")
    require(exclusive(files[5:]) == (len(files) - 5) * SIZE, "unrelated or tracked file remapped")
    require(b"0 matching private bytes" in must(binary, repo, *args).stdout, "second pass counted shares")

    output = a / "target/lib/first.rlib"
    copy = b / "app/target/lib/second.rlib"
    guardian = b / "target/lib"
    guardian.mkdir(parents=True)
    nested = b / "target/node_modules/nested.js"
    nested.parent.mkdir()
    redirected = b / "target/link"
    redirected.symlink_to(unrelated.parent, target_is_directory=True)
    protected = [guardian / "dep-graph.part.bin", guardian / "run.lock", guardian / "linked.o", nested]
    for path in [output, copy, *protected]:
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(data)
    os.link(protected[2], scratch / "external.o")
    # Track an exception after checkout; Git, not the directory name,
    # decides if the file is eligible for ignored-output sharing.
    tracked_output = guardian / "tracked.o"
    tracked_output.write_bytes(data)
    run(b, "git", "add", "-f", tracked_output)
    protected.extend([unrelated, tracked_output])
    checks = [output, copy, *protected]
    original = [record(p) for p in checks]
    require(exclusive(checks) == len(checks) * SIZE, "unexpected artifact sharing")
    args = ["compact", "--pool", a, b, "--artifacts"]
    require(f"Preview only: {SIZE} ".encode() in must(binary, repo, *args).stdout, "artifact preview")
    require(exclusive(checks) == len(checks) * SIZE, "artifact preview applied changes")
    must(binary, repo, *args, "--apply")
    require([record(p) for p in checks] == original, "output contents or identities changed")
    require(exclusive([output, copy]) == 0, "renamed output was not shared")
    require(exclusive(protected) == len(protected) * SIZE, "touched excluded output or nested dependency")
    require(b"0 matching private bytes" in must(binary, repo, *args).stdout, "second artifact preview")

    output_a = a / "build/out/demo.class"
    output_b = b / "app/build/generated/demo.class"
    protected = [
        b / name
        for name in (
            "build/target/out",
            "target/build/out",
            "build/node_modules/out",
            "node_modules/build/out",
            "build/coordinator.lock",
            "build/build.part.bin",
            "other/building/out",
        )
    ]
    checks = [output_a, output_b, *protected]
    for path in checks:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    original = [record(p) for p in checks]
    require(exclusive(checks) == len(checks) * SIZE, "unexpected build sharing")
    args = ["compact", "--pool", a, b, "--artifacts=build"]
    require(f"Preview only: {SIZE} ".encode() in must(binary, repo, *args).stdout, "build preview")
    require(exclusive(checks) == len(checks) * SIZE, "build preview mutated files")
    must(binary, repo, *args, "--apply")
    require([record(p) for p in checks] == original, "build contents or identities changed")
    require(exclusive([output_a, output_b]) == 0, "build directories not pooled")
    require(exclusive(protected) == len(protected) * SIZE, "nested or unrelated output remapped")
    require(b"0 matching private bytes" in must(binary, repo, *args).stdout, "second build preview")


def check_rust_libraries(binary, scratch):
    base = scratch / "libraries"
    base.mkdir()
    repo = seed(base, [])
    a, b = base / "a", base / "b"
    for tree in (a, b):
        run(repo, "git", "worktree", "add", "-q", "--detach", tree)
    files = []
    for j, ext in enumerate(("rmeta", "rlib"), 1):
        data = payload(ext, SIZE * j)
        first = a / "build/target/debug/deps" / f"libtree_2-0123456789abcdef.{ext}"
        second = b / "build/target/release/deps" / f"libtree_2-fedcba9876543210.{ext}"
        for p in (first, second):
            p.parent.mkdir(exist_ok=True, parents=True)
        first.write_bytes(data)
        second.write_bytes(b"X" * 4096 + data[4096:] + b"private")
        malformed = second.with_name(f"libtree_2-xxxxxxxxxxxxxxxx.{ext}")
        malformed.write_bytes(data + b"x")
        distant = second.with_name(f"libtree_2-1111111111111111.{ext}")
        distant.write_bytes(data + b"y" * 1024)
        renamed = second.with_name(f"renamed.{ext}")
        renamed.write_bytes(data)
        files.extend((first, second, malformed, distant, renamed))

    before = unique(files)
    snapshot = [(record(f), f.stat().st_mtime_ns) for f in files]
    wanted = 6 * SIZE - 2 * 4096
    args = ["compact", "--pool", a, b, "--artifacts"]
    require(f"Preview only: {wanted} " in run(repo, binary, *args), "wrong library estimate")
    doc = json.loads(run(repo, binary, "space", "--include-ignored", "--json"))
    require(doc["complete"] and doc["matched_bytes"] == wanted, "library reports disagree")
    require(unique(files) == before, "library preview remapped data")
    require(f"Remapped {wanted} " in run(repo, binary, *args, "--apply"), "library remap")
    require(before - unique(files) == wanted, "actual library extent reduction")
    require([(record(f), f.stat().st_mtime_ns) for f in files] == snapshot, "modified a library")
    require("Preview only: 0 " in run(repo, binary, *args), "repeat counted shared library data")


def check_missing_donor(binary, scratch):
    base = scratch / "missing"
    base.mkdir()
    source = seed(base, [("data/edited", "gone", SIZE)])
    a, b = base / "first", base / "second"
    for dest in (a, b):
        run(source, "git", "worktree", "add", "-q", "--detach", dest)
    (source / "data/edited").rename(source / "local-change")
    working = [tree / "data/edited" for tree in (a, b)]
    require(exclusive(working) == 2 * SIZE, "expected private starting files")
    for opts in ([], ["--apply"]):
        must(binary, source, "compact", "--pool", a, b, *opts)
    require(exclusive(working) == 0, "missing primary prevented sibling sharing")
    require(not (source / "data/edited").exists(), "recreated locally removed file")


def main(argv):
    if len(argv) != 2 or not Path(argv[1]).is_file() or not os.access(argv[1], os.X_OK):
        print("usage: python3 tests/pool.py ./bloodtrees", file=sys.stderr)
        return 2
    if not sys.platform.startswith("linux"):
        print("tests/pool.py requires Linux Btrfs", file=sys.stderr)
        return 2
    binary = Path(argv[1]).resolve()
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-pool-")).resolve()
    print("Retained fixture:", scratch)
    require(run(scratch, "stat", "-f", "-c", "%T", ".") == "btrfs", "scratch is not Btrfs")
    checks(binary, scratch)
    check_redirect(binary, scratch)
    check_dependencies(binary, scratch)
    check_rust_libraries(binary, scratch)
    check_missing_donor(binary, scratch)
    print("ok: compact --pool CLI guards, dirty/staged bytes, inodes and storage verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
