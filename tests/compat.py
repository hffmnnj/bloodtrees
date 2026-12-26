#!/usr/bin/env python3
"""Black-box worktree compat: bloodtrees pass-through must match Git.
Usage: python3 tests/compat.py ./bloodtrees  (oracles: Git bytes/state only)
"""
from __future__ import annotations
import os, shutil, subprocess, sys, tempfile
from pathlib import Path

GIT = shutil.which("git") or "git"
DROP = ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_SHALLOW_FILE",
        "GIT_QUARANTINE_PATH", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS")

def make_env() -> dict[str, str]:
    env = dict(os.environ)
    for key in list(env):
        if key in DROP or key.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")):
            env.pop(key, None)
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0", LC_ALL="C",
               GIT_AUTHOR_NAME="Compat Test", GIT_AUTHOR_EMAIL="compat@example.invalid", GIT_COMMITTER_NAME="Compat Test", GIT_COMMITTER_EMAIL="compat@example.invalid")
    return env

ENV = make_env()

def run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(cmd, cwd=str(cwd), env=ENV, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=60)

def show(p: subprocess.CompletedProcess[bytes]) -> str:
    return f"exit={p.returncode} stdout={p.stdout!r} stderr={p.stderr!r}"

def ok(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[bytes]:
    p = run(cmd, cwd)
    assert p.returncode == 0, f"{cmd} failed: {show(p)}"
    return p

def git(cwd: Path, *args: str) -> bytes:
    return ok([GIT, "-C", str(cwd), *args], cwd).stdout

def text(data: bytes) -> str:
    return data.decode("utf-8", "replace").strip()

def assert_checkout(path: Path, oid: str, branch: str | None) -> None:
    assert text(git(path, "rev-parse", "HEAD")) == oid, path
    assert text(git(path, "status", "--porcelain")) == "", path
    sym = run([GIT, "-C", str(path), "symbolic-ref", "-q", "HEAD"], path)
    assert sym.returncode != 0 if branch is None else sym.returncode == 0 and text(sym.stdout) == f"refs/heads/{branch}", (path, show(sym))
    assert (path / "file.txt").read_bytes() == b"content\n", path

def checks(bt: Path, scratch: Path) -> None:
    repo = scratch / "repo with spaces"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "file.txt").write_bytes(b"content\n")
    git(repo, "add", "--", "file.txt"); git(repo, "commit", "-q", "-m", "init")
    oid = text(git(repo, "rev-parse", "HEAD"))
    variants = [([str(bt), "worktree"], repo), ([str(bt), "wt"], repo), ([str(bt), "git", "-C", str(repo), "worktree"], scratch)]
    git_base = [GIT, "-C", str(repo), "worktree"]
    def same(prefix: list[str], cwd: Path, *args: str) -> None:
        want, got = run(git_base + list(args), scratch), run([*prefix, *args], cwd)
        assert (got.returncode, got.stdout, got.stderr) == (want.returncode, want.stdout, want.stderr), \
            f"{prefix} {args} != git\n got {show(got)}\nwant {show(want)}"
    def list_same() -> None:
        for prefix, cwd in variants:
            same(prefix, cwd, "list", "--porcelain", "-z")
        direct = subprocess.run([bt, "list", "--porcelain", "-z"], cwd=repo, capture_output=True,
                                env=dict(ENV, BLOODTREES_MODE="worktree"), timeout=60)
        assert direct.returncode == 0 and direct.stdout == git(repo, "worktree", "list", "--porcelain", "-z")
    list_same()
    for prefix, cwd in variants:  # failure: usage/exit must match Git byte-for-byte
        same(prefix, cwd, "list", "--bogus-compat")
    feature, detached, empty = scratch / "feature wt", scratch / "detached wt", scratch / "empty wt"
    ok([str(bt), "worktree", "add", "-b", "compat-feature", str(feature)], repo)
    assert_checkout(feature, oid, "compat-feature")
    assert text(git(repo, "rev-parse", "refs/heads/compat-feature")) == oid and text(git(repo, "symbolic-ref", "HEAD")) == "refs/heads/main"
    ok([str(bt), "wt", "add", "--detach", str(detached), "HEAD"], repo)
    assert_checkout(detached, oid, None)
    ok([str(bt), "git", "-C", str(repo), "worktree", "add", "--no-checkout", "-b", "compat-empty", str(empty)], scratch)
    assert {p.name for p in empty.iterdir()} == {".git"} and not (empty / "file.txt").exists()
    assert text(git(empty, "symbolic-ref", "HEAD")) == "refs/heads/compat-empty" and text(git(empty, "rev-parse", "HEAD")) == oid
    ok([str(bt), "worktree", "lock", "--reason", "compat lock reason", str(feature)], repo)
    assert b"locked compat lock reason" in git(repo, "worktree", "list", "--porcelain")
    list_same()  # locked entry in -z output must still match Git exactly
    ok([str(bt), "wt", "unlock", str(feature)], repo)
    assert b"locked" not in git(repo, "worktree", "list", "--porcelain")
    moved = scratch / "moved wt"
    ok([str(bt), "git", "-C", str(repo), "worktree", "move", str(feature), str(moved)], scratch)
    assert not feature.exists()
    assert_checkout(moved, oid, "compat-feature")
    repaired = scratch / "repaired wt"  # hand-move: admin gitdir still points at the old path
    shutil.move(str(detached), str(repaired))
    assert b"repair:" in ok([str(bt), "worktree", "repair", str(repaired)], repo).stderr
    assert_checkout(repaired, oid, None)
    assert repaired.as_posix() in text(git(repo, "worktree", "list", "--porcelain"))
    stale = scratch / "stale"
    git(repo, "worktree", "add", "--detach", str(stale))
    stale.rename(scratch / "unregistered")
    assert b"stale" in ok([str(bt), "worktree", "prune", "--dry-run", "-v"], repo).stderr
    listed = git(repo, "worktree", "list", "--porcelain")
    assert stale.as_posix().encode() in listed and b"prunable" in listed  # dry-run kept it
    ok([str(bt), "worktree", "prune"], repo)
    assert stale.as_posix().encode() not in git(repo, "worktree", "list", "--porcelain")
    # Both clients see the same clean worktrees. Leave --no-checkout alone.
    git(repo, "worktree", "remove", str(moved))
    ok([str(bt), "worktree", "remove", str(repaired)], repo)
    assert not moved.exists() and not repaired.exists()
    assert all(text(git(repo, "rev-parse", f"refs/heads/{b}")) == oid for b in ("compat-feature", "compat-empty"))
    assert text(git(repo, "status", "--porcelain")) == ""
    list_same()

    # Clone-first linked mode must use the same registry, preserve the
    # primary's dirty bytes, and isolate managed builds per admin directory.
    fast = scratch / "clone first"
    (repo / "file.txt").write_bytes(b"private edits\n")
    ok([str(bt), "add", str(fast), "--linked", "--branch", "clone-first"], repo)
    assert_checkout(fast, oid, "clone-first")
    assert (fast / ".git").is_file() and (repo / "file.txt").read_bytes() == b"private edits\n"
    (fast / "file.txt").write_bytes(b"unsaved checkout edits\n")
    same([str(bt), "wt"], repo, "remove", str(fast))
    assert (fast / "file.txt").read_bytes() == b"unsaved checkout edits\n"
    (fast / "file.txt").write_bytes(b"content\n")
    if os.name == "posix":
        # The direct exec fast path must fall back without decoding or
        # replacing invalid UTF-8 bytes from a caller's argv.
        raw = os.fsdecode(b"raw-\xff")
        assert ok([str(bt), "git", "rev-parse", "--sq-quote", raw], repo).stdout == \
            git(repo, "rev-parse", "--sq-quote", raw)
    list_same()
    payload = "import os,pathlib; (pathlib.Path(os.environ['BLOODTREES_OUT'])/'artifact').write_bytes(b'a'*65536)"
    if sys.platform.startswith("linux"):
        # Cargo publishes two names for the same binary. Also model a
        # different artifact with one alias outside the managed directory.
        payload += """
out = pathlib.Path(os.environ['BLOODTREES_OUT'])
os.link(out/'artifact', out/'alias')
(out/'external').write_bytes(b'b'*65536)
os.link(out/'external', 'outside')
"""
    outputs = []
    for checkout in (repo, fast):
        ok([str(bt), "run", "--", sys.executable, "-B", "-c", payload], checkout)
        admin = Path(text(git(checkout, "rev-parse", "--absolute-git-dir")))
        outputs.append(admin / "bloodtrees/build/artifact")
    assert outputs[0] != outputs[1] and all(p.read_bytes() == b"a"*65536 for p in outputs)
    if sys.platform.startswith("linux"):
        preview = ok([str(bt), "compact", "--build"], fast)
        assert preview.stdout.startswith(b"1 candidate file"), show(preview)
        import fcntl
        with outputs[0].open("rb") as src, (scratch / "probe").open("wb") as probe:
            try:
                fcntl.ioctl(probe, 0x40049409, src.fileno())
            except OSError:
                pass
            else:
                result = ok([str(bt), "compact", "--build", "--apply"], fast)
                assert b"65536 matching bytes" in result.stdout and b"0 files unavailable" in result.stdout, show(result)
                assert outputs[1].samefile(outputs[1].with_name("alias"))
                assert all(p.read_bytes() == b"a"*65536 for p in outputs)
    ok([str(bt), "clean", "--apply"], fast)
    assert outputs[0].is_file() and not outputs[1].exists()
    if sys.platform.startswith("linux"):
        assert (fast / "outside").read_bytes() == b"b"*65536
        assert not outputs[1].with_name("alias").exists()

def main(argv: list[str]) -> int:
    bt = Path(argv[1]).absolute() if len(argv) == 2 else None
    if bt is None or not bt.is_file() or shutil.which("git") is None:
        print("usage: python3 tests/compat.py ./bloodtrees", file=sys.stderr); return 2
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-compat-")).resolve()
    print("Retained fixture:", scratch)
    checks(bt, scratch)
    print("ok: bloodtrees worktree pass-through matches Git"); return 0

if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
