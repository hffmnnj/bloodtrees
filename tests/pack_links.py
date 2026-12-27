#!/usr/bin/env python3
"""Black-box checks for opt-in compression of pairs of checkout-local names."""

from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pack import ENV, MIN, extent_check, fiemap, packed, proc, put, repo, require, run, snapshot  # noqa: E402
from pack_peers import require_shared  # noqa: E402
from space_zstd import must_json  # noqa: E402


def link(one, other):
    other.parent.mkdir(parents=True, exist_ok=True)
    os.link(one, other)
    return other


def late(binary, root, src, trees):
    a, b = trees
    data = packed("late", MIN * 4)
    source = put(a, "target/pair.ignored", data)
    twin = link(source, a / "target/deps/alias.ignored")
    extent_check(source, len(data))
    original = fiemap(source)
    wrapper = put(root, "wrapper/git", b"""#!/bin/sh
set -eu
case " $* " in
  *" ls-files "*) if test "$PWD" = "$BARRIER" && mkdir "$ONCE" 2>/dev/null; then
    "$REAL" -C "$CHANGE" add -f -- target/deps/alias.ignored
  fi ;;
esac
exec "$REAL" "$@"
""", 0o755)
    env = dict(ENV, REAL=shutil.which("git"), BARRIER=str(b), CHANGE=str(a), ONCE=str(root / "seen"),
               PATH=f"{wrapper.parent}:{ENV['PATH']}")
    result = subprocess.run([binary, "compact", "--zstd", "--link-pairs", a, b, "--json", "--apply"],
                            cwd=src, text=True, capture_output=True, env=env, timeout=60)
    require(run(a, "git", "ls-files", "--", "target/deps/alias.ignored") == "target/deps/alias.ignored", "no handoff")
    doc = json.loads(result.stdout)
    require(result.returncode == 1 and not doc["complete"] and not doc["files"], doc)
    require(source.read_bytes() == twin.read_bytes() == data and fiemap(source) == original, "staged alias changed")


def main():
    exe = Path(sys.argv[1]).resolve(strict=True)
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-pack-links-")).resolve()
    print("Retained fixture:", root)
    require(run(root, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to a Btrfs directory")
    ENV.update(XDG_CONFIG_HOME=str(root / "xdg"), GIT_OPTIONAL_LOCKS="0")
    src, a, b, outside = (root / name for name in ("primary", "a", "b", "not-named"))
    repo(src)
    for t in (a, b, outside):
        run(src, "git", "worktree", "add", "-q", "--detach", t)
    size = 5 * MIN + 31288

    def pair(tree, label, key, other):
        f = put(tree, f"target/{label}.ignored", packed(key, size))
        link(f, other)
        extent_check(f, size)
        return f

    # Both names in the same registered checkout, both ignored and both in target/.
    one = pair(a, "lib", "same", a / "target/debug/deps/one alias.ignored")
    two = pair(b, "app", "same", b / "target/debug/alias.ignored")
    separate = pair(b, "diff", "different", b / "target/build/sub/alias.ignored")
    # None of these groups can be written, even with the option enabled.
    pair(a, "external", "same", root / "outside")
    pair(a, "untracked", "same", a / "target/local.txt")
    pair(a, "wrong-scope", "same", a / "build/wrong-scope.ignored")
    pair(a, "locked", "same", a / "target/file.lock")
    pair(a, "partial", "same", a / "target/file.part.bin")
    pair(a, "nested", "same", a / "target/node_modules/pkg/file.ignored")
    pair(a, "another", "same", b / "target/another.ignored")
    pair(a, "stray", "same", outside / "target/stray.ignored")
    pair(src, "primary", "same", src / "target/hidden.ignored")
    pair(outside, "other", "same", outside / "target/legit.ignored")
    pair(a, "tracked", "same", a / "target/tracked-name.ignored")
    run(a, "git", "add", "-f", "--", "target/tracked-name.ignored")
    third = pair(a, "three", "same", a / "target/three-b.ignored")
    link(third, a / "target/three-c.ignored")
    for p in (a, b):
        run(p, "git", "status", "--porcelain")

    paths = [a, b]
    command = ["compact", "--zstd", *paths, "--json"]
    space = ["space", "--include-ignored", "--zstd", "--under", a, "--under", b, "--json"]

    def snapshot_all():
        return snapshot(root, (src, a, b, outside), (src,))

    before = snapshot_all()
    for args in (["compact", "--link-pairs", "--apply"], ["compact", "--pool", a, "--link-pairs", "--apply"],
                 [*command, "--link-pairs", "--link-pairs", "--apply"],
                 ["space", "--include-ignored", "--link-pairs"], [*space, "--link-pairs", "--link-pairs"]):
        require(proc(exe, src, *args).returncode != 0, args)
    require(must_json(exe, src, *command, "--apply")["candidates"] == 0, "default included links")
    normal = must_json(exe, src, *space)
    require(normal["compression"]["candidates"] == 0, normal)
    plan = must_json(exe, src, *command, "--link-pairs")
    require(plan["complete"] and (plan["candidates"], plan["files"], plan["input_bytes"]) == (3, 3, 3 * size), plan)
    require(plan["reused_files"] == 1 and plan["reused_bytes"] == size, plan)
    budget = must_json(exe, src, *space, "--link-pairs")
    require(budget["compression"] == plan and budget["pool"] == normal["pool"], budget)
    require(before == snapshot_all(), "rejection, default or preview changed a file")
    done = must_json(exe, src, "compact", "--zstd", "--link-pairs", *paths, "--apply", "--json")
    require(done == dict(plan, apply=True), done)
    after = snapshot_all()
    allowed = {f.stat().st_ino for f in (one, two, separate)}
    require(before[1:] == after[1:] and before[0].keys() == after[0].keys(), "Git or names changed")
    for name, prior in before[0].items():
        current = after[0][name]
        require(prior[:3] == current[:3] if prior[0][1] in allowed else prior == current, name)
    require_shared(one, two, size)
    extent_check(separate, size, True)
    require(must_json(exe, src, *command, "--link-pairs", "--apply")["files"] == 0, "repeat did work")
    require(snapshot_all() == after, "repeat mutated files")
    fresh = put(a, "target/from-prior.ignored", one.read_bytes())
    extent_check(fresh, size)
    more = must_json(exe, src, *command, "--link-pairs", "--apply")
    require(more["complete"] and more["files"] == more["reused_files"] == 1, more)
    require_shared(one, fresh, size)
    # Multiple new files of one size go through the fingerprint lookup.
    # The earlier build supplies both a single name and a complete pair.
    again = pair(a, "second", "different", a / "target/clone.ignored")
    new = put(b, "target/from-two.ignored", one.read_bytes())
    extent_check(new, size)
    independent = put(b, "build/object.ignored", one.read_bytes())
    link(independent, b / "build/bin/artifact.ignored")
    extent_check(independent, size)
    extra = must_json(exe, src, *command, "--link-pairs", "--apply")
    require(extra["complete"] and extra["files"] == 3 and extra["reused_files"] == 2, extra)
    require_shared(again, separate, size)
    require_shared(one, new, size)
    extent_check(independent, size, True)  # build/ must not reuse a target/ donor.
    late(exe, root, src, paths)
    print("ok: complete local pairs only, single accounting, remap isolation, reuse, late staging and Git state")


if __name__ == "__main__":
    main()
