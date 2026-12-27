#!/usr/bin/env python3
"""Linux: hand the filesystem to another writer at deterministic cleanup boundaries."""
import os
from pathlib import Path
import select
import shlex
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bench"))
from run import ENV, require, run


# Only signal and wait; Python controls each fixture mutation. The runner
# starts a new CLI with private pipes and a full path to one generated file.
BARRIER = r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static void stop_at(const char *point) {
    int saved = errno;
    static int stopped;
    if (!stopped && !strcmp(getenv("BT_POINT"), point)) {
        stopped = 1;
        char c;
        if (write(2, "ready\n", 6) != 6 || read(0, &c, 1) != 1) _exit(91);
        if (c == 'x') _exit(92);
    }
    errno = saved;
}

int lstat(const char *path, struct stat *st) {
    int (*real)(const char *, struct stat *) = dlsym(RTLD_NEXT, "lstat");
    int rc = real(path, st);
    const char *target = getenv("BT_ITEM");
    if (!rc && target && !strcmp(path, target)) stop_at("inventory");
    return rc;
}

static void publishing(const char *dest) {
    const char *leaf = strrchr(dest, '/');
    if (!strcmp(leaf ? leaf + 1 : dest, "outputs.json")) stop_at("publish");
}

int rename(const char *name, const char *to) {
    int (*real)(const char *, const char *) = dlsym(RTLD_NEXT, "rename");
    publishing(to);
    return real(name, to);
}

int renameat(int a, const char *name, int b, const char *to) {
    int (*real)(int, const char *, int, const char *) = dlsym(RTLD_NEXT, "renameat");
    publishing(to);
    return real(a, name, b, to);
}

int renameat2(int a, const char *name, int b, const char *to, unsigned flags) {
    int (*real)(int, const char *, int, const char *, unsigned) = dlsym(RTLD_NEXT, "renameat2");
    publishing(to);
    int claim = getenv("BT_POINT") && !strcmp(name, "note") && !strcmp(to, "clean-pending");
    if (claim) stop_at("claim");
    int rc = real(a, name, b, to, flags);
    if (claim && !rc) stop_at("claimed");
    return rc;
}
"""


def exercise(binary, root, barrier, case, point="inventory"):
    repo = root / case
    run(root, "git", "init", "-q", "-b", "main", repo)
    run(repo, "git", "-c", "user.name=Tests", "-c", "user.email=test@example.invalid",
        "commit", "--allow-empty", "-qm", "fixture")
    run(repo, binary, "run", "--", sys.executable, "-Bc", """
