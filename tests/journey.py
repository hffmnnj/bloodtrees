#!/usr/bin/env python3
"""Black-box journey tests for the native bloodtrees executable."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TIMEOUT = 60
POSIX = os.name == "posix"
BINARY: Path | None = None
GIT_BIN: str | None = None
SCRATCH_ROOT: Path | None = None

GIT_CONTEXT_VARS = (
    "GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE",
    "GIT_SHALLOW_FILE", "GIT_QUARANTINE_PATH", "GIT_CONFIG_COUNT",
    "GIT_CONFIG_PARAMETERS",
)
EXEC_PATH = "bin/tool.sh"
EXEC_CONTENT = b"#!/bin/sh\necho tool\n"
SYMLINK_PATH = "doc-link"
SYMLINK_TARGET = "tracked.txt"
DIRTY_TRACKED = b"DIRTY tampered data\n"
STAGED_CHANGED = b"STAGED dirty!!!\n"

OLD_FILES = {
    "tracked.txt": b"old tracked data\n",
    "changed.txt": b"old changed data\n",
    "old-only.txt": b"old only data\n",
    "path with spaces/file name.txt": b"old spaced data\n",
}
HEAD_FILES = {
    "tracked.txt": b"HEAD committed data\n",
    "changed.txt": b"changed at HEAD\n",
    "path with spaces/file name.txt": b"new spaced data\n",
    ".gitignore": b"ignored.txt\nignored_dir/\n",
    "alpha/one.txt": b"alpha one\n",
    "alpha/deep/two.txt": b"alpha deep two\n",
    "docs/guide.txt": b"docs guide\n",
    "other/three.txt": b"other three\n",
    "root.txt": b"root data\n",
}
RUN_PROBE = """\
import json, os, pathlib, sys
result, code, args = pathlib.Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3:]
result.write_text(json.dumps({"out": os.environ.get("BLOODTREES_OUT"), "args": args}), encoding="utf-8")
raise SystemExit(code)
"""
CLEAN_PROBE = """\
import json, os, pathlib, sys
out = pathlib.Path(os.environ["BLOODTREES_OUT"])
for rel, data in {
    "artifact.bin": b"generated artifact\\n",
    "nested/cache.bin": b"generated cache\\n",
    "incremental/session.lock": b"",
}.items():
    target = out / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
