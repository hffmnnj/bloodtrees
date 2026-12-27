#!/usr/bin/env python3
"""Verify Git index v4 and sparse directories without depending on file cloning."""
from __future__ import annotations

import hashlib
import os
import shutil
import struct
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from compat import ENV, git, ok, run, show, text  # noqa: E402

ENV.update(GIT_OPTIONAL_LOCKS="0")  # status/diff checks must not refresh the source index
ENV.pop("GIT_INDEX_VERSION", None)  # the flag, not the ambient environment, requests v4

FILES = {
    "root.txt": b"root",
    "alpha/one.txt": b"alpha one",
    "alpha/deep/two.txt": b"deep two",
    "alpha/deep/nested/three.txt": b"nested three",
    "docs/guide.txt": b"docs guide",
    "other/three.txt": b"other three",
    "lib/top.txt": b"lib top",
    "lib/deep/more.txt": b"lib more",
}
# Cone 'alpha/deep' also keeps root files and files in the ancestor directory.
SELECTED = {"root.txt", "alpha/one.txt", "alpha/deep/two.txt", "alpha/deep/nested/three.txt"}
ABSENT = set(FILES) - SELECTED
SPARSE_DIRS = {"docs/", "lib/", "other/"}


def put(root: Path, rel: str, data: bytes) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def index_version(dest: Path) -> int:
    admin = Path(text(git(dest, "rev-parse", "--absolute-git-dir")))
    data = (admin / "index").read_bytes()
    assert data[:4] == b"DIRC", dest
    return struct.unpack(">I", data[4:8])[0]


def disk_files(dest: Path) -> set[str]:
    return {p.relative_to(dest).as_posix() for p in dest.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(dest).parts}


def expect_files(dest: Path, expected: dict[str, bytes]) -> None:
    for rel, data in expected.items():
        assert (dest / rel).read_bytes() == data, (dest, rel)


def assert_clean(dest: Path, head: str, version: int | None = None) -> None:
    assert text(git(dest, "rev-parse", "HEAD")) == head, dest
    assert git(dest, "status", "--porcelain") == b"", dest
    git(dest, "diff", "--cached", "--quiet", "--no-ext-diff", "HEAD", "--")
    if version is not None:
        actual = index_version(dest)
        assert actual == version, (dest, actual)


def assert_full(dest: Path, head: str, version: int) -> None:
    assert disk_files(dest) == set(FILES), dest
    expect_files(dest, FILES)
    assert_clean(dest, head, version)


def sparse_state(dest: Path) -> tuple[dict[str, str], dict[str, str]]:
    tags: dict[str, str] = {}
    modes: dict[str, str] = {}
    for row in git(dest, "ls-files", "--sparse", "-stz").decode().split("\0"):
        if row:
            meta, path = row.split("\t", 1)
            tags[path], modes[path] = meta.split()[:2]
    return tags, modes


def assert_sparse_index(dest: Path, head: str) -> None:
    tags, modes = sparse_state(dest)
    assert {p for p, t in tags.items() if t == "H"} == SELECTED, (dest, tags)
    assert {p for p, t in tags.items() if t == "S"} == SPARSE_DIRS, (dest, tags)
    assert {p for p, m in modes.items() if m == "040000"} == SPARSE_DIRS, (dest, modes)
    assert disk_files(dest) == SELECTED, dest
    for rel in ABSENT:
        assert not os.path.lexists(dest / rel), (dest, rel)
    expect_files(dest, {rel: FILES[rel] for rel in SELECTED})
    assert_clean(dest, head, 4)


def source_snapshot(repo: Path) -> tuple:
    return (
        hashlib.sha256((repo / ".git" / "index").read_bytes()).digest(),
        git(repo, "status", "--porcelain"),
        git(repo, "diff", "--cached"),
        git(repo, "diff"),
        git(repo, "ls-files", "-s"),
        (repo / "root.txt").read_bytes(),
        (repo / "alpha/one.txt").read_bytes(),
        (repo / "untracked.txt").read_bytes(),
    )


