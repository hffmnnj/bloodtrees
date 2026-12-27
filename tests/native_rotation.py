#!/usr/bin/env python3
"""Git still owns the worktree, hooks and exit status when asset names rotate."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from rotated import BIG, BLOCK, commit, ENV, exclusive, payload, require, run, snapshot

HOOK = """#!/bin/sh
set -eu
printf 'hook %s %s\\n' "$2" "$3"
printf 'hook stderr\\n' >&2
dd if="$EDIT" of="shared/a" bs=4096 seek=3 count=1 conv=notrunc status=none
exit "$STATUS"
"""

SWAP = """#!/bin/sh
set -eu
case " $* " in
    *" ls-files "*)
        if test "$PWD" = "$SOURCE" && test -f "$REPLACEMENT"; then
            mv "$TARGET" "$SAVED"
            mv "$REPLACEMENT" "$TARGET"
        fi ;;
esac
exec "$NATIVE" "$@"
"""


def stale_donor(binary, root):
    src, dest = root / "donor", root / "target"
    run(root, "git", "init", "-q", "-b", "main", src)
    names = [f"files/{i}" for i in range(10)]
    old = {n: payload(n, 65536) for n in names}
    rev = commit(src, old, "original names", set())
    commit(src, {n: old[names[i ^ 1]] for i, n in enumerate(names)}, "swap", set())
    # Two dirty files now have the right contents under their old names.
    for n in names[:2]:
        (src / n).write_bytes(old[n])
    run(src, "git", "worktree", "add", "-q", "--detach", dest, rev)
    files = [dest / n for n in names]
    os.link(files[-1], root / "extra link")
    outside = root / "outside"
    files[-2].rename(outside)
    files[-2].symlink_to(outside)
    paths = [src / n for n in names]
    before = snapshot(src, paths), snapshot(dest, files)
    require("8 candidate files" in run(dest, binary, "compact"), "link included in preview")
    result = run(dest, binary, "compact", "--apply")
    require("524288 matching bytes" in result and "0 files unavailable" in result, result)
    require((snapshot(src, paths), snapshot(dest, files)) == before, "dirty source or destination changed")
    require(exclusive(files[:-2]) == 0 and exclusive([outside, files[-1]]) == 131072, "wrong remap")


def test(binary, root):
    stale_donor(binary, root)
    src = root / "primary"
    run(root, "git", "init", "-q", "-b", "main", src)
    names = ["shared/a", "shared/b", "shared/c", "before/original"]
    old = {name: payload(name, BIG) for name in names}
    rev = commit(src, old, "old", set())
    new = {"shared/a": old[names[2]], "shared/b": old[names[0]], "shared/c": old[names[1]],
           "after/current": old[names[3]]}
    (src / "after").mkdir()
    (src / names[3]).rename(src / "after/current")
    commit(src, new, "rotate", set())
    require(set(run(src, "git", "ls-files").splitlines()) == new.keys(), "unexpected donor names")
    hook = src / ".git/hooks/post-checkout"
    hook.write_text(HOOK)
    hook.chmod(0o700)
    edit = root / "edit"
    edit.write_bytes(payload("hook", BLOCK))
    modified = old.copy()
    chunk = old["shared/a"]
    modified["shared/a"] = chunk[:3 * BLOCK] + edit.read_bytes() + chunk[4 * BLOCK:]
    with (src / "shared/c").open("r+b") as f:
        f.seek(6 * BLOCK)
        require(f.write(payload("dirty", BLOCK)) == BLOCK, "short write")
    paths = [src / name for name in new]
    before = snapshot(src, paths)
    native = {}
    variants = {
        "git": ["git", "worktree"], "wt": [binary, "wt"], "worktree": [binary, "worktree"],
        "dash-c": [binary, "git", "-C", src, "worktree"], "env": [binary], "context": [binary, "wt"],
    }
    for status in (0, 7):
        for name, cmd in variants.items():
            target = root / f"checkout {status} {name}"
            env = dict(ENV, EDIT=str(edit), STATUS=str(status))
            if name == "env":
                env["BLOODTREES_MODE"] = "worktree"
            if name == "context":
                env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.fsmonitor", GIT_CONFIG_VALUE_0="false")
            p = subprocess.run([*cmd, "add", "-q", "--detach", target, rev], capture_output=True,
                               cwd=root if name == "dash-c" else src, env=env, timeout=90)
            receipt = p.returncode, p.stdout, p.stderr
            if name == "git":
                require(bool(p.returncode) == bool(status) and rev.encode() in p.stdout + p.stderr
                        and b"hook stderr" in p.stderr, receipt)
                native[status] = receipt
            require(receipt == native[status], f"{name}: {receipt} != {native[status]}")
            require(run(target, "git", "rev-parse", "HEAD") == rev, "wrong revision")
            require(run(target, "git", "status", "--porcelain") == "M shared/a", "lost hook edit")
            for path, data in modified.items():
                f = target / path
                require(f.read_bytes() == data and f.stat().st_nlink == 1, path)
            require(snapshot(src, paths) == before, "source changed")
            files = [target / n for n in names]
            all_private = status or name in ("git", "context")
            sizes = [exclusive([f]) for f in files]
            require(sizes == ([BIG] * 4 if all_private else [BLOCK, BLOCK, 0, 0]), f"{name} {status}: {sizes}")
            if status == 0 and name == "git":
                state = snapshot(target, files)
                require("3 candidate files" in run(target, binary, "compact", "--against", src), "explicit base")
                require("4 candidate files" in run(target, binary, "compact"), "incomplete preview")
                require(snapshot(target, files) == state and exclusive(files) == 4 * BIG, "preview changed data")
                require("0 files unavailable" in run(target, binary, "compact", "--apply"), "remap failed")
                require(snapshot(target, files) == state and exclusive(files) == 2 * BLOCK, "manual compact")
    # Swap in an identical, unrelated inode between the target scan and
    # the donor-index read. Neither copy may be remapped.
    shim, saved, replacement = root / "git", root / "saved", root / "replacement"
    shim.write_text(SWAP)
    shim.chmod(0o700)
    replacement.write_bytes(modified[names[0]])
    env = dict(ENV, SOURCE=str(src), TARGET=str(files[0]), REPLACEMENT=str(replacement), SAVED=str(saved),
               PATH=f"{root}:{ENV['PATH']}", NATIVE=shutil.which("git"))
    state = snapshot(target, files)
    p = subprocess.run([binary, "compact", "--apply"], cwd=target, capture_output=True, text=True, env=env, timeout=90)
    require(not p.returncode and "1 files unavailable" in p.stdout and saved.is_file(), p)
    require(snapshot(target, [saved, *files[1:]]) == state and snapshot(src, paths) == before, "state changed")
    require(files[0].read_bytes() == saved.read_bytes() and exclusive([files[0], saved]) == 2 * BIG, "remapped swap")
    require(exclusive(files[1:]) == BLOCK, "other files not compacted")
    # A hook can invalidate the new registration. Git still exits successfully,
    # but the marker now points to a different checkout's administration.
    hook.write_text('#!/bin/sh\nset -eu\nmv .git original-marker\ncp "$FOREIGN" .git\n')
    redirected = root / "redirected"
    p = subprocess.run([binary, "wt", "add", "-q", "--detach", redirected, rev], cwd=src, capture_output=True,
                       env=dict(ENV, FOREIGN=str(target / ".git")), timeout=90)
    require(not p.returncode and not p.stdout and not p.stderr, p)
    require((redirected / ".git").read_bytes() == (target / ".git").read_bytes(), "redirect did not happen")
    require(exclusive([redirected / name for name in names]) == 4 * BIG, "followed redirected registration")
    require(snapshot(src, paths) == before, "primary checkout changed")
    print("ok: rotated assets, hooks, native exits, explicit base, inherited context, file swap and redirected marker")


if __name__ == "__main__":
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-native-")).resolve()
    print("Retained fixture:", scratch)
    ENV.update(XDG_CONFIG_HOME=str(scratch / "xdg"), GIT_OPTIONAL_LOCKS="0")
    require(run(scratch, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to Btrfs")
    test(Path(sys.argv[1]).resolve(strict=True), scratch)