pathlib.Path(sys.argv[1]).write_text(json.dumps({"out": str(out)}), encoding="utf-8")
"""


def write_file(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def entries(root: Path, *, skip_git: bool = False):
    """Non-directory lstat entries, including symlinks, sorted by path."""
    found, stack = [], [(root, ())]
    while stack:
        base, prefix = stack.pop()
        with os.scandir(base) as scan:
            for item in scan:
                if skip_git and not prefix and item.name == ".git":
                    continue
                path = Path(item.path)
                info = path.lstat()
                rel = prefix + (item.name,)
                if stat.S_ISDIR(info.st_mode):
                    stack.append((path, rel))
                else:
                    found.append(("/".join(rel), path, info))
    return sorted(found, key=lambda row: row[0])


def base_env() -> dict[str, str]:
    env = os.environ.copy()
    for key in list(env):
        if (key in GIT_CONTEXT_VARS or key.startswith("GIT_CONFIG_KEY_")
                or key.startswith("GIT_CONFIG_VALUE_")):
            env.pop(key, None)
    env.pop("BLOODTREES_OUT", None)
    env.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_ATTR_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"})
    return env


class JourneyTests(unittest.TestCase):
    maxDiff = None

    def setUp(self) -> None:
        if BINARY is None or GIT_BIN is None or SCRATCH_ROOT is None:
            raise RuntimeError("run this suite through the journey.py CLI")
        self.binary, self.git_bin = BINARY, GIT_BIN
        self.scratch = Path(tempfile.mkdtemp(dir=SCRATCH_ROOT))
        self.env = base_env()
        self.commit_env = dict(self.env)
        self.commit_env.update({
            "GIT_AUTHOR_NAME": "Bloodtrees Journey",
            "GIT_AUTHOR_EMAIL": "journey@example.invalid",
            "GIT_COMMITTER_NAME": "Bloodtrees Journey",
            "GIT_COMMITTER_EMAIL": "journey@example.invalid",
        })
        self.source = self.scratch / "source repo with spaces"
        self.source.mkdir()
        self.symlinks = {}
        self.old_files = dict(OLD_FILES)
        self.head_files = dict(HEAD_FILES)
        if POSIX:
            for files in (self.old_files, self.head_files):
                files[EXEC_PATH] = EXEC_CONTENT
                files[SYMLINK_PATH] = SYMLINK_TARGET.encode()
            self.symlinks[SYMLINK_PATH] = SYMLINK_TARGET
        self._create_source()

    def _create_source(self) -> None:
        self._git(self.source, "init", "-q", "-b", "main")
        for key, value in (
            ("user.name", "Bloodtrees Journey"), ("user.email", "journey@example.invalid"),
            ("commit.gpgsign", "false"), ("core.autocrlf", "false"),
            ("core.filemode", "true" if POSIX else "false"),
            ("core.symlinks", "true" if POSIX else "false"),
        ):
            self._git(self.source, "config", "--local", key, value)
        for rel, data in OLD_FILES.items():
            write_file(self.source / rel, data)
        if POSIX:
            write_file(self.source / EXEC_PATH, EXEC_CONTENT)
            os.chmod(self.source / EXEC_PATH, 0o755)
            os.symlink(SYMLINK_TARGET, self.source / SYMLINK_PATH)
        self.old = self._commit(self.source, "old revision")
        for rel, data in HEAD_FILES.items():
            write_file(self.source / rel, data)
        (self.source / "old-only.txt").unlink()
        self.head = self._commit(self.source, "head revision")
        write_file(self.source / "tracked.txt", DIRTY_TRACKED)
        write_file(self.source / "changed.txt", STAGED_CHANGED)
        self._git(self.source, "add", "--", "changed.txt")
        write_file(self.source / "untracked.txt", b"untracked source\n")
        write_file(self.source / "staged-new.txt", b"staged new source\n")
        self._git(self.source, "add", "--", "staged-new.txt")
        write_file(self.source / "ignored.txt", b"ignored source\n")
        write_file(self.source / "ignored_dir/cache.bin", b"ignored cache\n")
        # Fixture sanity: dirty worktree, staged content, ignored/untracked data.
        self.assertIn("tracked.txt", self._git(self.source, "diff", "--name-only").splitlines())
        staged = self._git(self.source, "diff", "--cached", "--name-only").splitlines()
        self.assertIn("changed.txt", staged)
        self.assertIn("staged-new.txt", staged)
        self.assertTrue((self.source / "ignored.txt").is_file())
        self.assertTrue((self.source / "untracked.txt").is_file())

    def _commit(self, repo: Path, message: str) -> str:
        self._git(repo, "add", "--all")
        self._git(repo, "-c", "commit.gpgsign=false", "commit", "-q", "-m", message,
                  env=self.commit_env)
        return self._git(repo, "rev-parse", "HEAD").strip()

    def _git_proc(self, cwd, *args, env=None):
        cmd = [self.git_bin, "-C", str(cwd), *map(str, args)]
        return subprocess.run(cmd, env=env or self.env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True, encoding="utf-8",
                              errors="replace", timeout=TIMEOUT)

    def _git(self, cwd, *args, env=None) -> str:
        proc = self._git_proc(cwd, *args, env=env)
        self.assertEqual(proc.returncode, 0, self._diag("git", proc))
        return proc.stdout

    def _bt_proc(self, cwd, *args, env=None):
        return subprocess.run([str(self.binary), *map(str, args)], cwd=str(cwd),
                              env=env or self.env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True, encoding="utf-8",
                              errors="replace", timeout=TIMEOUT)

    def _bt(self, cwd, *args, env=None) -> str:
        proc = self._bt_proc(cwd, *args, env=env)
        self.assertEqual(proc.returncode, 0, self._diag("bloodtrees", proc))
        return proc.stdout

    @staticmethod
    def _diag(name, proc) -> str:
        return f"{name} exit {proc.returncode}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"

    def _assert_failed(self, proc) -> None:
        self.assertGreater(proc.returncode, 0, self._diag("bloodtrees", proc))

    def _source_snapshot(self) -> dict:
        tree = []
        for rel, path, info in entries(self.source, skip_git=True):
            if stat.S_ISLNK(info.st_mode):
                item = ("link", os.readlink(path))
            elif stat.S_ISREG(info.st_mode):
                item = ("file", stat.S_IMODE(info.st_mode) if POSIX else 0,
                        hashlib.sha256(path.read_bytes()).hexdigest())
            else:
                item = ("other", stat.S_IFMT(info.st_mode))
            tree.append((rel, item))
        def g(*args):
            return self._git(self.source, *args).strip()
        return {
            "tree": tree, "head": g("rev-parse", "HEAD"),
            "symref": g("symbolic-ref", "HEAD"),
            "refs": g("for-each-ref", "--format=%(refname) %(objectname)"),
            "status": g("status", "--porcelain=v1", "--untracked-files=all", "--ignored"),
            "index": g("ls-files", "-s"),
            "config": (self.source / ".git" / "config").read_bytes(),
        }

    def _assert_worktree(self, checkout, expected, *, exact) -> None:
        actual = {rel: (p, i) for rel, p, i in entries(checkout, skip_git=True)}
        if exact:
            self.assertEqual(set(actual), set(expected))
        else:
            self.assertTrue(set(expected) <= set(actual))
        for rel, data in expected.items():
            self.assertIn(rel, actual)
            path, info = actual[rel]
            if rel in self.symlinks:
                self.assertTrue(stat.S_ISLNK(info.st_mode), rel)
                self.assertEqual(os.readlink(path), self.symlinks[rel])
                continue
            self.assertTrue(stat.S_ISREG(info.st_mode) and not stat.S_ISLNK(info.st_mode), rel)
            self.assertEqual(path.read_bytes(), data, rel)
            if POSIX:
                self.assertEqual(bool(info.st_mode & 0o111), rel == EXEC_PATH, rel)

    def _assert_no_hardlinked_writable(self, checkout) -> None:
        source_ids = {(i.st_dev, i.st_ino) for _, _, i in entries(self.source)
                      if stat.S_ISREG(i.st_mode) and i.st_ino}
        for rel, _, info in entries(checkout):
            # Git can link its immutable objects even on a filesystem that
            # does not expose the POSIX read-only bit.
            if not stat.S_ISREG(info.st_mode) or rel.startswith(".git/objects/"):
                continue
            self.assertLessEqual(info.st_nlink, 1, f"hardlinked writable file: {rel}")
            if info.st_ino:
                self.assertNotIn((info.st_dev, info.st_ino), source_ids,
                                 f"writable file shared with source: {rel}")

    def _assert_checkout(self, checkout, oid, expected, *, detached=None) -> None:
        git_dir = checkout / ".git"
        self.assertTrue(git_dir.is_dir())
        self.assertFalse(git_dir.is_symlink())
        absolute = Path(self._git(checkout, "rev-parse", "--absolute-git-dir").strip()).resolve()
        self.assertEqual(absolute, git_dir.resolve())
        common = Path(self._git(checkout, "rev-parse", "--git-common-dir").strip())
        if not common.is_absolute():
            common = checkout / common
        self.assertEqual(common.resolve(), git_dir.resolve())
        top = Path(self._git(checkout, "rev-parse", "--show-toplevel").strip()).resolve()
        self.assertEqual(top, checkout.resolve())
        self.assertEqual(self._git(checkout, "rev-parse", "HEAD").strip(), oid)
        status = self._git(checkout, "status", "--porcelain=v1",
                           "--untracked-files=all", "--ignored").strip()
        self.assertEqual(status, "")
        self._assert_worktree(checkout, expected, exact=True)
        self._assert_no_hardlinked_writable(checkout)
        if detached is True:
            proc = self._git_proc(checkout, "symbolic-ref", "-q", "HEAD")
            self.assertNotEqual(proc.returncode, 0, "HEAD is not detached")

    def _assert_out_under_git(self, checkout, raw) -> Path:
        self.assertTrue(raw, "BLOODTREES_OUT was not set")
        out = Path(raw)
        if not out.is_absolute():
            out = checkout / out
        out = out.resolve()
        git_dir = Path(self._git(checkout, "rev-parse", "--absolute-git-dir").strip()).resolve()
        self.assertTrue(out != git_dir and out.is_relative_to(git_dir),
                        f"BLOODTREES_OUT {out} not under {git_dir}")
        self.assertTrue(out.is_dir(), f"BLOODTREES_OUT missing: {out}")
        return out

    def test_default_checkout_is_clean_detached_and_isolated_from_in_place_commit(self):
        before = self._source_snapshot()
        dest = self.scratch / "checkout with spaces"
        self._bt(self.source, "add", str(dest))
        self._assert_checkout(dest, self.head, self.head_files, detached=True)
        self.assertEqual(self._source_snapshot(), before)
        write_file(dest / "tracked.txt", b"edited inside checkout\n")
        write_file(dest / "checkout-added.txt", b"new file in checkout\n")
        new_head = self._commit(dest, "edit from checkout")
        self.assertNotEqual(new_head, self.head)
        self.assertEqual(self._git(dest, "rev-parse", "HEAD^").strip(), self.head)
        self.assertEqual(self._git(dest, "status", "--porcelain=v1",
                                   "--untracked-files=all").strip(), "")
        self.assertEqual(self._source_snapshot(), before)

    def test_old_revision_checkout_uses_only_old_commit_data(self):
        before = self._source_snapshot()
        dest = self.scratch / "old revision checkout"
        self._bt(self.source, "add", str(dest), self.old)
        self._assert_checkout(dest, self.old, self.old_files, detached=True)
        self.assertEqual(self._source_snapshot(), before)

    def test_branch_option_creates_separate_local_branch(self):
        before = self._source_snapshot()
        dest = self.scratch / "branch checkout"
        ref = "refs/heads/feature-journey"
        self._bt(self.source, "add", str(dest), "--branch", "feature-journey")
        self._assert_checkout(dest, self.head, self.head_files, detached=False)
        self.assertEqual(self._git(dest, "symbolic-ref", "--quiet", "HEAD").strip(), ref)
        self.assertEqual(self._git_proc(dest, "show-ref", "--verify", "--quiet", ref).returncode, 0)
        self.assertNotEqual(self._git_proc(self.source, "show-ref", "--verify", "--quiet", ref).returncode, 0)
        self.assertEqual(self._source_snapshot(), before)

    def test_same_branch_name_has_independent_tip(self):
        before = self._source_snapshot()
        dest = self.scratch / "second main"
        self._bt(self.source, "add", dest, self.old, "--branch", "main")
        self.assertEqual(self._git(dest, "symbolic-ref", "HEAD").strip(), "refs/heads/main")
        self._assert_checkout(dest, self.old, self.old_files)
        write_file(dest / "root.txt", b"another history\n")
        self.assertNotEqual(self._commit(dest, "local only"), self.head)
        self.assertEqual(self._source_snapshot(), before)

    def test_ambient_git_index_and_nested_destination_are_refused(self):
        before = self._source_snapshot()
        env = dict(self.env, GIT_INDEX_FILE=str(self.source / ".git/index"))
        dest = self.scratch / "bad-context"
        self._assert_failed(self._bt_proc(self.source, "add", dest, env=env))
        self.assertFalse(dest.exists())
        self._assert_failed(self._bt_proc(self.source, "add", self.source / "nested"))
        alias = self.source.with_name(self.source.name.upper())
        if alias.exists() and alias.samefile(self.source):
            self._assert_failed(self._bt_proc(self.source, "add", alias / "case-nested"))
            self.assertFalse((self.source / "case-nested").exists())
        self.assertEqual(self._source_snapshot(), before)

    def test_repeatable_only_builds_cone_sparse_checkout(self):
        before = self._source_snapshot()
        dest = self.scratch / "sparse checkout"
        self._bt(self.source, "add", str(dest), "--only", "alpha", "--only", "docs")
        sparse = {rel: data for rel, data in self.head_files.items()
                  if "/" not in rel or rel.startswith(("alpha/", "docs/"))}
        self._assert_checkout(dest, self.head, sparse, detached=True)
        for key in ("core.sparseCheckout", "core.sparseCheckoutCone"):
            self.assertEqual(self._git(dest, "config", "--type=bool", "--get", key).strip(), "true")
        self.assertFalse(os.path.lexists(dest / "other"))
        self.assertFalse(os.path.lexists(dest / EXEC_PATH))
        self.assertEqual(self._source_snapshot(), before)

    def test_copy_flag_checkout_is_clean_and_hardlink_free(self):
        before = self._source_snapshot()
        dest = self.scratch / "copy checkout"
        self._bt(self.source, "add", str(dest), "--copy")
        self._assert_checkout(dest, self.head, self.head_files, detached=True)
        write_file(dest / "tracked.txt", b"copy worktree can be edited\n")
        self.assertEqual(self._source_snapshot(), before)
        self.assertEqual((self.source / "tracked.txt").read_bytes(), DIRTY_TRACKED)

    def test_interleaved_inline_and_clone_batches(self):
        repo = self.scratch / "mixed"
        repo.mkdir()
        self._git(repo, "init", "-q", "-b", "main")
        expected = {}
        for i in range(273):
            expected[f"d/{i:03}-tiny"] = f"file {i}\n".encode()
            expected[f"d/{i:03}-large"] = hashlib.shake_256(str(i).encode()).digest(8192)
        expected["-dash"] = b"dash\n"
        expected["empty"] = b""
        if POSIX:
            expected["d/with\ttab\nnewline"] = b"unusual name\n"
        for name, data in expected.items():
            write_file(repo / name, data)
        rev = self._commit(repo, "mixed batches")
        for dirty in (False, True):
            if dirty:
                # Cross the batch boundary with dirty data of misleading sizes.
                write_file(repo / "d/255-large", b"private")
                write_file(repo / "d/256-tiny", b"private\n" * 4096)
                write_file(repo / "d/272-large", b"\0" * 8192)
            dest = self.scratch / f"mixed-{dirty}"
            self._bt(repo, "add", dest, "--linked")
            self.assertEqual(self._git(dest, "rev-parse", "HEAD").strip(), rev)
            self.assertEqual(self._git(dest, "status", "--porcelain", "--ignored"), "")
            for name, data in expected.items():
                self.assertEqual((dest / name).read_bytes(), data, name)
                self.assertEqual((dest / name).stat().st_nlink, 1, name)
            if dirty:
                self.assertEqual((repo / "d/255-large").read_bytes(), b"private")
                self.assertEqual((repo / "d/256-tiny").read_bytes(), b"private\n" * 4096)

    def test_copy_with_sparse_cones_excludes_other_directories(self):
        dest = self.scratch / "sparse copy"
        self._bt(self.source, "add", dest, "--linked", "--copy", "--only", "alpha")
        self.assertEqual((dest / "alpha/one.txt").read_bytes(), self.head_files["alpha/one.txt"])
        self.assertEqual(self._git(dest, "status", "--porcelain"), "")
        self.assertTrue(any(row.startswith("S ") for row in self._git(dest, "ls-files", "-t").splitlines()))

    @unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("flock"), "Linux registration lock")
    def test_registration_is_exclusive_across_linked_callers_but_not_checkout(self):
        # A second worktree add can read the first one's unfinished commondir.
        # Probe exclusion from a separate process, also when started in a sibling.
        guard = self.source / ".git/bloodtrees-register"
        wrapper = self.scratch / "bin/git"
        write_file(wrapper, b"""#!/bin/sh
