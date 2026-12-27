#!/usr/bin/env python3
"""Simulate a late mount replacement without requiring privileges or an actual mount."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pack import ENV, MIN, extent_check, packed, put, repo, require, run, snapshot  # noqa: E402

SHIFT = r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <linux/btrfs.h>
#include <linux/fs.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>

static atomic_int staged;

int ioctl(int fd, unsigned long request, ...) {
    int (*real)(int, unsigned long, ...) = dlsym(RTLD_NEXT, "ioctl");
    va_list args;
    va_start(args, request);
    if (request == FICLONE) {
        int source = va_arg(args, int);
        va_end(args);
        return real(fd, request, source);
    }
    void *p = va_arg(args, void *);
    va_end(args);
    if (request == FIDEDUPERANGE && write(2, "remap\n", 6) != 6) _exit(72);
    int result = real(fd, request, p);
    if (!result && request == BTRFS_IOC_DEFRAG_RANGE) atomic_store(&staged, 1);
    return result;
}

int statx(int fd, const char *name, int flags, unsigned mask, struct statx *s) {
    int (*real)(int, const char *, int, unsigned, struct statx *) = dlsym(RTLD_NEXT, "statx");
    int result = real(fd, name, flags, mask, s);
    if (!result && atomic_load(&staged) && (mask & STATX_MNT_ID) && s->stx_nlink == 2) {
        // Both names now appear under one *different* mount of the original
        // directory. Comparing their IDs only to each other is insufficient.
        if (getenv("MISSING_ID")) s->stx_mask &= ~STATX_MNT_ID;
        else s->stx_mnt_id++;
        if (write(2, "changed\n", 8) != 8) _exit(73);
    }
    return result;
}
"""


def main():
    exe = Path(sys.argv[1]).resolve(strict=True)
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-pack-mount-")).resolve()
    print("Retained fixture:", root)
    require(run(root, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to a Btrfs directory")
    ENV.update(XDG_CONFIG_HOME=str(root / "xdg"), GIT_OPTIONAL_LOCKS="0")
    put(root, "shift.c", SHIFT.encode())
    run(root, "cc", "-fPIC", "-shared", "-O2", "-Wall", "-Wextra", "-Werror", "shift.c", "-ldl", "-o", "shift.so")
    src, linked = root / "primary", root / "linked"
    repo(src)
    run(src, "git", "worktree", "add", "-q", "--detach", linked)
    first = put(linked, "target/binary.ignored", packed("mount", 4 * MIN))
    (linked / "target/twin.ignored").hardlink_to(first)
    extent_check(first, 4 * MIN)
    before = snapshot(root, (src, linked), (src,))
    cmd = [exe, "compact", "--zstd", "--link-pairs", linked, "--apply", "--json"]
    for missing in (False, True):
        env = dict(ENV, LD_PRELOAD=str(root / "shift.so"))
        if missing:
            env["MISSING_ID"] = "1"
        result = subprocess.run(cmd, cwd=src, env=env, timeout=60, capture_output=True, text=True)
        events = result.stderr.splitlines()
        require("changed" in events and "remap" not in events, result.stderr)
        doc = json.loads(result.stdout)
        require(result.returncode == 1 and not doc["complete"] and not doc["files"] and doc["unavailable"] == 1, doc)
        require(snapshot(root, (src, linked), (src,)) == before, "mount change affected original files")
    require(json.loads(run(src, *cmd))["files"] == 1, "no successful control")
    extent_check(first, 4 * MIN, True)
    print("ok: changed and unavailable mount IDs stopped before remap, control compressed")


if __name__ == "__main__":
    main()
