#!/usr/bin/env python3
"""A bad Git listing must not authorize even one ignored-file remap."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from run import ENV, digest, payload, require, run, seed
from pool import unique

# Only intercept the ignored-file query. Emit a real, valid listing
# followed by the fault, well after the first batch of potential matches.
WRAPPER = r'''#!/usr/bin/env python3
import os, subprocess, sys
args = [os.environ["REAL_GIT"], *sys.argv[1:]]
if "ls-files" not in args or "--ignored" not in args:
    os.execv(args[0], args)
result = subprocess.check_output(args)
assert b"build/" in result and result.endswith(b"\0")
mode = os.environ["FAULT"]
if mode == "packet":
    for i in range(0, len(result), 7):
        os.write(1, result[i:i+7])
else:
    sys.stdout.buffer.write(result)
    sys.stdout.buffer.write({"exit": b"", "short": b"build/missing", "bad": b"build/\xff\0", "empty": b"\0",
                             "huge": b"build/" + b"x" * 131072}[mode])
    sys.stdout.buffer.flush()
    if mode == "exit":
        print("simulated listing failure", file=sys.stderr)
        sys.exit(43)
'''


def test(binary, root):
    repo = seed(root, [])
    target = root / "linked"
    run(repo, "git", "worktree", "add", "-q", "--detach", target)
    build = target / "build"
    build.mkdir()
    block = payload("listing", 8192)
    files = [build / f"{i:03}-☃ \n\t-é{'x' * 238}" for i in range(258)]
    for path in files:
        path.write_bytes(block)
    initial = unique(files)
    require(initial == len(block) * len(files), "expected independent allocations")
    admin = Path(run(target, "git", "rev-parse", "--absolute-git-dir"))
    index = (admin / "index").read_bytes()
    ids = [f.stat().st_ino for f in files]
    shim = root / "git"
    shim.write_text(WRAPPER)
    shim.chmod(0o755)
    cmd = [binary, "compact", "--pool", target, "--artifacts=build", "--apply"]

    def call(mode, args):
        env = dict(ENV, REAL_GIT=shutil.which("git"), PATH=f"{root}:{ENV['PATH']}", FAULT=mode)
        return subprocess.run(args, cwd=repo, env=env, capture_output=True, timeout=30)

    for mode in ("exit", "short", "bad", "huge", "empty"):
        result = call(mode, cmd)
        require(result.returncode > 0 and b"Remapped" not in result.stdout, f"{mode}: {result}")
        survey = call(mode, [binary, "space", "--include-ignored", "--json"])
        doc = json.loads(survey.stdout)
        tree = doc["repositories"][0]["worktrees"][0]
        require(survey.returncode > 0 and not doc["complete"] and tree["error"], f"{mode}: {doc}")
        if mode == "exit":
            require("43" in tree["error"] and b"simulated listing failure" in survey.stderr, "lost Git error")
        require(unique(files) == initial, f"{mode}: remapped before full Git success")
    result = call("packet", cmd)
    require(result.returncode == 0 and f"Remapped {initial-len(block)} ".encode() in result.stdout,
            f"packet: {result}")
    require(unique(files) == len(block), "did not share all eligible files")
    require(ids == [f.stat().st_ino for f in files] and all(digest(f.read_bytes()) == digest(block) for f in files),
            "damaged file identities or contents")
    require(index == (admin / "index").read_bytes(), "changed Git index")


if __name__ == "__main__":
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-listing-")).resolve()
    print("Retained fixture:", root)
    require(run(root, "stat", "-f", "-c", "%T", ".") == "btrfs", "use Btrfs for TMPDIR")
    test(Path(sys.argv[1]).resolve(strict=True), root)
    print("ok: late Git errors, truncated paths, invalid UTF-8, oversized records and split packets")