set -eu
if [ "$1" = worktree ] && [ "$2" = add ]; then
    if [ ! -f "$GUARD" ] || flock -n "$GUARD" true; then echo "unguarded registration" >&2; exit 71; fi
    if [ "$REJECT" = yes ]; then echo "registration interrupted" >&2; exit 72; fi
    echo add >> "$PROBE"
elif [ "$1" = read-tree ] || [ "${5-}" = read-tree ]; then
    flock -n "$GUARD" true || exit 73
    echo read >> "$PROBE"
fi
exec "$REAL_GIT" "$@"
""")
        wrapper.chmod(0o755)
        probe = self.scratch / "lock-events"
        env = dict(self.env, REAL_GIT=self.git_bin, GUARD=str(guard), PROBE=str(probe),
                   REJECT="yes", PATH=f"{wrapper.parent}:{self.env['PATH']}")
        rejected = self._bt_proc(self.source, "add", self.scratch / "rejected", "--linked", env=env)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("registration interrupted", rejected.stderr)
        env["REJECT"] = "no"
        caller = self.source
        for name in ("first", "second"):
            dest = self.scratch / name
            result = self._bt_proc(caller, "add", dest, "--linked", env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self._git(dest, "status", "--porcelain"), "")
            caller = dest
        self.assertEqual(probe.read_text().splitlines(), ["add", "read", "add", "read"])
        self.assertEqual(guard.stat().st_size, 0)

    @unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("flock") and shutil.which("timeout")
                         and len(os.sched_getaffinity(0)) > 1, "concurrent Linux registration")
    def test_listing_does_not_hold_registration_lock(self):
        # Signal success or rejection before ls-tree tries the same lock.
        # Joining the listing inside the critical section deadlocks here.
        fifo = self.scratch / "registered"
        os.mkfifo(fifo)
        wrapper = self.scratch / "bin/git"
        write_file(wrapper, b"""#!/bin/sh
set -eu
if [ "$1" = worktree ] && [ "${2-}" = add ]; then
    if [ "$REJECT" = yes ]; then
        echo done > "$FIFO"
        echo "registration rejected" >&2
        exit 72
    fi
    "$REAL_GIT" "$@"
    echo done > "$FIFO"
    exit 0
fi
if [ "$1" = ls-tree ]; then
    timeout 10 head -n1 "$FIFO" >/dev/null
    flock -w 3 "$GUARD" true || { echo "listing blocked by registration" >&2; exit 74; }
    echo "$REJECT" >> "$PROBE"
fi
exec "$REAL_GIT" "$@"
""")
        wrapper.chmod(0o755)
        probe = self.scratch / "acquired"
        env = dict(self.env, REAL_GIT=self.git_bin, FIFO=str(fifo), PROBE=str(probe),
                   GUARD=str(self.source / ".git/bloodtrees-register"), PATH=f"{wrapper.parent}:{self.env['PATH']}")
        dest = self.scratch / "registered checkout"
        with os.fdopen(os.open(fifo, os.O_RDWR), "rb", buffering=0):
            env["REJECT"] = "yes"
            failed = self.scratch / "rejected checkout"
            rejected = self._bt_proc(self.source, "add", failed, "--linked", "--copy", env=env)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("registration rejected", rejected.stderr)
            self.assertIn("inspect the unfinished destination", rejected.stderr)
            self.assertFalse((failed / ".git").exists())
            self.assertTrue(probe.exists(), "listing still blocked after failed registration")
            env["REJECT"] = "no"
            result = self._bt_proc(self.source, "add", dest, "--linked", "--copy", env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(probe.read_text().splitlines(), ["yes", "no"])
        self.assertEqual(self._git(dest, "status", "--porcelain"), "")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux grouped clones")
    def test_verified_index_keeps_git_objects_and_detects_edits(self):
        import struct
        for algo in ("sha1", "sha256"):
            with self.subTest(algorithm=algo):
                repo = self.scratch / algo
                repo.mkdir()
                self._git(repo, "init", "-q", "-b", "main", "--object-format=" + algo)
                names = [f"files/obj {i:02}" for i in range(16)]
                for i, name in enumerate(names):
                    write_file(repo / name, bytes([i]) * 262144)
                    os.utime(repo / name, (1600000000, 1600000000))
                self._commit(repo, "settled files")
                dest = self.scratch / ("copy-" + algo)
                report = self._bt(repo, "add", dest, "--linked")
                if "16/16 paths cloned" not in report:
                    self.skipTest("requires file cloning")
                index = Path(self._git(dest, "rev-parse", "--absolute-git-dir").strip()) / "index"
                data = index.read_bytes()
                hash_len = hashlib.new(algo).digest_size
                self.assertEqual(hashlib.new(algo, data[:-hash_len]).digest(), data[-hash_len:])
                self.assertEqual(struct.unpack_from(">4sII", data), (b"DIRC", 2, len(names)))
                at = 12
                for name in names:
                    fields = struct.unpack_from(">10I", data, at)
                    # Only Git may prime the stat cache. read-tree has
                    # written the mode, not a trusted file identity.
                    self.assertEqual(fields, (0, 0, 0, 0, 0, 0, 0o100644, 0, 0, 0))
                    start = at + 42 + hash_len
                    self.assertEqual(data[start:start + len(name)], name.encode())
                    at += ((42 + hash_len + len(name) + 8) // 8) * 8
                self.assertFalse(index.with_name("index.lock").exists())
                self.assertEqual(self._git(repo, "ls-files", "-s"), self._git(dest, "ls-files", "-s"))
                self._git(dest, "fsck", "--no-dangling")
                # Same-size writes, inode replacement and chmod before the
                # first status must all remain visible to Git.
                original = (dest / names[0]).stat()
                write_file(dest / names[0], b"x" * 262144)
                os.utime(dest / names[0], ns=(original.st_atime_ns, original.st_mtime_ns))
                (dest / names[1]).chmod(0o755)
                write_file(dest / "replacement", b"y" * 262144)
                (dest / "replacement").replace(dest / names[2])
                self.assertEqual(sorted(self._git(dest, "diff", "--name-only").splitlines()), names[:3])
                self.assertEqual(self._git(repo, "status", "--porcelain"), "")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux fresh index")
    def test_existing_index_lock_and_v4_are_left_to_git(self):
        repo = self.scratch / "index guard"
        repo.mkdir()
        self._git(repo, "init", "-q", "-b", "main")
        for i in range(16):
            path = repo / f"group/{i:02}"
            write_file(path, bytes([i]) * 262144)
            os.utime(path, (1600000000, 1600000000))
        self._commit(repo, "settled files")
        # Early hashing can run in a private directory of the primary,
        # before Git has even registered the new checkout. Take the lock
        # at the actual destination index handoff, not relative to a hash worker.
        source_index = (repo / ".git/index").read_bytes()
        wrapper = self.scratch / "bin/git"
        write_file(wrapper, b"""#!/bin/sh
set -eu
case " $* " in
    *" read-tree "*) ;;
    *) exec "$REAL_GIT" "$@" ;;