def make_source(parent: Path, label: str, *, sha256: bool = False) -> tuple[Path, str]:
    repo = parent / label
    repo.mkdir()
    args = ["init", "-q", "-b", "main"]
    if sha256:
        args.append("--object-format=sha256")
    git(repo, *args)
    for rel, data in FILES.items():
        put(repo, rel, data)
    git(repo, "add", "--all")
    git(repo, "commit", "-q", "-m", "init")
    return repo, text(git(repo, "rev-parse", "HEAD"))


def inherited(parent: Path, binary: str) -> None:
    # No --only override: the new tree must honor the patterns Git copied.
    # Run from the primary and from a sibling with a different selection.
    source, head = make_source(parent, "sparse-source")
    git(source, "sparse-checkout", "set", "--cone", "--sparse-index", "--", "alpha/deep")
    git(source, "worktree", "add", "-q", "--detach", str(parent / "sparse-peer"), "HEAD")
    peer = parent / "sparse-peer"
    git(peer, "sparse-checkout", "set", "--cone", "--no-sparse-index", "--", "lib")
    patterns = parent / "sparse-patterns"
    git(peer, "worktree", "add", "-q", "--detach", str(patterns), "HEAD")
    git(patterns, "sparse-checkout", "set", "--no-cone", "--", "/docs/", "/root.txt")
    for i, caller in enumerate((source, peer, patterns)):
        original = disk_files(caller)
        reference = parent / f"native-{i}"
        git(caller, "worktree", "add", "-q", "--detach", str(reference), "HEAD")
        selected = disk_files(reference)
        assert selected == original and selected < set(FILES)
        for j, flags in enumerate(([], ["--compact-index"], ["--copy"], ["--copy", "--compact-index"])):
            tree = parent / f"inherited-{i}-{j}"
            ok([binary, "add", str(tree), "--linked", *flags], caller)
            assert disk_files(tree) == selected, (tree, disk_files(tree), selected)
            assert git(tree, "ls-files", "-t") == git(reference, "ls-files", "-t")
            assert_clean(tree, head)
        assert disk_files(caller) == original
    override = parent / "override"
    ok([binary, "add", str(override), "--linked", "--only", "alpha/deep", "--compact-index"], peer)
    assert_sparse_index(override, head)
    assert disk_files(peer) == {"root.txt", "lib/top.txt", "lib/deep/more.txt"}
    # Expand beyond a sparse-index caller's selection without requesting v4.
    ordinary = parent / "override-ordinary"
    ok([binary, "add", str(ordinary), "--linked", "--only", "lib"], source)
    assert disk_files(ordinary) == disk_files(peer) and disk_files(source) == SELECTED
    assert_clean(ordinary, head)


def concurrent_writes(parent: Path, binary: str) -> None:
    # Git must not remove an editor's file when it reapplies sparse rules,
    # or overwrite a concurrent edit while filling a missing path.
    repo, _ = make_source(parent, "concurrent")
    git(repo, "sparse-checkout", "set", "--cone", "--no-sparse-index", "--", "alpha/deep")
    (repo / "alpha/one.txt").write_bytes(b"different from HEAD")
    shim = parent / "tools/git"
    put(parent, "tools/git", b"""#!/bin/sh
set -eu
case " $* " in
  *" read-tree "*) step=index ;;
  *" sparse-checkout reapply "*) step=selection ;;
  *" ls-files "*) step=listing ;;
  *) exec "$REAL_GIT" "$@" ;;
esac
if [ "$step" != "$STEP" ]; then exec "$REAL_GIT" "$@"; fi
"$REAL_GIT" "$@"
mkdir -p "$DEST/$(dirname "$REL")"
printf mine > "$DEST/$REL"
if [ "$step" = index ]; then "$REAL_GIT" -C "$DEST" add --sparse -- "$REL"; fi
""")
    shim.chmod(0o755)
    original = ENV.copy()
    ENV.update(REAL_GIT=shutil.which("git"), PATH=f"{shim.parent}:{ENV['PATH']}")
    try:
        for step, rel, opts in (
            ("index", "docs/guide.txt", ["--compact-index", "--only", "alpha/deep"]),
            ("selection", "root.txt", ["--copy"]),
            ("listing", "alpha/one.txt", []),
        ):
            dest = parent / f"late-{step}"
            ENV.update(DEST=str(dest), REL=rel, STEP=step)
            proc = run([binary, "add", str(dest), "--linked", *opts], repo)
            assert proc.returncode != 0 and (dest / rel).read_bytes() == b"mine", show(proc)
            if step == "index":
                assert git(dest, "show", f":{rel}") == b"mine"
    finally:
        ENV.clear()
        ENV.update(original)
    assert (repo / "alpha/one.txt").read_bytes() == b"different from HEAD"


