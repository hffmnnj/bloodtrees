"""Opting into Git v4 on conversion changes the new index only."""
import os
from pathlib import Path
import struct
import sys
import tempfile

sys.dont_write_bytecode = True
import convert as c


def index(tree):
    return Path(c.git(tree, "rev-parse", "--absolute-git-dir")) / "index"


def exercise(root, fmt):
    c.ENV.update(GIT_DEFAULT_HASH=fmt, GIT_OPTIONAL_LOCKS="0", XDG_CONFIG_HOME=str(root / "xdg"))
    root.mkdir()
    primary, linked = c.make_fixture(root)
    before = c.state(linked)
    original = index(linked).read_bytes()
    for kind in ("standalone", "worktree"):
        dest = root / f"new {kind}"
        flags = ["--repo", primary] if kind == "worktree" else []
        cmd = ["convert", "--to", kind, dest, *flags, "--compact-index", "--detach"]
        c.ENV["GIT_INDEX_VERSION"] = "2"
        for suffix in ([], ["--apply"]):
            rejected = c.bt(linked, *cmd, *suffix)
            c.check(rejected, False)
            assert "GIT_INDEX_VERSION" in rejected.stderr and not dest.exists(), rejected
        c.ENV.pop("GIT_INDEX_VERSION")
        c.check(c.bt(linked, *cmd, "--compact-index", "--apply"), False)
        assert not dest.exists()
        preview = c.bt(linked, *cmd)
        c.check(preview)
        assert not dest.exists() and "index v4" in preview.stdout
        c.check(c.bt(linked, *cmd, "--apply"))
        assert c.state(dest) == before
        content = index(dest).read_bytes()
        assert struct.unpack(">4sI", content[:8]) == (b"DIRC", 4)
        assert index(linked).read_bytes() == original and c.state(linked) == before
        assert (dest / ".git").is_file() == (kind == "worktree")
        assert not c.git(dest, "branch", "--show-current")
        assert c.git(dest, "rev-parse", "--show-object-format") == fmt
        c.put(dest, "tracked.txt", b"changed in destination\n")
        c.git(dest, "add", "--", "tracked.txt")
        assert index(linked).read_bytes() == original and c.state(linked) == before
        assert struct.unpack(">4sI", index(dest).read_bytes()[:8]) == (b"DIRC", 4)
    assert not c.gitp(primary, "config", "--local", "--get", "index.version").stdout

    # Git copies sparse rules from the registering worktree. Converting
    # a full source must not silently leave those rules active.
    c.git(primary, "sparse-checkout", "set", "--cone", "--sparse-index", "bin")
    common = (primary / ".git/config").read_bytes()
    private = (primary / ".git/config.worktree").read_bytes()
    patterns = (primary / ".git/info/sparse-checkout").read_bytes()
    full = root / "full from sparse"
    c.check(c.bt(linked, "convert", "--to", "worktree", full, "--repo", primary,
                 "--compact-index", "--detach", "--apply"))
    assert c.git(full, "config", "--bool", "--default", "false", "--get", "core.sparseCheckout") == "false"
    assert c.state(full) == before and c.state(linked) == before
    assert index(full).read_bytes()[:8] == b"DIRC\x00\x00\x00\x04"
    assert (primary / ".git/config").read_bytes() == common
    assert (primary / ".git/config.worktree").read_bytes() == private
    assert (primary / ".git/info/sparse-checkout").read_bytes() == patterns
    assert c.git(primary, "sparse-checkout", "list") == "bin"


if __name__ == "__main__":
    c.BINARY = Path(sys.argv[1]).resolve(strict=True)
    parent = Path(tempfile.mkdtemp(prefix="bloodtrees-v4-convert-")).resolve()
    print("Retained fixture:", parent)
    for algorithm in ("sha1", "sha256"):
        exercise(parent / algorithm, algorithm)
    print("ok: v4 for both directions, staged and working snapshots, version guards and SHA-256")