esac
"$REAL_GIT" "$@"
test "$PWD" = "$DEST"
admin=$("$REAL_GIT" rev-parse --absolute-git-dir)
mkdir "$TRIGGER"
cp "$admin/index" "$TRIGGER/original"
if [ "$MODE" = lock ]; then (set -C; printf keep > "$admin/index.lock"); fi
""")
        wrapper.chmod(0o755)
        for mode in ("lock", "v4"):
            with self.subTest(mode=mode):
                if mode == "v4":
                    self._git(repo, "config", "index.version", "4")
                trigger = self.scratch / (mode + "-trigger")
                dest = self.scratch / mode
                env = dict(self.env, REAL_GIT=self.git_bin, TRIGGER=str(trigger), MODE=mode, DEST=str(dest),
                           PATH=f"{wrapper.parent}:{self.env['PATH']}")
                report = self._bt(repo, "add", dest, "--linked", env=env)
                if "16/16 paths cloned" not in report:
                    self.skipTest("requires file cloning")
                admin = Path(self._git(dest, "rev-parse", "--absolute-git-dir").strip())
                self.assertFalse((repo / ".git/index.lock").exists())
                self.assertEqual((repo / ".git/index").read_bytes(), source_index)
                data = (admin / "index").read_bytes()
                self.assertEqual(data, (trigger / "original").read_bytes())
                if mode == "lock":
                    self.assertEqual((admin / "index.lock").read_bytes(), b"keep")
                else:
                    self.assertEqual(int.from_bytes(data[4:8], "big"), 4)
                self.assertEqual(self._git(dest, "status", "--porcelain"), "")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux inode metadata")
    def test_clone_timestamps_and_inherited_directory_permissions(self):
        repo = self.scratch / "regular"
        repo.mkdir()
        self._git(repo, "init", "-q", "-b", "main")
        for i in range(16):
            write_file(repo / f"nested/{i:02}", bytes([i]) * 8192)
        self._commit(repo, "siblings")
        original = repo / "nested/00"
        os.utime(original, (1600000000, 1600000000))
        future = repo / "nested/01"
        os.utime(future, (2100000000, 2100000000))
        normal = self.scratch / "normal"
        report = self._bt(repo, "add", normal, "--linked")
        clone = normal / "nested/00"
        if "16/16 paths cloned" in report:
            self.assertGreater(clone.stat().st_mtime_ns, original.stat().st_mtime_ns)
            self.assertLess((normal / "nested/01").stat().st_mtime_ns, future.stat().st_mtime_ns)
        self.assertEqual(self._git(normal, "status", "--porcelain"), "")
        stamp = clone.stat()
        clone.write_bytes(b"x" * 8192)
        # Reproduce an editor that preserves timestamps after a same-size
        # write. Importing an old source mtime can hide this from Git.
        os.utime(clone, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.assertIn("nested/00", self._git(normal, "diff", "--name-only"))
        self.assertEqual(original.read_bytes(), bytes(8192))
        parent = self.scratch / "group"
        parent.mkdir()
        parent.chmod(0o2770)
        dest = parent / "inherited"
        self._bt(repo, "add", dest, "--linked")
        self.assertTrue((dest / "nested").stat().st_mode & stat.S_ISGID)
        self.assertEqual(self._git(dest, "status", "--porcelain"), "")
        with self.subTest(inheritance="default ACL"):
            if not (shutil.which("setfacl") and shutil.which("getfacl")):
                self.skipTest("POSIX ACL utilities not installed")
            acl = self.scratch / "acl"
            acl.mkdir()
            result = subprocess.run(["setfacl", "-d", "-m", "u:1234:r-x,o::---", acl],
                                    capture_output=True, text=True, timeout=TIMEOUT)
            if result.returncode:
                self.skipTest(f"default ACL unavailable: {result.stderr}")
            self._bt(repo, "add", acl / "checkout", "--linked")
            nested = acl / "checkout/nested"
            directory, file = (subprocess.check_output(
                ["getfacl", "-cpn", path], text=True, timeout=TIMEOUT
            ) for path in (nested, nested / "00"))
            self.assertIn("default:user:1234:r-x", directory)
            self.assertIn("user:1234:r-x", file)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux checkout runs")
    def test_parallel_clone_batches_check_each_blob_and_reject_hash_errors(self):
        repo = self.scratch / "striped"
        repo.mkdir()
        self._git(repo, "init", "-q", "-b", "main")
        expected = {f"data/f {i:03}": bytes([i]) * 32768 for i in range(129)}
        for name, contents in expected.items():
            write_file(repo / name, contents)
        self._commit(repo, "one hundred twenty-nine different blobs")
        # Cover adjacent workers, both ends, and a missing candidate.
        for i in (0, 1, 7, 8, 31, 128):
            write_file(repo / f"data/f {i:03}", b"x" * 32768)
        (repo / "data/f 090").unlink()
        dirty = self._git(repo, "status", "--porcelain")
        dest = self.scratch / "verified"
        report = self._bt(repo, "add", dest, "--linked")
        self.assertEqual(self._git(dest, "status", "--porcelain"), "")
        for name, contents in expected.items():
            self.assertEqual((dest / name).read_bytes(), contents)
            self.assertEqual((dest / name).stat().st_nlink, 1)
        if report.splitlines()[-1].startswith("0/129 paths cloned"):
            self.skipTest("requires file cloning")
        self.assertIn("122/129 paths cloned", report)
        wrapper = self.scratch / "bin/git"
        write_file(wrapper, b"""#!/bin/sh
set -eu
if [ "$1" = hash-object ]; then
    if [ "${3-}" = --stdin-paths ]; then
        names=$(cat)
        case "$names" in
            *"/f 037"*) printf yes > "$TRIGGER"; exit 3 ;;
        esac
        printf '%s\\n' "$names" | "$REAL_GIT" "$@"
        exit $?
    fi
    for arg in "$@"; do
        case "$arg" in
            */"f 037") printf yes > "$TRIGGER"; exit 3 ;;
        esac
    done
fi
exec "$REAL_GIT" "$@"
""")
        wrapper.chmod(0o755)
        trigger = self.scratch / "failed worker"
        env = dict(self.env, REAL_GIT=self.git_bin, TRIGGER=str(trigger),
                   PATH=f"{wrapper.parent}:{self.env['PATH']}")
        failed = self.scratch / "failed"
        result = self._bt_proc(repo, "add", failed, "--linked", env=env)
        self.assertTrue(trigger.is_file(), self._diag("bloodtrees", result))
        self._assert_failed(result)
        self.assertFalse((failed / "data").exists())
        self.assertEqual(dirty, self._git(repo, "status", "--porcelain"))

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux Git stream")
    def test_streamed_verification_preserves_names_and_fails_closed(self):
        repo = self.scratch / "hash stream"
        repo.mkdir()
        self._git(repo, "init", "-q", "-b", "main", "--object-format=sha256")
        expected = {f"nested/item {i:03}": bytes([i]) * 32768 for i in range(96)}
        for i, leaf in enumerate(['"quote', "tab\tname", 'line\n"break', "end\r", "-dash"]):
            expected["nested/" + leaf] = bytes([100 + i]) * 32768
        for name, contents in expected.items():
            write_file(repo / name, contents)
        self._commit(repo, "hash worker paths")
        if subprocess.run([self.git_bin, "check-attr", "--source=HEAD", "-a", "--", "a"],
                          cwd=repo, env=self.env, capture_output=True).returncode:
            self.skipTest("requires git check-attr --source")
        wrapper = self.scratch / "bin/git"
        write_file(wrapper, b"""#!/bin/sh
set -eu
if [ "$1" = hash-object ] && [ "${3-}" = --stdin-paths ]; then
    printf yes > "$USED"
    case "$MODE" in
        closed) exit 7 ;;
        short) cat >/dev/null; exit 0 ;;
        malformed) "$REAL_GIT" "$@" | sed '1s/./!/'; exit 0 ;;
        extra) "$REAL_GIT" "$@"; printf 'extra\\n'; exit 0 ;;
    esac
fi
exec "$REAL_GIT" "$@"
""")
        wrapper.chmod(0o755)
        for mode in ("valid", "closed", "short", "malformed", "extra"):
            with self.subTest(mode=mode):
                dest = self.scratch / mode
                used = self.scratch / (mode + "-used")
                env = dict(self.env, USED=str(used), MODE=mode, REAL_GIT=self.git_bin,
                           PATH=f"{wrapper.parent}:{self.env['PATH']}")
                result = self._bt_proc(repo, "add", dest, "--linked", env=env)
                if mode == "valid" and result.returncode == 0 and result.stdout.splitlines()[-1].startswith("0/101 "):
                    self.skipTest("requires a reflink volume")
                self.assertTrue(used.is_file(), "Git never received --stdin-paths")
                if mode == "valid":
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("101/101 paths cloned", result.stdout)
                    self.assertEqual(self._git(dest, "status", "--porcelain"), "")
                    for name, contents in expected.items():
                        self.assertEqual((dest / name).read_bytes(), contents)
                else:
                    self._assert_failed(result)
                    self.assertFalse((dest / "nested").exists())
        self.assertEqual(self._git(repo, "status", "--porcelain"), "")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux checkout runs")
    def test_attribute_probe_uses_target_tree_and_falls_back_on_older_git(self):
        repo = self.scratch / "attribute source"
        repo.mkdir()
        self._git(repo, "init", "-q", "-b", "main")
        for i in range(280):
            write_file(repo / f"nested/f {i}", b"line\n")
        write_file(repo / "notice", b"notice\n")
        write_file(repo / "nested/.gitattributes", b"* text eol=crlf\n")
        revision = self._commit(repo, "crlf in the target only")
        (repo / "nested/.gitattributes").unlink()
        self._commit(repo, "no attributes in source")
        wrapper = self.scratch / "bin/git"
        write_file(wrapper, b"""#!/bin/sh