import os, pathlib
p = pathlib.Path(os.environ['BLOODTREES_OUT']) / 'dir'
p.mkdir()
(p / 'note').write_bytes(b'product')
""")
    state = repo / ".git/bloodtrees"
    out = state / "build"
    item = out / "dir/note"
    saved = state / "saved"
    manifest = state / "outputs.json"
    before = manifest.read_bytes()
    pending = state / "clean-pending"
    external = repo / "outside"
    external.mkdir()
    (external / "note").write_bytes(b"private")
    env = dict(ENV, LD_PRELOAD=str(barrier), BT_POINT=point, BT_ITEM=str(item))

    args = ["clean", "--apply"]
    if point == "publish":
        args = ["run", "--", sys.executable, "-Bc",
                "import os,pathlib; (pathlib.Path(os.environ['BLOODTREES_OUT'])/'extra').touch()"]
    interrupted = case in ("interrupted", "publish-interrupted")
    with subprocess.Popen([binary, *args], cwd=repo, env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        require(select.select([proc.stderr], [], [], 15)[0] and proc.stderr.readline() == b"ready\n",
                f"no handoff for {case}")
        if case == "parent":
            item.parent.rename(saved)
            item.parent.symlink_to(external, target_is_directory=True)
        elif case == "root":
            out.rename(saved)
            out.symlink_to(external, target_is_directory=True)
            (external / "dir").mkdir()
            (external / "dir/note").write_bytes(b"private")
        elif case in ("leaf", "at-claim"):
            item.rename(saved)
            item.write_bytes(b"private")
        elif case in ("edited", "edit-at-claim", "edit-after-claim"):
            if case == "edit-after-claim":
                item = pending
            st = item.stat()
            item.write_bytes(b"private")
            os.utime(item, ns=(st.st_atime_ns, st.st_mtime_ns))
        elif case == "moved-parent":
            item.parent.rename(external / "moved")
        elif case == "moved-root":
            out.rename(external / "moved")
        elif case == "moved-state":
            state.rename(external / "moved")
            manifest = external / "moved/outputs.json"
            pending = external / "moved/clean-pending"
        elif case == "manifest":
            manifest.rename(saved)
            manifest.write_bytes(b"private")
        elif case == "occupied":
            pending.write_bytes(b"private")
        elif case == "interrupted":
            require(pending.read_bytes() == b"product" and not item.exists(), "wrong pending item")
        elif case == "publish-interrupted":
            require(manifest.read_bytes() == before, "manifest truncated before publication")
        else:
            raise ValueError(case)
        _, err = proc.communicate(b"x" if interrupted else b"c", timeout=15)

    require(proc.returncode == (92 if interrupted else 1), f"{case}: {err!r}")
    require(manifest.read_bytes() == (b"private" if case == "manifest" else before), f"{case}: manifest")
    require((external / "note").read_bytes() == b"private", f"{case}: unrelated file")
    if case == "publish-interrupted":
        require("1 files, 7 logical bytes" in run(repo, binary, "clean", "--apply"), "bad retry")
        require((out / "extra").exists() and not item.exists(), "interrupted output was adopted")
    if case in ("parent", "root", "leaf", "at-claim", "edited", "edit-at-claim", "edit-after-claim"):
        item = out / "dir/note"
        require(item.read_bytes() == b"private", f"{case}: lost replacement")
    if case.startswith("moved-"):
        rel = {"moved-parent": "note", "moved-root": "dir/note", "moved-state": "build/dir/note"}[case]
        require((external / "moved" / rel).read_bytes() == b"product", f"{case}: lost moved output")
    if case in ("occupied", "interrupted"):
        keep = b"product" if case == "interrupted" else b"private"
        again = subprocess.run([binary, "clean", "--apply"], cwd=repo, env=ENV, capture_output=True, timeout=15)
        require(again.returncode == 1 and b"clean-pending" in again.stderr, f"unsafe retry: {case}")
        require(pending.read_bytes() == keep and manifest.read_bytes() == before, f"lost recovery: {case}")
    else:
        require(not pending.exists(), f"{case}: pending output left behind")


if __name__ == "__main__":
    exe = Path(sys.argv[1]).resolve(strict=True)
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-clean-")).resolve()
    print("Retained fixture:", root)
    ENV.update(XDG_CONFIG_HOME=str(root / "isolated"))
    source = root / "handoff.c"
    source.write_text(BARRIER)
    barrier = root / "handoff.so"
    run(root, *shlex.split(os.environ.get("CC", "cc")), "-Wall", "-Wextra", "-Werror",
        "-O2", "-shared", "-fPIC", source, "-ldl", "-o", barrier)
    for case in ("parent", "root", "leaf", "edited", "manifest", "occupied"):
        exercise(exe, root, barrier, case)
    for case in ("at-claim", "edit-at-claim", "moved-parent", "moved-root", "moved-state"):
        exercise(exe, root, barrier, case, "claim")
    exercise(exe, root, barrier, "edit-after-claim", "claimed")
    exercise(exe, root, barrier, "interrupted", "claimed")
    exercise(exe, root, barrier, "publish-interrupted", "publish")
    print("ok: redirected paths, replacement, edit, manifest, slot collision, interrupted publication and cleanup, retry")
