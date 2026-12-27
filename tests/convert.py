#!/usr/bin/env python3
"""Black-box integration tests for `bloodtrees convert` in disposable Git fixtures."""
import os, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

POSIX = os.name == "posix"
ENV = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_") and k != "BLOODTREES_OUT"}
ENV.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
           GIT_AUTHOR_NAME="Convert Tests", GIT_AUTHOR_EMAIL="convert@example.invalid",
           GIT_COMMITTER_NAME="Convert Tests", GIT_COMMITTER_EMAIL="convert@example.invalid")
BINARY = None
def put(root, rel, data, executable=False):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if executable: path.chmod(0o755)
def snapshot(root):
    files = {}
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if rel.parts[0] in {".git", "ignored.txt", "ignored_dir", "local.secret"}: continue
        if path.is_symlink(): files[rel.as_posix()] = ("link", os.readlink(path))
        elif path.is_file(): files[rel.as_posix()] = ("file", bool(path.stat().st_mode & 0o111) if POSIX else False, path.read_bytes())
    return files
def gitp(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], env=ENV, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=60)
def git(repo, *args):
    p = gitp(repo, *args)
    assert p.returncode == 0, f"git {' '.join(args)} failed: {p.stderr}"
    return p.stdout.rstrip("\n")
def bt(cwd, *args):
    return subprocess.run([str(BINARY), *args], cwd=str(cwd), env=ENV, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=60)
def state(repo):
    return (git(repo, "rev-parse", "HEAD"), git(repo, "write-tree"),
            git(repo, "status", "--porcelain=v1", "--untracked-files=all"), snapshot(repo))
def common_dir(repo):
    path = Path(git(repo, "rev-parse", "--git-common-dir"))
    return (repo / path if not path.is_absolute() else path).resolve()
def worktrees(repo):
    lines = git(repo, "worktree", "list", "--porcelain").splitlines()
    return {Path(line[9:]).resolve() for line in lines if line.startswith("worktree ")}
def check(proc, success=True):
    assert (proc.returncode == 0) == success, f"exit {proc.returncode}\n{proc.stderr or proc.stdout}"
def make_fixture(root):
    primary, linked = root / "primary repo", root / "linked tree"
    primary.mkdir(); git(primary, "init", "-q", "-b", "main")
    cfg = {"user.name": "Convert Tests", "user.email": "convert@example.invalid",
           "commit.gpgsign": "false", "core.autocrlf": "false",
           "core.filemode": "true" if POSIX else "false", "core.symlinks": "true" if POSIX else "false"}
    for key, value in cfg.items(): git(primary, "config", "--local", key, value)
    base = {"tracked.txt": b"base tracked\n", "will-delete.txt": b"staged delete base\n",
            "unstaged-delete.txt": b"unstaged delete base\n", "dir with spaces/file name.txt": b"base spaced\n",
            "bin.dat": bytes(range(256)) + b"\x00\x01\xff", ".gitignore": b"ignored.txt\nignored_dir/\n"}
    for rel, data in base.items(): put(primary, rel, data)
    if POSIX:
        put(primary, "bin/run.sh", b"#!/bin/sh\necho base\n", True)
        os.symlink("tracked.txt", primary / "link")
    git(primary, "add", "--all"); git(primary, "commit", "-q", "-m", "base")
    git(primary, "worktree", "add", "-q", "-b", "linked", str(linked), "HEAD")
    assert (linked / ".git").is_file()
    put(primary, ".git/info/exclude", b"/local.secret\n")
    put(linked, "local.secret", b"local rules only\n")
    dirty = {"tracked.txt": b"unstaged dirty\n", "dir with spaces/file name.txt": b"staged spaced\n",
             "staged-new.txt": b"staged new\n", "bin.dat": bytes(range(255, -1, -1)) + b"\x00\xfe",
             "untracked with spaces.txt": b"untracked spaces\n", "untracked.bin": b"\x00\x01\xfe\xff" * 16,
             "ignored.txt": b"ignore me\n", "ignored_dir/cache.bin": b"ignored cache\n"}
    for rel, data in dirty.items(): put(linked, rel, data)
    (linked / "will-delete.txt").unlink(); (linked / "unstaged-delete.txt").unlink()
    git(linked, "add", "-A", "--", "will-delete.txt", "dir with spaces/file name.txt", "staged-new.txt", "bin.dat")
    put(linked, "bin.dat", b"partly staged binary\0" + bytes(range(255, -1, -1)))
    if POSIX:
        put(linked, "run untracked.sh", b"#!/bin/sh\necho untracked\n", True)
        put(linked, "private/key", b"private\n" * 1024)
        (linked / "private").chmod(0o700)
        (linked / "private/key").chmod(0o600)
        (linked / "local.secret").chmod(0o600)
        (linked / "run untracked.sh").chmod(0o700)
        os.symlink("tracked.txt", linked / "untracked-link")
    staged = git(linked, "diff", "--cached", "--name-status")
    assert "D\twill-delete.txt" in staged and "A\tstaged-new.txt" in staged, staged
    status = git(linked, "status", "--porcelain=v1", "--untracked-files=all")
    assert " M tracked.txt" in status and " D unstaged-delete.txt" in status and "?? untracked.bin" in status, status
    return primary, linked
