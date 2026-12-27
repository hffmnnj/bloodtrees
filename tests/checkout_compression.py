#!/usr/bin/env python3
"""Check inheritance, physical sharing and scope of add --zstd on Btrfs."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from compression import prop, state  # tests/compression.py
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from pool import ranges
from run import ENV, digest, payload, require, run, seed

WRITE = """
from pathlib import Path
import os
out = Path(os.environ["BLOODTREES_OUT"])
(out / "nested").mkdir()
(out / "nested/cache").write_bytes(b"A" * 16384)
"""


def check_shared(src, dest):
    require(src.stat().st_ino != dest.stat().st_ino, f"hard link: {dest}")
    expected = list(ranges(src))
    require(expected and expected == list(ranges(dest)), f"not physically shared: {dest}")


def refusals(binary, root, src, plain):
    before = run(src, "git", "worktree", "list", "--porcelain")
    branches = run(src, "git", "show-ref", "--heads")

    def refuse(dest, *extra):
        existed = dest.exists()
        result = subprocess.run([binary, "add", dest, "--zstd", "--linked", "--branch", "new", *extra],
                                cwd=src, env=ENV, capture_output=True, text=True, timeout=30)
        require(result.returncode > 0 and dest.exists() == existed, f"unexpected result: {result}")

    refuse(root / "double", "--zstd")
    refuse(root / "duplicate-branch", "--branch", "other")
    sgid = root / "sgid parent"
    sgid.mkdir()
    sgid.chmod(0o2770)
    refuse(sgid / "child")
    require(prop(sgid) is None and sgid.stat().st_mode & 0o2000, "SGID parent changed")
    other = next((d for d in ("/dev/shm", "/tmp") if os.access(d, os.W_OK)
                  and run(d, "stat", "-f", "-c", "%T", ".") != "btrfs"), None)
    require(other is not None, "no non-Btrfs scratch filesystem available")
    tmp = Path(tempfile.mkdtemp(prefix="bloodtrees-zstd-unsupported-", dir=other)).resolve()
    print("Retained non-Btrfs fixture:", tmp)
    refuse(tmp / "tree")
    empty = root / "existing plain"
    empty.mkdir()
    refuse(empty)
    refuse(plain)
    require(not list(empty.iterdir()) and prop(empty) is None, "existing empty directory changed")
    require(run(src, "git", "worktree", "list", "--porcelain") == before, "registration leaked")
    require(run(src, "git", "show-ref", "--heads") == branches, "branch leaked")


def shared_admin(binary, root):
    # The registry may have different inheritance than .git itself.
    for kind in ("inherited", "configured"):
        folder = root / kind
        folder.mkdir()
        src = seed(folder, [])
        registry = src / ".git/worktrees"
        if kind == "configured":
            run(src, "git", "config", "core.sharedRepository", "group")
        else:
            registry.mkdir()
            registry.chmod(0o2770)
        before = run(src, "git", "worktree", "list", "--porcelain")
        refs = run(src, "git", "show-ref")
        dest = folder / "new"
        p = subprocess.run([binary, "add", dest, "--linked", "--branch", "new", "--zstd"],
                           cwd=src, env=ENV, capture_output=True, text=True, timeout=30)
        require(p.returncode == 1 and "--zstd" in p.stderr and not dest.exists(), f"{kind}: {p}")
        require(run(src, "git", "worktree", "list", "--porcelain") == before
                and run(src, "git", "show-ref") == refs, f"{kind}: registered before refusal")


def test(binary, root):
    require(run(root, "stat", "-f", "-c", "%T", ".") == "btrfs" and prop(root) is None,
            "set TMPDIR to uncompressed Btrfs")
    ENV["XDG_CONFIG_HOME"] = str(root / "isolated-config")
    shared_admin(binary, root)
    src = seed(root, [(f"data/{i:03}.bin", i, 16384) for i in range(128)])
    require(4096 <= (src / ".git/index").stat().st_size <= 24576, "seed is not pipeline-eligible")
    plain = root / "plain sibling"
    run(src, binary, "add", plain, "--linked")
    initial = digest((src / "data/000.bin").read_bytes())
    first = run(src, "git", "rev-parse", "HEAD")

    def exercise(name, *args, shared=False):
        tree = root / name
        run(src, binary, "add", tree, "--zstd", *args)
        private = state(tree)
        require(run(tree, "git", "rev-parse", "HEAD") == run(src, "git", "rev-parse", "HEAD")
                and not run(tree, "git", "status", "--porcelain"), f"{name}: wrong HEAD or dirty")
        for p in (tree, tree / "data", tree / "data/000.bin", private):
            require(prop(p) == b"zstd", f"missing policy: {p}")
        for p in (root, src, src / ".git", src / ".git/worktrees", private.parent, tree / ".git", plain):
            require(prop(p) is None, f"policy leaked: {p}")
        for i in (0, 1, 64, 127):
            original, dest = src / f"data/{i:03}.bin", tree / f"data/{i:03}.bin"
            require(dest.read_bytes() == original.read_bytes(), f"contents differ: {dest}")
            if shared:
                check_shared(original, dest)
        run(tree, binary, "run", "--", sys.executable, "-B", "-c", WRITE)
        out = private / "build"
        require(all(prop(p) == b"zstd" for p in (out, out / "nested", out / "nested/cache")),
                f"{name}: ordinary run did not inherit zstd")
        status = run(tree, binary, "status")
        require("Checkout compression: zstd" in status and "Build compression: zstd" in status, status)
        target = tree / "data/000.bin"
        with target.open("r+b") as stream:
            stream.seek(4096)
            stream.write(payload(f"edit-{name}", 4096))
        new = tree / "data/new.txt"
        new.write_bytes(b"new\n")
        require(prop(target) == prop(new) == b"zstd", f"{name}: missing edit policy")
        require(run(tree, "git", "status", "--porcelain").splitlines() == ["M data/000.bin", "?? data/new.txt"],
                f"{name}: wrong git status after edits")
        return tree

    exercise("linked-detached", "--linked", shared=True)
    exercise("standalone", shared=True)
    exercise("linked-copy", "--linked", "--copy")
    branch = exercise("linked-branch", "--linked", "--branch", "zstd-branch")
    require(run(branch, "git", "branch", "--show-current") == "zstd-branch", "wrong branch")
    cone = exercise("sparse-cone", "--only", "data")
    require(not (cone / "src/00.txt").exists(), "populated outside cone")
    sparse = src / "data/sparse.bin"
    with sparse.open("wb") as stream:
        stream.write(payload("sparse-head", 4096))
        stream.seek(1024**2)
        stream.write(payload("sparse-tail", 4096))
        os.fsync(stream.fileno())
    (src / "data/link.bin").symlink_to("000.bin")
    run(src, "git", "add", "data/sparse.bin", "data/link.bin")
    run(src, "git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "sparse")
    tree = exercise("link-and-sparse", "--linked")
    link, copy = tree / "data/link.bin", tree / "data/sparse.bin"
    require(link.is_symlink() and os.readlink(link) == "000.bin"
            and "btrfs.compression" not in os.listxattr(link, follow_symlinks=False), "symlink changed")
    require(copy.read_bytes() == sparse.read_bytes() and prop(copy) == b"zstd", "sparse contents changed")
    require(all(f.stat().st_blocks * 512 < f.stat().st_size // 4 for f in (sparse, copy)), "lost holes")
    refusals(binary, root, src, plain)
    require(run(plain, "git", "rev-parse", "HEAD") == first, "plain sibling moved")
    for check in (src, plain):
        file = check / "data/000.bin"
        require(prop(check) is prop(file) is None and digest(file.read_bytes()) == initial
                and not run(check, "git", "status", "--porcelain"), f"unexpected modification: {check}")


if __name__ == "__main__":
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-checkout-zstd-")).resolve()
    print("Retained fixture:", scratch)
    test(Path(sys.argv[1]).resolve(strict=True), scratch)
    print("ok: add --zstd scope, COW sharing, inheritance, symlink/sparse and refusals")
