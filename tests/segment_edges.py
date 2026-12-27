#!/usr/bin/env python3
"""Late Git changes, merged FIEMAP replies and a later shared donor."""

import json
import os
import resource
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pack import ENV, MIN, extent_check, put, repo, require, run, snapshot  # noqa: E402
from segments import blob, distinct_units, private_units, shared_unit  # noqa: E402

# Scope the synthetic responses to a single known descriptor identity.
# The kernel handles all real comparisons and writes.
PROBE = r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <linux/fiemap.h>
#include <linux/fs.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>
static int watched(int fd) {
    struct stat st;
    const char *id = getenv("WATCH");
    return id && !fstat(fd, &st) && st.st_ino == strtoull(id, NULL, 10);
}
int ioctl(int fd, unsigned long req, ...) {
    int (*real)(int, unsigned long, ...) = dlsym(RTLD_NEXT, "ioctl");
    va_list args;
    va_start(args, req);
    void *arg = va_arg(args, void *);
    va_end(args);
    if (req == FIDEDUPERANGE && write(2, "remap\n", 6) != 6) _exit(83);
    int rc = real(fd, req, arg);
    if (rc || req != FS_IOC_FIEMAP || !watched(fd)) return rc;
    struct fiemap *map = arg;
    if (map->fm_start || !map->fm_mapped_extents) return rc;
    if (map->fm_length == 1) {
        if (write(2, "narrow\n", 7) != 7) _exit(84);
        if (getenv("DENY")) { errno = EIO; return -1; }
    } else if (map->fm_length >= 262144) {
        // Btrfs sometimes returns one record for two adjacent 128 KiB
        // compressed units. A one-byte query still reports one unit.
        map->fm_mapped_extents = 1;
        map->fm_extents[0].fe_length = 262144 + (getenv("TAIL") ? 32768 : 0);
        map->fm_extents[0].fe_flags = FIEMAP_EXTENT_ENCODED;
        if (write(2, "combined\n", 9) != 9) _exit(85);
    }
    return rc;
}
"""


def main():
    binary = Path(sys.argv[1]).resolve(strict=True)
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-segment-edges-")).resolve()
    print("Retained fixture:", root)
    require(run(root, "stat", "-f", "-c", "%T", ".") == "btrfs", "use a Btrfs TMPDIR")
    ENV.update(XDG_CONFIG_HOME=str(root / "xdg"), GIT_OPTIONAL_LOCKS="0")
    src, a, b, c = [root / name for name in ("primary", "a", "b", "c")]
    repo(src)
    for tree in (a, b, c):
        run(src, "git", "worktree", "add", "-q", "--detach", tree)
    put(root, "probe.c", PROBE.encode())
    run(root, "cc", "-Wall", "-Wextra", "-Werror", "-O2", "-shared", "-fPIC", "probe.c", "-o", "probe.so", "-ldl")
    wrapper = put(root, "bin/git", b"""#!/bin/sh
set -eu
case " $* " in
  *" ls-files "*) if test "$PWD" = "$FIRST" && ! mkdir "$ONCE" 2>/dev/null; then
    "$REAL" -C "$CHANGE" add -f -- build/next.ignored
  fi ;;