set -eu
if [ "$1" = check-attr ]; then
    printf '%s\\n' "$2" >> "$PROBES"
    case "$2" in
        --source=*) if [ "$LEGACY" = yes ]; then exit 129; fi ;;
    esac
fi
exec "$REAL_GIT" "$@"
""")
        wrapper.chmod(0o755)
        for legacy in ("no", "yes"):
            with self.subTest(legacy=legacy):
                if legacy == "yes":
                    write_file(repo / ".git/info/attributes", b"notice text eol=crlf\n")
                dest = self.scratch / ("target-" + legacy)
                probes = self.scratch / ("probes-" + legacy)
                env = dict(self.env, REAL_GIT=self.git_bin, LEGACY=legacy, PROBES=str(probes),
                           PATH=f"{wrapper.parent}:{self.env['PATH']}")
                self._bt(repo, "add", dest, revision, "--linked", "--copy", env=env)
                calls = probes.read_text().splitlines()
                self.assertIn("--source=" + revision, calls)
                self.assertIn("--cached", calls)
                self.assertEqual((dest / "nested/f 23").read_bytes(), b"line\r\n")
                self.assertEqual((dest / "notice").read_bytes(), b"notice\r\n" if legacy == "yes" else b"notice\n")
                self.assertEqual(self._git(dest, "status", "--porcelain"), "")
                self.assertEqual((repo / "nested/f 23").read_bytes(), b"line\n")

                # The independent clone must handle the same legacy Git
                # response, without inheriting the primary's local rules.
                solo = self.scratch / ("independent-" + legacy)
                solo_probes = self.scratch / ("solo-probes-" + legacy)
                self._bt(repo, "add", solo, revision, "--copy", env=dict(env, PROBES=str(solo_probes)))
                calls = solo_probes.read_text().splitlines()
                self.assertIn("--source=" + revision, calls)
                self.assertIn("--cached", calls)
                self.assertEqual((solo / "nested/f 23").read_bytes(), b"line\r\n")
                self.assertEqual((solo / "notice").read_bytes(), b"notice\n")
                self.assertEqual(self._git(solo, "status", "--porcelain"), "")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux checkout runs")
    def test_long_names_use_bounded_cached_attribute_batches(self):
        repo = self.scratch / "long paths"
        repo.mkdir()
        self._git(repo, "init", "-q", "-b", "main")
        names = [f"dir/{'n' * 215}-{i:03}" for i in range(320)]
        self.assertGreater(sum(len(n) + 1 for n in names), 65536)
        for name in names:
            write_file(repo / name, name.encode())
        self._commit(repo, "more than one argument batch")
        wrapper = self.scratch / "bin/git"
        write_file(wrapper, b"""#!/bin/sh
set -eu
if [ "$1" = check-attr ]; then
    printf '%s\\n' "$2" >> "$PROBES"
fi
exec "$REAL_GIT" "$@"
""")
        wrapper.chmod(0o755)
        probes = self.scratch / "calls"
        env = dict(self.env, REAL_GIT=self.git_bin, PROBES=str(probes),
                   PATH=f"{wrapper.parent}:{self.env['PATH']}")
        dest = self.scratch / "bounded"
        self._bt(repo, "add", dest, "--linked", "--copy", env=env)
        calls = probes.read_text().splitlines()
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual(set(calls), {"--cached"})
        self.assertEqual(self._git(dest, "status", "--porcelain"), "")
        for name in names:
            self.assertEqual((dest / name).read_bytes(), name.encode())

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux checkout runs")
    def test_checkout_rejects_late_attributes_and_unexpected_private_candidates(self):
        repo = self.scratch / "root blobs"
        repo.mkdir()
        self._git(repo, "init", "-q", "-b", "main")
        for i in range(80):
            write_file(repo / f"f{i:03}", b"hello\n" * 4096)
        self._commit(repo, "ungrouped files")
        wrapper = self.scratch / "bin/git"
        # With pipelining either command can finish first. Inject only
        # after both real hash-object and attribute preflight have run.
        write_file(wrapper, b"""#!/bin/sh
set -eu
late_attributes() {
    if [ "$INJECT" = attrs ] && [ -f "$PROBE" ] && [ -d "$TRIGGER" ]; then
        printf 'f010 text eol=crlf\\n' > "$ATTR"
    fi
}
if [ "$1" = check-attr ]; then
    case "$2" in
        --source=*) "$REAL_GIT" "$@"; printf yes > "$PROBE"; late_attributes; exit 0 ;;
    esac
fi
if [ "$1" != hash-object ]; then exec "$REAL_GIT" "$@"; fi
if [ "${3-}" = --stdin-paths ]; then
    names=$(cat)
    printf '%s\\n' "$names" | "$REAL_GIT" "$@"
    first=$(printf '%s\\n' "$names" | head -n1)
else
    "$REAL_GIT" "$@"
    first=$4
fi
if mkdir "$TRIGGER" 2>/dev/null; then
    case "$INJECT" in
        extra) printf keep > candidate-999 ;;
        edit) printf changed > "$first" ;;
        attrs) late_attributes ;;
    esac
fi
""")
        wrapper.chmod(0o755)
        for case in ("extra", "edit", "attrs"):
            with self.subTest(case=case):
                dest = self.scratch / case
                trigger = self.scratch / (case + "-trigger")
                probe = self.scratch / (case + "-probe")
                env = dict(self.env, REAL_GIT=self.git_bin, TRIGGER=str(trigger), PROBE=str(probe),
                           ATTR=str(repo / ".git/info/attributes"), INJECT=case,
                           PATH=f"{wrapper.parent}:{self.env['PATH']}")
                result = self._bt_proc(repo, "add", dest, "--linked", env=env)
                if not probe.exists() or not trigger.exists():
                    if result.returncode:
                        self.fail(self._diag("bloodtrees", result))
                    self.skipTest("requires Btrfs cloning and Git check-attr --source")
                self._assert_failed(result)
                state = Path(self._git(dest, "rev-parse", "--absolute-git-dir").strip()) / "bloodtrees"
                self.assertFalse((state / "created").exists())
                if case == "extra":
                    self.assertEqual((state / "candidate-999").read_bytes(), b"keep")
                    self.assertFalse((dest / "f000").exists())
                self.assertEqual((repo / "f010").read_bytes(), b"hello\n" * 4096)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux checkout runs")
    def test_parallel_writes_share_parents_and_recheck_detached_head(self):
        repo = self.scratch / "many"
        repo.mkdir()
        self._git(repo, "init", "-q", "-b", "main")
        write_file(repo / "first", b"first")
        previous = self._commit(repo, "before")
        for i in range(513):
            write_file(repo / f"common/nested/{i // 100}/file {i}", f"{i}\n".encode())
        revision = self._commit(repo, "after")
        dest = self.scratch / "normal"
        self._bt(repo, "add", dest, "--copy", "--linked")
        self.assertEqual(self._git(dest, "status", "--porcelain"), "")
        self.assertEqual(self._git(dest, "rev-parse", "HEAD").strip(), revision)
        for i in range(513):
            self.assertEqual((dest / f"common/nested/{i // 100}/file {i}").read_bytes(), f"{i}\n".encode())

        # Change just the disposable checkout's detached HEAD when the
        # first shard succeeds. An earlier cached diff is no longer valid.
        wrapper = self.scratch / "bin/git"
        write_file(wrapper, b"""#!/bin/sh
set -eu
if [ "${3:-}" != checkout-index ]; then exec "$REAL_GIT" "$@"; fi
"$REAL_GIT" "$@"
if mkdir "$TRIGGER" 2>/dev/null; then
    "$REAL_GIT" update-ref --no-deref HEAD "$OLD"
