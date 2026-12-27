#!/usr/bin/env python3
"""One edited, renamed file can supply many missing names through a verified patch."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from rotated import BLOCK, ENV, commit, inode, payload, require, run, snapshot
from pool import unique


def fixture(root, copies):
    src = root / f"source-{copies}"
    run(root, "git", "init", "-q", "-b", "main", src)
    data = payload("wanted", 16 * BLOCK)
    # The matching suffix sorts last; the first name must be able to use
    # the same donor even when it appears in a different checkout batch.
    paths = [f"set/{i:04}" for i in range(copies - 1)] + ["z/lib/data.bin"]
    executable = {paths[0], paths[-1]}
    rev = commit(src, dict.fromkeys(paths, data), "repeated outputs", executable)
    (src / "set").rename(root / f"old-set-{copies}")
    (src / "z").rename(root / f"old-z-{copies}")
    run(src, "git", "add", "-u")
    name = "new/lib/data.bin"
    commit(src, {name: payload("header", BLOCK) + data}, "moved and longer", set())
    donor = src / name
    with donor.open("r+b") as stream:
        stream.seek(7 * BLOCK)
        stream.write(payload("local", BLOCK))
    return src, rev, paths, data, donor


def across_batches(root, binary):
    src, rev, names, data, donor = fixture(root, 771)
    before = snapshot(src, [donor])
    base = unique([donor])
    target = root / "wide"
    run(src, binary, "add", target, rev, "--linked", "--compact-index")
    files = [target / name for name in names]
    require(run(target, "git", "rev-parse", "HEAD") == rev and
            not run(target, "git", "status", "--porcelain"), "wrong checkout")
    require(len({inode(p) for p in [donor, *files]}) == 1 + len(files), "duplicate working inode")
    for p in files:
        require(p.stat().st_nlink == 1 and p.read_bytes() == data, p)
        require(bool(p.stat().st_mode & 0o111) == (p in (files[0], files[-1])), p)
    cost = unique([donor, *files]) - base
    require(cost == BLOCK, f"expected one new page across {len(files)} copies, got {cost}")
    st = files[768].stat()
    with files[768].open("r+b") as stream:
        stream.write(b"edit")
    os.utime(files[768], ns=(st.st_atime_ns, st.st_mtime_ns))
    require(run(target, "git", "diff", "--name-only") == names[768], "missed a restored-mtime edit")
    require(all(p.read_bytes() == data for p in files if p != files[768]), "mutated a sibling")
    require(snapshot(src, [donor]) == before, "changed dirty donor or its Git state")


SHIM = r"""#!/bin/sh
set -eu
case " $* " in
    *" cat-file blob "*)
        if test "$MODE" = cutoff && mkdir "$CASE/hit" 2>/dev/null; then
            printf 'short'
            exit 71
        fi ;;
    *" hash-object "*)
        if test -f "$DEST/set/0000" && mkdir "$CASE/hit" 2>/dev/null; then
            case "$MODE" in
                edited) printf 'editor' > "$DEST/set/0000" ;;
                collision) printf 'existing' > "$DEST/set/0001" ;;
                reject) exit 72 ;;
            esac
        fi ;;
esac
exec "$REAL" "$@"
"""


def interrupted(root, binary):
    src, rev, names, data, donor = fixture(root, 3)
    before = snapshot(src, [donor])
    shim = root / "git"
    shim.write_text(SHIM)
    shim.chmod(0o700)
    for mode in ("cutoff", "reject", "collision", "edited"):
        case = root / mode
        case.mkdir()
        target = case / "checkout"
        env = dict(ENV, MODE=mode, CASE=str(case), DEST=str(target), REAL=shutil.which("git"),
                   PATH=f"{root}:{ENV['PATH']}")
        proc = subprocess.run([binary, "add", target, rev, "--linked"], cwd=src, env=env,
                              capture_output=True, text=True, timeout=60)
        require(proc.returncode == 1 and (case / "hit").is_dir(), proc)
        admin = Path(run(target, "git", "rev-parse", "--absolute-git-dir"))
        require(not (admin / "bloodtrees/created").exists(), "marked failed checkout complete")
        first, other, last = [target / name for name in names]
        if mode == "cutoff":
            require(not any(p.exists() for p in (first, other, last)), "published incomplete patch")
        else:
            require(first.read_bytes() == (b"editor" if mode == "edited" else data), "changed leader")
            if mode == "collision":
                require(other.read_bytes() == b"existing", "clobbered occupied path")
            elif mode == "reject":
                require(not other.exists() and not last.exists(), "published rejected siblings")
            else:
                require(all(not p.exists() or p.read_bytes() == data for p in (other, last)), "edit escaped")
        require(snapshot(src, [donor]) == before, "failure changed source")


if __name__ == "__main__":
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-patch-copies-")).resolve()
    print("Retained fixture:", root, flush=True)
    require(run(root, "stat", "-f", "-c", "%T", ".") == "btrfs", "use Btrfs")
    ENV.update(GIT_OPTIONAL_LOCKS="0", XDG_CONFIG_HOME=str(root / "isolated"))
    binary = Path(sys.argv[1]).resolve(strict=True)
    across_batches(root, binary)
    interrupted(root, binary)
    print("ok: one 4 KiB repair for 771 copies, exact modes, dirty donor, interruption, collisions and edit isolation")