def main(argv: list[str]) -> int:
    if not __debug__:
        sys.exit("Run without -O; this test uses assertions.")
    if len(argv) != 2 or not Path(argv[1]).is_file() or shutil.which("git") is None:
        print("usage: python3 -B tests/compact_index.py ./bloodtrees", file=sys.stderr)
        return 2
    binary = str(Path(argv[1]).absolute())
    def bt(cwd, *args):
        ok([binary, *args], cwd)

    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-compact-index-")).resolve()
    print("Retained fixture:", scratch)

    source, head = make_source(scratch, "source")
    put(source, "root.txt", b"dirty root")          # unstaged edit
    put(source, "alpha/one.txt", b"staged alpha")   # staged edit
    git(source, "add", "alpha/one.txt")
    put(source, "untracked.txt", b"untracked source")
    before = source_snapshot(source)

    # No flag: honor the default of the installed Git, linked and independent.
    default = index_version(source)
    for label, version, flags in (
        ("default-linked", default, ["--linked"]),
        ("default-independent", default, []),
        ("compact-linked", 4, ["--linked", "--compact-index"]),
        ("compact-independent", 4, ["--compact-index"]),
        ("compact-copy", 4, ["--copy", "--compact-index"]),
    ):
        dest = scratch / label
        bt(source, "add", str(dest), "HEAD", *flags)
        assert (dest / ".git").is_file() == ("--linked" in flags)
        assert_full(dest, head, version)
        assert run(["git", "config", "--local", "--get", "index.version"], dest).returncode == 1

    sha_source, sha_head = make_source(scratch, "sha256-source", sha256=True)
    assert text(git(sha_source, "config", "--get", "extensions.objectformat")) == "sha256"
    compact_sha = scratch / "compact-sha256"
    bt(sha_source, "add", "--compact-index", str(compact_sha), "--linked")
    assert_full(compact_sha, sha_head, 4)

    # Ordinary --only sparse checkout: same selected files, no collapsed dirs.
    ordinary = scratch / "sparse-ordinary"
    bt(source, "add", str(ordinary), "--linked", "--only", "alpha/deep")
    tags, modes = sparse_state(ordinary)
    assert {p for p, t in tags.items() if t == "H"} == SELECTED, tags
    assert {p for p, t in tags.items() if t == "S"} == ABSENT, tags
    assert "040000" not in modes.values(), modes
    assert disk_files(ordinary) == SELECTED
    expect_files(ordinary, {rel: FILES[rel] for rel in SELECTED})
    assert index_version(ordinary) != 4
    assert_clean(ordinary, head)

    # --compact-index with --only: same selection, actual sparse-index entries.
    sparse_linked = scratch / "sparse-compact-linked"
    bt(source, "add", str(sparse_linked), "--linked", "--only", "alpha/deep", "--compact-index")
    assert_sparse_index(sparse_linked, head)
    sparse_copy = scratch / "sparse-compact-copy"
    bt(source, "add", str(sparse_copy), "--only", "alpha/deep", "--copy", "--compact-index")
    assert_sparse_index(sparse_copy, head)

    # Expansion materializes newly selected cones; edits stay in the destination.
    git(sparse_linked, "sparse-checkout", "add", "other", "lib")
    expanded = SELECTED | {"other/three.txt", "lib/top.txt", "lib/deep/more.txt"}
    assert disk_files(sparse_linked) == expanded
    expect_files(sparse_linked, {rel: FILES[rel] for rel in expanded})
    tags, _modes = sparse_state(sparse_linked)
    assert {p for p, t in tags.items() if t == "S"} == {"docs/"}, tags
    assert git(sparse_linked, "status", "--porcelain") == b""
    put(sparse_linked, "other/three.txt", b"edited in destination")
    put(sparse_linked, "root.txt", b"edited in destination")
    assert (source / "other/three.txt").read_bytes() == FILES["other/three.txt"]
    assert (source / "root.txt").read_bytes() == b"dirty root"
    status = text(git(sparse_linked, "status", "--porcelain"))
    assert "other/three.txt" in status and "root.txt" in status, status
    assert not os.path.lexists(sparse_linked / "docs/guide.txt")

    # Invalid and duplicate forms fail without creating a destination.
    for dest, args in (
        (scratch / "bad-duplicate", ["add", str(scratch / "bad-duplicate"),
                                     "--compact-index", "--compact-index"]),
        (scratch / "bad-value", ["add", str(scratch / "bad-value"), "--compact-index=4"]),
    ):
        proc = run([binary, *args], source)
        assert proc.returncode != 0, (args, show(proc))
        assert not os.path.lexists(dest), dest
    proc = run([binary, "add", "--compact-index"], source)
    assert proc.returncode != 0, show(proc)

    dest = scratch / "conflicting-env"
    ENV["GIT_INDEX_VERSION"] = "2"
    proc = run([binary, "add", str(dest), "--compact-index"], source)
    ENV.pop("GIT_INDEX_VERSION")
    assert proc.returncode != 0 and not dest.exists(), show(proc)

    # Git cannot check that an argument names a file until it has an index.
    dest = scratch / "not-a-directory"
    proc = run([binary, "add", str(dest), "--linked", "--compact-index", "--only", "docs/guide.txt"], source)
    assert proc.returncode != 0 and not disk_files(dest), show(proc)

    assert source_snapshot(source) == before, "source worktree, staged edits or index changed"
    inherited(scratch, binary)
    split, split_head = make_source(scratch, "split")
    git(split, "config", "core.splitIndex", "true")
    dest = scratch / "incompatible"
    proc = run([binary, "add", str(dest), "--linked", "--only", "alpha", "--compact-index"], split)
    assert proc.returncode != 0 and not dest.exists() and b"splitIndex" in proc.stderr, show(proc)
    # An independent clone ignores the source's local setting, unlike a global setting.
    standalone = scratch / "split-not-inherited"
    bt(split, "add", str(standalone), "--only", "alpha/deep", "--compact-index")
    assert_sparse_index(standalone, split_head)
    config = scratch / "split-global"
    config.write_text("[core]\n  splitIndex = true\n")
    old = ENV["GIT_CONFIG_GLOBAL"]
    ENV["GIT_CONFIG_GLOBAL"] = str(config)
    try:
        for i, (where, flags) in enumerate(((source, ["--only", "alpha"]), (sparse_linked, ["--linked"]))):
            dest = scratch / f"global-split-{i}"
            proc = run([binary, "add", str(dest), "--compact-index", *flags], where)
            assert proc.returncode != 0 and not dest.exists() and b"splitIndex" in proc.stderr, show(proc)
        full = scratch / "global-full"
        bt(source, "add", str(full), "--compact-index")
        assert_full(full, head, 4)
    finally:
        ENV["GIT_CONFIG_GLOBAL"] = old
    if os.name == "posix":
        concurrent_writes(scratch, binary)
    print("ok: Git defaults, v4, sparse expansion and inheritance, split-index guards and SHA-256")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