fi
""")
        wrapper.chmod(0o755)
        changed = self.scratch / "changed"
        trigger = self.scratch / "trigger"
        env = dict(self.env, REAL_GIT=self.git_bin, TRIGGER=str(trigger), OLD=previous,
                   PATH=f"{wrapper.parent}:{self.env['PATH']}")
        result = self._bt_proc(repo, "add", changed, "--linked", "--copy", env=env)
        self.assertTrue(trigger.is_dir(), self._diag("bloodtrees", result))
        self._assert_failed(result)
        self.assertEqual(self._git(changed, "rev-parse", "HEAD").strip(), previous)
        self.assertEqual(self._git(repo, "rev-parse", "HEAD").strip(), revision)
        write_file(repo / ".gitattributes", b"common/** text eol=crlf\n")
        self._commit(repo, "transform inline files")
        transformed = self.scratch / "transformed"
        self._bt(repo, "add", transformed, "--linked", "--copy")
        self.assertEqual(self._git(transformed, "status", "--porcelain"), "")
        self.assertEqual((transformed / "common/nested/4/file 411").read_bytes(), b"411\r\n")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux grouped publication")
    def test_verified_group_rejects_stage_and_destination_races(self):
        import fcntl
        repo = self.scratch / "race source"
        repo.mkdir()
        self._git(repo, "init", "-q", "-b", "main")
        for i in range(16):
            write_file(repo / f"outer/files/{i:02}", bytes([i]) * 8192)
        self._commit(repo, "one private group")
        with (repo / "outer/files/00").open("rb") as src, (self.scratch / "probe").open("wb") as out:
            try:
                fcntl.ioctl(out, 0x40049409, src.fileno())
            except OSError:
                self.skipTest("filesystem does not support FICLONE")

        # Run the real hash-object, then change the filesystem before
        # returning its genuine hashes. No sleeps or timing assumptions.
        wrapper = self.scratch / "bin/git"
        write_file(wrapper, b"""#!/bin/sh
set -eu
if [ "$1" != hash-object ]; then exec "$REAL_GIT" "$@"; fi
"$REAL_GIT" "$@"
case "$INJECT" in
    edit) printf changed > siblings-0/00 ;;
    extra) printf extra > siblings-0/unexpected ;;
    collision) mkdir -p "$DEST/outer/files"; printf keep > "$DEST/outer/files/00" ;;
    symlink) ln -s "$OUTSIDE" "$DEST/outer" ;;
esac
printf yes > "$TRIGGER"
""")
        wrapper.chmod(0o755)
        outside = self.scratch / "outside"
        outside.mkdir()
        for case in ("edit", "extra", "collision", "symlink"):
            with self.subTest(case=case):
                dest = self.scratch / case
                trigger = self.scratch / (case + "-trigger")
                env = dict(self.env, REAL_GIT=self.git_bin, TRIGGER=str(trigger), DEST=str(dest),
                           OUTSIDE=str(outside), INJECT=case, PATH=f"{wrapper.parent}:{self.env['PATH']}")
                result = self._bt_proc(repo, "add", dest, "--linked", env=env)
                self.assertTrue(trigger.exists(), self._diag("bloodtrees", result))
                self._assert_failed(result)
                self.assertFalse((dest / "outer/files/unexpected").exists())
                self.assertFalse((dest / "outer/files/01").exists())
                self.assertEqual(list(outside.iterdir()), [])
                if case == "collision":
                    self.assertEqual((dest / "outer/files/00").read_bytes(), b"keep")
                self.assertEqual(self._git(repo, "status", "--porcelain"), "")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux grouped metadata")
    def test_grouped_sizes_do_not_clone_through_symlinked_parent(self):
        # Even byte-identical files outside the source must not be donors.
        import fcntl
        repo = self.scratch / "symlinked parent source"
        repo.mkdir()
        self._git(repo, "init", "-q", "-b", "main")
        leaves = [f"f{i:02}" for i in range(8)]
        leaves[3] = "f 03"
        expected = {}
        for group, parent in enumerate(("data", "data2", "data22")):
            for i, leaf in enumerate(leaves):
                expected[f"{parent}/{leaf}"] = bytes([group * 16 + i + 1]) * 8192
        for rel, data in expected.items():
            write_file(repo / rel, data)
        self._commit(repo, "three similarly named parents")
        with (repo / "data/f00").open("rb") as src, (self.scratch / "clone probe").open("wb") as out:
            try:
                fcntl.ioctl(out, 0x40049409, src.fileno())  # Linux FICLONE
            except OSError:
                self.skipTest("filesystem does not support FICLONE")

        outside = self.scratch / "outside data2"
        (repo / "data2").rename(outside)
        outside_before = {p.name: (p.read_bytes(), p.stat().st_ino) for p in outside.iterdir()}

        os.symlink(outside, repo / "data2", target_is_directory=True)
        (repo / "data22/f07").rename(repo / "data22/f07-renamed")
        dirty = self._git(repo, "status", "--porcelain=v1", "--untracked-files=all")
        self.assertIn("data2", dirty)
        self.assertIn("data22/f07", dirty)

        dest = self.scratch / "grouped checkout"
        report = self._bt(repo, "add", dest, "--linked")
        # data (8) and data22 minus the renamed file (7) clone; none of
        # data2's eight matching outside files do.
        self.assertIn("15/24 paths cloned", report)
        self.assertNotIn("from other paths", report)
        self.assertEqual(self._git(dest, "status", "--porcelain", "--ignored"), "")
        for rel, data in expected.items():
            target = dest / rel
            self.assertEqual(target.read_bytes(), data, rel)
            self.assertFalse(target.is_symlink(), rel)
            self.assertEqual(target.stat().st_nlink, 1, rel)
        self.assertFalse((dest / "data2").is_symlink())
        self.assertFalse((dest / "data22/f07-renamed").exists())
        for leaf in leaves:
            self.assertNotEqual((dest / "data2" / leaf).stat().st_ino,
                                (outside / leaf).stat().st_ino, leaf)

        self.assertEqual({p.name: (p.read_bytes(), p.stat().st_ino) for p in outside.iterdir()},
                         outside_before)
        self.assertTrue((repo / "data2").is_symlink())
        self.assertEqual(os.readlink(repo / "data2"), str(outside))
        self.assertEqual((repo / "data22/f07-renamed").read_bytes(), expected["data22/f07"])
        self.assertEqual(self._git(repo, "status", "--porcelain=v1", "--untracked-files=all"), dirty)

    @unittest.skipUnless(POSIX, "POSIX shell filter")
    def test_noninvertible_filter_does_not_report_clean_creation(self):
        repo = self.scratch / "broken filter"
        repo.mkdir()
        self._git(repo, "init", "-q", "-b", "main")
        write_file(repo / ".gitattributes", b"x filter=broken\n")
        write_file(repo / "x", b"original\n")
        for i in range(257):
            write_file(repo / f"tiny/{i}", b"tiny\n")
        self._commit(repo, "filter fixture")
        self._git(repo, "config", "filter.broken.smudge", "sed 's/^/unexpected:/'")
        self._git(repo, "config", "filter.broken.clean", "cat")
        for name, flags in [("auto", []), ("copy", ["--copy"])]:
            dest = self.scratch / name
            result = self._bt_proc(repo, "add", dest, "--linked", *flags)
            self._assert_failed(result)
            self.assertIn("git diff", result.stderr)
            self.assertIn(" M x", self._git(dest, "status", "--porcelain"))
            self.assertEqual((repo / "x").read_bytes(), b"original\n")

    def test_add_refuses_existing_destinations_without_touching_them(self):
        before = self._source_snapshot()
        empty = self.scratch / "existing empty destination"
        empty.mkdir()
        self._assert_failed(self._bt_proc(self.source, "add", str(empty)))
        self.assertEqual(list(empty.iterdir()), [])
        kept = self.scratch / "existing populated destination"
        kept.mkdir()
        sentinel = kept / "keep.txt"
        write_file(sentinel, b"keep me\n")
        self._assert_failed(self._bt_proc(self.source, "add", str(kept)))
        self.assertEqual({p.name for p in kept.iterdir()}, {"keep.txt"})
        self.assertEqual(sentinel.read_bytes(), b"keep me\n")
        existing_file = self.scratch / "existing file destination"
        write_file(existing_file, b"existing bytes\n")
        self._assert_failed(self._bt_proc(self.source, "add", str(existing_file)))
        self.assertTrue(existing_file.is_file())
        self.assertEqual(existing_file.read_bytes(), b"existing bytes\n")
        self.assertEqual(self._source_snapshot(), before)

    def test_invalid_ref_fails_without_partial_checkout(self):
        before = self._source_snapshot()
        dest = self.scratch / "invalid ref checkout"
        self._assert_failed(
            self._bt_proc(self.source, "add", str(dest), "refs/heads/no-such-journey-ref")
        )
        if dest.exists():
            self.assertFalse((dest / ".git").exists())
            self.assertEqual(list(dest.iterdir()), [])
        self.assertEqual(self._source_snapshot(), before)

    def test_concurrent_duplicate_add_yields_one_valid_checkout(self):
        before = self._source_snapshot()
        dest = self.scratch / "raced checkout"
        procs = [
            subprocess.Popen([str(self.binary), "add", str(dest)], cwd=str(self.source),
                             env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, encoding="utf-8", errors="replace")
            for _ in range(3)
        ]
        results = []
        try:
            for proc in procs:
                try:
                    out, err = proc.communicate(timeout=TIMEOUT)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.communicate()
                    self.fail("concurrent add timed out")
                results.append((proc.returncode, out, err))
        finally:
            for proc in procs:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=TIMEOUT)
        winners = [row for row in results if row[0] == 0]
        self.assertEqual(len(winners), 1,
                         f"expected one winner, got {[(row[0], row[2]) for row in results]}")
        for code, _, err in results:
            if code != 0:
                self.assertGreater(code, 0, f"losing add crashed ({code}): {err}")
        self._assert_checkout(dest, self.head, self.head_files, detached=True)
        self.assertEqual(self._source_snapshot(), before)

    def test_run_sets_out_under_git_and_preserves_exit_code_and_args(self):
        before = self._source_snapshot()
        dest = self.scratch / "run checkout"
        self._bt(self.source, "add", str(dest))
        self._assert_checkout(dest, self.head, self.head_files, detached=True)
        probe = self.scratch / "run_probe.py"
        write_file(probe, RUN_PROBE.encode())
        args = ["arg with spaces", "--flag", "--", "tail"]
        for code in (0, 7):
            result = self.scratch / f"run-result-{code}.json"
            env = dict(self.env)
            env["BLOODTREES_OUT"] = str(self.scratch / "ambient-out")
            proc = self._bt_proc(dest, "run", "--", sys.executable, str(probe),
                                 str(result), str(code), *args, env=env)
            self.assertEqual(proc.returncode, code, self._diag("bloodtrees", proc))
            data = json.loads(result.read_text(encoding="utf-8"))
            self.assertEqual(data["args"], args)
            self._assert_out_under_git(dest, data["out"])
        self.assertEqual(self._source_snapshot(), before)

    def test_lean_cargo_is_an_explicit_child_setting(self):
        dest = self.scratch / "cargo checkout"
        self._bt(self.source, "add", dest, "--linked")
        env = dict(self.env, CARGO_INCREMENTAL="1", CARGO_PROFILE_DEV_DEBUG="2",
                   CARGO_PROFILE_RELEASE_DEBUG="1")
        probe = """\