def private_modes(repo):
    if POSIX:
        for rel, mode in [("private", 0o700), ("private/key", 0o600), ("run untracked.sh", 0o700)]:
            actual = (repo / rel).stat().st_mode & 0o777
            assert actual == mode, (rel, oct(actual), oct(mode))
def run(primary, linked, root):
    src, initial_worktrees = state(linked), worktrees(primary)
    preview = root / "standalone preview"
    check(bt(linked, "convert", "--to", "standalone", str(preview)))
    assert not preview.exists() and state(linked) == src and worktrees(primary) == initial_worktrees
    existing = root / "existing standalone"
    existing.mkdir(); put(existing, "keep.txt", b"keep me\n")
    check(bt(linked, "convert", "--to", "standalone", str(existing), "--apply"), False)
    assert list(existing.iterdir()) == [existing / "keep.txt"] and (existing / "keep.txt").read_bytes() == b"keep me\n"
    assert state(linked) == src
    standalone = root / "standalone tree"
    check(bt(linked, "convert", "--to", "standalone", str(standalone), "--apply"))
    assert (standalone / ".git").is_dir() and not (standalone / ".git").is_symlink()
    assert common_dir(standalone) == (standalone / ".git").resolve()
    assert standalone.resolve() not in worktrees(primary) and state(standalone) == src
    assert not (standalone / "ignored.txt").exists() and not (standalone / "ignored_dir").exists()
    assert not (standalone / "local.secret").exists()
    private_modes(standalone)
    full = root / "including ignored"
    check(bt(linked, "convert", "--to", "standalone", str(full), "--include-ignored", "--apply"))
    assert (full / "ignored.txt").read_bytes() == (linked / "ignored.txt").read_bytes()
    assert (full / "local.secret").read_bytes() == (linked / "local.secret").read_bytes()
    assert git(full, "check-ignore", "local.secret") == "local.secret"
    assert state(full) == src
    if POSIX: assert (full / "local.secret").stat().st_mode & 0o777 == 0o600
    included = root / "linked including ignored"
    check(bt(full, "convert", "--to", "worktree", str(included), "--repo", str(primary),
             "--detach", "--include-ignored", "--apply"))
    assert state(included) == src and git(included, "check-ignore", "local.secret") == "local.secret"
    assert (included / "local.secret").read_bytes() == (linked / "local.secret").read_bytes()
    put(full, ".git/info/exclude", b"/local.secret\n/other.secret\n")
    put(full, "other.secret", b"not ignored by primary\n")
    mismatch = root / "different exclusions"
    refused = bt(full, "convert", "--to", "worktree", str(mismatch), "--repo", str(primary),
                 "--detach", "--include-ignored", "--apply")
    check(refused, False)
    assert not mismatch.exists() and worktrees(primary) == initial_worktrees | {included}
    assert (primary / ".git/info/exclude").read_bytes() == b"/local.secret\n"
    put(standalone, "after-convert.txt", b"new commit from standalone\n")
    git(standalone, "add", "--", "after-convert.txt")
    git(standalone, "-c", "user.name=Convert Tests", "-c", "user.email=convert@example.invalid",
        "-c", "commit.gpgsign=false", "commit", "-q", "-m", "standalone commit")
    assert git(standalone, "rev-parse", "HEAD") != src[0] and git(standalone, "rev-parse", "HEAD^") == src[0]
    put(standalone, "standalone-staged.txt", b"staged for worktree\n")
    git(standalone, "add", "--", "standalone-staged.txt")
    put(standalone, "tracked.txt", b"standalone unstaged edit\n")
    put(standalone, "standalone dirty.bin", b"\x00\xff dirty data\x00")
    staged = state(standalone)
    wt_preview, before = root / "worktree preview", worktrees(primary)
    check(bt(standalone, "convert", "--to", "worktree", str(wt_preview), "--repo", str(primary), "--branch", "fresh"))
    assert not wt_preview.exists() and worktrees(primary) == before
    assert gitp(primary, "show-ref", "--verify", "--quiet", "refs/heads/fresh").returncode != 0
    occupied, main = root / "occupied branch", git(primary, "rev-parse", "main")
    check(bt(standalone, "convert", "--to", "worktree", str(occupied), "--repo", str(primary), "--branch", "main", "--apply"), False)
    assert not occupied.exists() and worktrees(primary) == before
    assert git(primary, "rev-parse", "main") == main and state(standalone) == staged
    existing_wt = root / "existing worktree"
    existing_wt.mkdir(); put(existing_wt, "keep.txt", b"keep wt\n")
    check(bt(standalone, "convert", "--to", "worktree", str(existing_wt), "--repo", str(primary), "--branch", "fresh", "--apply"), False)
    assert list(existing_wt.iterdir()) == [existing_wt / "keep.txt"] and (existing_wt / "keep.txt").read_bytes() == b"keep wt\n"
    assert gitp(primary, "show-ref", "--verify", "--quiet", "refs/heads/fresh").returncode != 0
    assert state(standalone) == staged and worktrees(primary) == before
    converted = root / "converted worktree"
    check(bt(standalone, "convert", "--to", "worktree", str(converted), "--repo", str(primary), "--branch", "fresh", "--apply"))
    assert common_dir(converted) == (primary / ".git").resolve() and converted.resolve() in worktrees(primary)
    assert git(primary, "rev-parse", "refs/heads/fresh^{commit}") == staged[0]
    assert git(converted, "symbolic-ref", "--short", "HEAD") == "fresh" and state(converted) == staged
    private_modes(converted)
    assert git(primary, "status", "--porcelain=v1", "--untracked-files=all") == ""

    # Shared write-tree input, shared worktree registry, different callers.
    before = worktrees(primary)
    def another(i):
        target = root / f"parallel {i}"
        caller = primary if i % 2 else linked
        if i < 4:
            check(bt(standalone, "convert", "--to", "worktree", str(target),
                     "--repo", str(caller), "--detach", "--apply"))
            assert state(target) == staged
        else:
            check(bt(caller, "add", str(target), "--linked"))
            assert git(target, "rev-parse", "HEAD") == git(caller, "rev-parse", "HEAD")
            assert not git(target, "status", "--porcelain")
        assert common_dir(target) == common_dir(primary)
        return target
    with ThreadPoolExecutor(8) as workers:
        added = set(workers.map(another, range(8)))
    assert worktrees(primary) == before | added
    assert state(standalone) == staged and state(linked) == src
    if sys.platform.startswith("linux"):
        import fcntl
        with (primary / ".git/bloodtrees-register").open("r+b") as guard:
            fcntl.flock(guard, fcntl.LOCK_EX)
            copy = root / "independent while registering"
            check(bt(primary, "convert", "--to", "standalone", str(copy), "--apply"))
            assert state(copy) == state(primary)
        assert (primary / ".git/bloodtrees-stage").stat().st_size == 0
    print("convert integration tests passed")
def main():
    global BINARY
    BINARY = Path(sys.argv[1] if len(sys.argv) > 1 else "./bloodtrees").resolve()
    assert BINARY.is_file(), f"binary not found: {BINARY}"
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-convert-")).resolve()
    # Git still reads $XDG_CONFIG_HOME/git/ignore with GIT_CONFIG_GLOBAL disabled.
    ENV["XDG_CONFIG_HOME"] = str(root / "isolated-config")
    print("Retained fixture:", root)
    primary, linked = make_fixture(root)
    run(primary, linked, root)
if __name__ == "__main__":
    main()
