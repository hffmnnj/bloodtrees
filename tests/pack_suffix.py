#!/usr/bin/env python3
"""Make successful Btrfs compression calls leave a shared suffix. Retain fixtures."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pack import ENV, M, extent_check, packed, put, repo, require, run, snapshot  # noqa: E402


# A single request may return success after doing only part of the work.
# Shorten the request, not the data. All remaps still run in the real kernel.
LIMIT = r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <linux/btrfs.h>
#include <linux/fs.h>
#include <stdarg.h>
#include <stdlib.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>

static int (*real_ioctl)(int, unsigned long, ...);
static unsigned long long offset;
int ioctl(int fd, unsigned long request, ...) {
    if (!real_ioctl) real_ioctl = dlsym(RTLD_NEXT, "ioctl");
    va_list args;
    va_start(args, request);
    if (request == FICLONE) {
        int src = va_arg(args, int);
        va_end(args);
        return real_ioctl(fd, request, src);
    }
    void *arg = va_arg(args, void *);
    va_end(args);
    if (request != BTRFS_IOC_DEFRAG_RANGE) return real_ioctl(fd, request, arg);
    struct stat st;
    struct btrfs_ioctl_defrag_range_args range = *(struct btrfs_ioctl_defrag_range_args *)arg;
    if (fstat(fd, &st) || st.st_nlink || !S_ISREG(st.st_mode) || range.start != offset ||
        range.len > (unsigned long long)st.st_size - offset) _exit(81);
    if (offset && getenv("NO_PROGRESS")) {
        if (write(2, "stalled\n", 8) != 8) _exit(82);
        return 0;
    }
    if (range.len > 262144) range.len = 262144;
    int rc = real_ioctl(fd, request, &range);
    if (!rc) {
        offset += range.len;
        if (write(2, "piece\n", 6) != 6) _exit(83);
    }
    return rc;
}
"""


def main():
    binary = Path(sys.argv[1]).resolve(strict=True)
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-pack-tail-")).resolve()
    print("Retained fixture:", root)
    require(run(root, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to a Btrfs directory")
    ENV.update(XDG_CONFIG_HOME=str(root / "xdg"), GIT_OPTIONAL_LOCKS="0")
    (root / "limit.c").write_text(LIMIT)
    run(root, "cc", "-Wall", "-Werror", "-fPIC", "-shared", "limit.c", "-ldl", "-o", "limit.so")
    src, tree = root / "src", root / "linked"
    repo(src)
    run(src, "git", "worktree", "add", "--detach", "-q", tree)
    data = packed("short-success", 9 * M + 32713)
    target = put(tree, "build/output.ignored", data)
    extent_check(target, len(data))
    before = snapshot(root, (src, tree), (src,))
    cmd = [binary, "compact", "--zstd", tree, "--apply", "--json"]
    for stall in (True, False):
        env = dict(ENV, LD_PRELOAD=str(root / "limit.so"))
        if stall:
            env["NO_PROGRESS"] = "1"
        result = subprocess.run(cmd, env=env, cwd=src, text=True, capture_output=True, timeout=30)
        doc = json.loads(result.stdout)
        require(doc["apply"] and doc["candidates"] == 1, doc)
        if stall:
            require(result.returncode == 1 and not doc["complete"] and doc["unavailable"] == 1, doc)
            require(result.stderr.count("stalled\n") == 1, result.stderr)
            require(before == snapshot(root, (src, tree), (src,)), "stalled compression changed the original")
        else:
            require(result.returncode == 0 and doc["complete"] and doc["files"] == 1, (doc, result.stderr))
            require(result.stderr.count("piece\n") == 37, result.stderr)
            extent_check(target, len(data), True)
            after = snapshot(root, (src, tree), (src,))
            key = str(target.relative_to(root))
            require(before[0][key][:3] == after[0][key][:3] and before[1:] == after[1:], "file or Git changed")
    print("ok: successful short compression, partial EOF, no-progress refusal, metadata and Git state")


if __name__ == "__main__":
    main()