import json, os, sys
keys = ["CARGO_INCREMENTAL", "CARGO_PROFILE_DEV_DEBUG", "CARGO_PROFILE_RELEASE_DEBUG",
        "CARGO_TARGET_DIR", "BLOODTREES_OUT"]
print(json.dumps([[os.environ[k] for k in keys], sys.argv[1:]]))
raise SystemExit(17)
"""
        for flags, expected in ((["--lean-cargo"], ["0", "0"]), ([], ["1", "2"])):
            proc = self._bt_proc(dest, "run", *flags, "--", sys.executable, "-c", probe,
                                 "--lean-cargo", "two words", env=env)
            self.assertEqual(proc.returncode, 17, self._diag("bloodtrees", proc))
            settings, args = json.loads(proc.stdout)
            self.assertEqual(args, ["--lean-cargo", "two words"])
            self.assertEqual(settings[:3], [*expected, "1"])
            self.assertEqual(Path(settings[3]), Path(settings[4]) / "cargo")
        for invalid in (["--lean-cargo", "--"], ["--lean-cargo", "cargo", "build"],
                        ["--lean-cargo", "--lean-cargo", "--", sys.executable, "-c", "pass"]):
            self.assertNotEqual(self._bt_proc(dest, "run", *invalid).returncode, 0)

    def test_clean_preview_and_apply_remove_only_generated_outputs(self):
        before = self._source_snapshot()
        dest = self.scratch / "clean checkout"
        self._bt(self.source, "add", str(dest))
        self._assert_checkout(dest, self.head, self.head_files, detached=True)
        worktree_keep = dest / "unrelated note.txt"
        write_file(worktree_keep, b"keep worktree\n")
        git_keep = dest / ".git" / "unrelated-keep.txt"
        write_file(git_keep, b"keep git\n")
        probe = self.scratch / "clean_probe.py"
        write_file(probe, CLEAN_PROBE.encode())
        result = self.scratch / "clean-run.json"
        env = dict(self.env)
        env["BLOODTREES_OUT"] = str(self.scratch / "ambient-out")
        proc = self._bt_proc(dest, "run", "--", sys.executable, str(probe), str(result), env=env)
        self.assertEqual(proc.returncode, 0, self._diag("bloodtrees", proc))
        out = self._assert_out_under_git(dest, json.loads(result.read_text(encoding="utf-8"))["out"])
        generated = {
            out / "artifact.bin": b"generated artifact\n",
            out / "nested" / "cache.bin": b"generated cache\n",
        }
        for path, payload in generated.items():
            self.assertEqual(path.read_bytes(), payload)
        inside_keep = out / "unrelated-inside-output.txt"
        write_file(inside_keep, b"keep output sibling\n")
        keeps = {
            out / "incremental" / "session.lock": b"",
            worktree_keep: b"keep worktree\n",
            git_keep: b"keep git\n",
            inside_keep: b"keep output sibling\n",
        }
        self._bt(dest, "clean")
        for path, payload in {**generated, **keeps}.items():
            self.assertEqual(path.read_bytes(), payload)
        self._bt(dest, "clean", "--apply")
        for path in generated:
            self.assertFalse(os.path.lexists(path), f"generated file remains: {path}")
        for path, payload in keeps.items():
            self.assertTrue(path.is_file(), f"unrelated file removed: {path}")
            self.assertEqual(path.read_bytes(), payload)
        self._assert_worktree(dest, self.head_files, exact=False)
        self._git(dest, "diff", "--quiet", "HEAD")
        self.assertEqual(self._source_snapshot(), before)

    def test_unchanged_build_preserves_manifest_and_unmanaged_files(self):
        dest = self.scratch / "rebuild"
        self._bt(self.source, "add", dest)
        out = dest / ".git/bloodtrees/build"
        record = out.parent / "outputs.json"
        self._bt(dest, "run", "--", sys.executable, "-Bc",
                 'import pathlib,os; (pathlib.Path(os.environ["BLOODTREES_OUT"])/"out").write_bytes(b"object")')
        (out / "personal").write_bytes(b"keep")
        contents = record.read_bytes()
        before = record.stat()
        self._bt(dest, "run", "--", sys.executable, "-Bc", "pass")
        self.assertTrue(os.path.samestat(before, record.stat()))
        self.assertEqual(record.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertEqual(record.read_bytes(), contents)
        # One missing output and one new one must not cancel each other out.
        self._bt(dest, "run", "--", sys.executable, "-Bc",
                 'import pathlib,os; d=pathlib.Path(os.environ["BLOODTREES_OUT"]); '
                 '(d/"out").rename(d/"replacement")')
        self.assertNotEqual(record.read_bytes(), contents)
        self.assertIn("1 files, 6 logical bytes", self._bt(dest, "clean", "--apply"))
        self.assertFalse((out / "replacement").exists())
        self.assertFalse(record.exists())
        self.assertEqual((out / "personal").read_bytes(), b"keep")
        self.assertIn("0 files", self._bt(dest, "clean", "--apply"))

    def test_build_does_not_overwrite_replaced_manifest(self):
        dest = self.scratch / "changed manifest"
        self._bt(self.source, "add", dest)
        state = dest / ".git/bloodtrees"
        self._bt(dest, "run", "--", sys.executable, "-Bc",
                 'import pathlib,os; (pathlib.Path(os.environ["BLOODTREES_OUT"])/"out").touch()')
        record = state / "outputs.json"
        before = record.read_bytes()
        proc = self._bt_proc(dest, "run", "--", sys.executable, "-Bc", """
import os, pathlib
d = pathlib.Path(os.environ["BLOODTREES_OUT"])
manifest = d.parent / "outputs.json"
manifest.rename(d.parent / "saved")
manifest.write_bytes(b"[]")
(d / "extra").write_bytes(b"work")
""")
        self.assertIn("manifest changed", proc.stderr)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual((state / "saved").read_bytes(), before)
        self.assertEqual(record.read_bytes(), b"[]")
        self.assertEqual((state / "build/extra").read_bytes(), b"work")

    @unittest.skipUnless(POSIX, "requires POSIX inode and link counts")
    def test_cleanup_counts_only_the_last_managed_link(self):
        dest = self.scratch / "build links"
        self._bt(self.source, "add", dest, "--linked")
        probe = """\
from pathlib import Path
import os
out = Path(os.environ["BLOODTREES_OUT"])
(out / "binary").write_bytes(b"a" * 16384)
os.link(out / "binary", out / "binary-alias")
(out / "published").write_bytes(b"b" * 4096)
os.link(out / "published", "keep")
(out / "single").write_bytes(b"c")
"""
        self._bt(dest, "run", "--", sys.executable, "-B", "-c", probe)
        preview = self._bt(dest, "clean").splitlines()[0]
        self.assertIn("4 files, 16385 logical bytes", preview)
        self.assertIn(preview, self._bt(dest, "status"))
        removed = self._bt(dest, "clean", "--apply")
        self.assertEqual(removed.strip(), preview.replace("Reclaimable:", "Removed:"))
        self.assertEqual((dest / "keep").read_bytes(), b"b" * 4096)
        self.assertEqual((dest / "keep").stat().st_nlink, 1)

    def test_build_does_not_manage_redirects(self):
        dest = self.scratch / "redirect"
        self._bt(self.source, "add", dest)
        state = dest / ".git/bloodtrees"
        out = state / "build"
        record = state / "outputs.json"
        self._bt(dest, "run", "--", sys.executable, "-Bc", """