esac
exec "$REAL" "$@"
""", 0o755)
    paths = []
    # The later build is longer. A moved unit in that file must not match at another offset.
    data = [blob("x", "y", "end"), blob("x", "y", tail="tail"), blob("x", "y", "third", "x")]
    for tree, contents in zip((a, b, c), data, strict=True):
        p = put(tree, "target/result.ignored", contents)
        extent_check(p, p.stat().st_size)
        paths.append(p)
    x, y, z = paths
    tools = [binary, "compact"]
    packed = json.loads(run(src, *tools, "--zstd", a, b, c, "--json", "--apply"))
    require(packed["files"] == 3 and not packed["reused_files"], packed)
    for p in paths:
        private_units(p, p.stat().st_size // MIN, tail=p == y)
    cmd = [*tools, "--segments", a, b, c, "--json"]
    # The reservation crosses logical EOF. It isn't data to match and
    # must not fail an unrelated preview. Bound the worker's stack too.
    large = put(b, "build/reserved.ignored", b"x" * MIN)
    run(b, "fallocate", "--keep-size", "-l", "5M", large)
    os.truncate(large, MIN + 49152)

    def limit_stack():
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_STACK, (131072, 131072))

    small = subprocess.check_output(cmd, cwd=src, env=ENV, timeout=60, preexec_fn=limit_stack)
    require(json.loads(small)["segments"] == 4, "unexpected matches with a 128 KiB stack")
    before = snapshot(root, (src, a, b, c), (src,))
    env = dict(ENV, LD_PRELOAD=str(root / "probe.so"), WATCH=str(y.stat().st_ino))
    for tail, fail in ((False, False), (False, True), (True, False), (True, True)):
        options = ["--apply"] if fail else []
        test_env = dict(env)
        if fail:
            test_env["DENY"] = "1"
        if tail:
            test_env["TAIL"] = "1"
        result = subprocess.run([*cmd, *options], cwd=src, text=True, capture_output=True, timeout=60,
                                env=test_env)
        doc = json.loads(result.stdout)
        events = result.stderr.splitlines()
        require("combined" in events and "narrow" in events and "remap" not in events, (events, doc))
        require(result.returncode == int(fail) and doc["complete"] is not fail, doc)
        require(doc["segments"] == (0 if fail else 4) and doc["unavailable"] == int(fail), doc)
        require(snapshot(root, (src, a, b, c), (src,)) == before, "merged test changed data")

    # Share two units, then name a private file before both shared copies.
    # The shared copies must supply both regions, not become destinations.
    def share(*trees):
        doc = json.loads(run(src, *tools, "--segments", *trees, "--json", "--apply"))
        require(doc["complete"] and doc["segments"] == 2 and doc["files"] == 1, doc)
        return [row["segments"] for row in doc["worktrees"]]

    require(share(a, b) == [0, 2], "wrong first destination")
    for i in (0, 1):
        shared_unit(x, y, i)
    require(share(c, a, b) == [2, 0, 0], "did not prefer a previously shared donor")
    for i in (0, 1):
        shared_unit(x, z, i)
    distinct_units(x, z, 2)
    require(not json.loads(run(src, *cmd))["segments"], "repeat offered shared units")

    # On a new pair of candidates, stage the *later* destination after
    # discovery. No remap, even in an earlier still-eligible tree.
    for tree, key in zip((a, b, c), ("a", "b", "c"), strict=True):
        other = put(tree, "build/next.ignored", blob("stage", key))
        extent_check(other, 2 * MIN)
    require(json.loads(run(src, *tools, "--zstd", a, b, c, "--json", "--apply"))["files"] == 3, "setup")
    # The second listing of each worktree starts only after discovery.
    # First stage a later destination. Then stage the first donor while
    # another checkout is in preflight, *after* the donor's second listing.
    for trigger, change in ((a, c), (b, a)):
        later = dict(ENV, PATH=f"{wrapper.parent}:{ENV['PATH']}", REAL=shutil.which("git"),
                     FIRST=str(trigger), CHANGE=str(change), ONCE=str(root / f"seen-{trigger.name}"))
        result = subprocess.run([*cmd, "--apply"], cwd=src, env=later, capture_output=True, text=True, timeout=60)
        doc = json.loads(result.stdout)
        require(result.returncode == 1 and not doc["complete"] and doc["segments"] == 0, doc)
        require(run(change, "git", "ls-files", "--", "build/next.ignored") == "build/next.ignored", "no handoff")
        for tree in (a, b, c):
            private_units(tree / "build/next.ignored", 2)
    print("ok: merged mappings, read failure, late staging, earlier shared donors and zero repeat matches")


if __name__ == "__main__":
    main()