import os, pathlib
out = pathlib.Path(os.environ["BLOODTREES_OUT"])
(out / "dir").mkdir()
(out / "dir/note").write_bytes(b"product")
if os.name == "posix":
    (out / "link").symlink_to(out / "dir/note")
    (out / "dangling").symlink_to(out / "absent")
""")
        self.assertEqual(len(json.loads(record.read_bytes())), 1)
        outside = dest / "outside"
        (out / "dir").rename(outside)
        if POSIX:
            (out / "dir").symlink_to(outside, target_is_directory=True)
        else:
            subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", out / "dir", outside],
                           cwd=dest, env=self.env, check=True, timeout=TIMEOUT)
        proc = self._bt_proc(dest, "clean", "--apply")
        self.assertEqual((outside / "note").read_bytes(), b"product")
        if proc.returncode == 0:
            self.assertIn("0 files", proc.stdout)
        else:
            self.assertIn("bloodtrees:", proc.stderr)
        if POSIX:
            self.assertTrue((out / "link").is_symlink())
            self.assertTrue((out / "dangling").is_symlink())
            self.assertFalse(record.exists())
            record.symlink_to(state / "missing")
            proc = self._bt_proc(dest, "run", "--", sys.executable, "-Bc", "pass")
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("invalid build manifest", proc.stderr)
            self.assertFalse((state / "missing").exists())

    def test_busy_checkout_and_modified_artifacts_are_protected(self):
        dest = self.scratch / "busy"
        self._bt(self.source, "add", dest)
        probe = """\
from pathlib import Path
import os, subprocess, sys
out = Path(os.environ["BLOODTREES_OUT"])
(out / "edited").write_bytes(b"one")
(out / "discard").write_bytes(b"two")
busy = subprocess.run([sys.argv[1], "clean", "--apply"], timeout=20)
if busy.returncode == 0:
    raise SystemExit("cleanup ran concurrently with build")
"""
        subprocess.run([self.binary, "run", "--", sys.executable, "-", self.binary],
                       cwd=dest, input=probe, env=self.env, text=True, check=True, timeout=TIMEOUT)
        out = dest / ".git/bloodtrees/build"
        self.assertEqual((out / "edited").read_bytes(), b"one")
        (out / "edited").write_bytes(b"my edits")
        if POSIX:
            (out / "link").symlink_to(self.source)
        self._bt(dest, "clean", "--apply")
        self.assertFalse((out / "discard").exists())
        self.assertEqual((out / "edited").read_bytes(), b"my edits")
        self.assertEqual((self.source / "tracked.txt").read_bytes(), DIRTY_TRACKED)

    def test_build_ownership_survives_a_directory_rename(self):
        dest = self.scratch / "before"
        self._bt(self.source, "add", dest)
        self._bt(dest, "run", "--", sys.executable, "-c",
                 'import os,pathlib; (pathlib.Path(os.environ["BLOODTREES_OUT"])/"out").write_text("build")')
        moved = dest.rename(self.scratch / "after")
        artifact = moved / ".git/bloodtrees/build/out"
        self.assertEqual(artifact.read_text(), "build")
        self._bt(moved, "clean", "--apply")
        self.assertFalse(artifact.exists())

    def test_moved_blobs_are_verified_before_reuse(self):
        blobs = {f"before/{i}.bin": bytes([i, 0]) * (1024 * 1024) for i in range(5)}
        for name, data in blobs.items():
            write_file(self.source / name, data)
        old = self._commit(self.source, "assets")
        (self.source / "before").rename(self.source / "after")
        self._commit(self.source, "move assets")
        # The source index still advertises the original ID of this file.
        write_file(self.source / "after/2.bin", b"private" * 300000)
        dest = self.scratch / "old names"
        report = self._bt(self.source, "add", dest, old, "--linked")
        for name, data in blobs.items():
            self.assertEqual((dest / name).read_bytes(), data)
        self.assertEqual(self._git(dest, "status", "--porcelain"), "")
        self.assertFalse((dest / "after").exists())
        self.assertEqual((self.source / "after/2.bin").read_bytes(), b"private" * 300000)
        if sys.platform.startswith("linux"):
            import fcntl
            with (self.source / "after/0.bin").open("rb") as src, (self.scratch / "probe").open("wb") as out:
                try:
                    fcntl.ioctl(out, 0x40049409, src.fileno())
                except OSError:
                    return
            self.assertIn("4 from other paths", report)

    def test_mixed_case_eol_uses_configured_checkout_bytes(self):
        write_file(self.source / ".gitattributes", b"root.txt text\n")
        self._commit(self.source, "text attribute")
        cfg = self.scratch / "crlf.gitconfig"
        cfg.write_text("[core]\n    autocrlf = false\n    eol = CRLF\n")
        dest = self.scratch / "configured"
        self._bt(self.source, "add", dest, env=dict(self.env, GIT_CONFIG_GLOBAL=str(cfg)))
        self.assertEqual((dest / "root.txt").read_bytes(), b"root data\r\n")

    @unittest.skipUnless(POSIX, "POSIX shell filter")
    def test_filter_names_that_look_like_missing_attributes(self):
        write_file(self.source / ".gitattributes", b"root.txt filter=unset\nalpha/one.txt filter=unspecified\n")
        self._commit(self.source, "literal filter names")
        for driver in ("unset", "unspecified"):
            key = f"filter.{driver}"
            self._git(self.source, "config", key + ".smudge", f"sed 's/^/{driver}:/'")
            self._git(self.source, "config", key + ".clean",
                      f"while read -r line; do case $line in {driver}:*) echo \"${{line#{driver}:}}\";; *) exit 1;; esac; done")
            self._git(self.source, "config", key + ".required", "true")
        dest = self.scratch / "filtered"
        self._bt(self.source, "add", dest, "--linked")
        self.assertEqual((dest / "root.txt").read_bytes(), b"unset:root data\n")
        self.assertEqual((dest / "alpha/one.txt").read_bytes(), b"unspecified:alpha one\n")
        self.assertEqual(self._git(dest, "status", "--porcelain"), "")

    def test_windows_newlines_do_not_corrupt_binary_or_force_text_to_lf(self):
        binary = b"\x00\n\xff" * 32768
        write_file(self.source / "binary.dat", binary)
        write_file(self.source / ".gitattributes", b"binary.dat text=auto\n")
        self._git(self.source, "add", "--", ".gitattributes", "binary.dat")
        self._git(self.source, "commit", "-qm", "binary", env=self.commit_env)
        cfg = self.scratch / "auto.gitconfig"
        cfg.write_text("[core]\n    autocrlf = true\n")
        env = dict(self.env, GIT_CONFIG_GLOBAL=str(cfg))
        dest = self.scratch / "auto"
        self._bt(self.source, "add", dest, env=env)
        self.assertEqual((dest / "binary.dat").read_bytes(), binary)
        self.assertEqual((dest / "root.txt").read_bytes(), b"root data\r\n")
        self.assertEqual(self._git(dest, "status", "--porcelain", env=env), "")
        # Probe the same filesystem, not just the OS name.
        if sys.platform.startswith("linux"):
            import fcntl
            with (self.source / "binary.dat").open("rb") as src, (self.scratch / "clone").open("wb") as out:
                try:
                    fcntl.ioctl(out, 0x40049409, src.fileno())  # Linux FICLONE
                except OSError:
                    return
            self.assertRegex(self._bt(dest, "status"), r"At creation: [1-9]\d*/")


def main(argv: list[str] | None = None) -> int:
    global BINARY, GIT_BIN, SCRATCH_ROOT
    parser = argparse.ArgumentParser(
        description="Run black-box journey tests against a native bloodtrees binary."
    )
    parser.add_argument("binary", type=Path, help="path to the bloodtrees executable")
    args = parser.parse_args(argv)
    binary = args.binary.resolve()
    if not binary.is_file():
        parser.error(f"binary does not exist or is not a file: {binary}")
    if POSIX and not os.access(binary, os.X_OK):
        parser.error(f"binary is not executable: {binary}")
    git_bin = shutil.which("git")
    if git_bin is None:
        parser.error("git executable not found on PATH")
    BINARY, GIT_BIN = binary, git_bin
    SCRATCH_ROOT = Path(tempfile.mkdtemp(prefix="bloodtrees-journey-"))
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(JourneyTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"Retained scratch fixtures: {SCRATCH_ROOT}", file=sys.stderr)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
