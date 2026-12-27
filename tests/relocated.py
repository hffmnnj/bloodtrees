#!/usr/bin/env python3
"""Changed blobs with no exact donor after a directory move, Linux Btrfs."""
from pathlib import Path
import sys
import tempfile

sys.dont_write_bytecode = True
from rotated import ENV, commit, exclusive, payload, require, run, snapshot
from pool import unique


def check(root, binary, fmt):
    src = root / fmt
    run(root, "git", "init", "-q", "-b", "main", "--object-format=" + fmt, src)
    block = 4096
    size = 256 << 10
    names = ["edit.dat", "short.dat", "prefix.bin", "dirty.bin", "run", "café 02.bin", "a\tb", "line\nbreak"]
    # All these basenames repeat. Only a suffix of entire path components
    # distinguishes the right donor (including lib versus xlib).
    names += [f"apps/{area}/release/js/index.js" for area in ("lib", "xlib", "β app", "a\tb", "line\nbreak")]
    names += ["cli/header.dat", "ui/header.dat"]
    old, current = {}, {}
    for i, leaf in enumerate(names):
        old["before/" + leaf] = data = payload((i, fmt), size)
        edit = payload(("change", i), block)
        if leaf == "short.dat":
            data = data[:-block]
        elif leaf in ("prefix.bin", "cli/header.dat"):
            data = edit + data
        else:
            data = data[:block] + edit + data[2 * block:]
        current["after/" + leaf] = data
    # Ambiguous names, symlinks and untracked files must not
    # accidentally seed new blocks. Don't break repeated missing-blob sharing.
    controls = ("ambiguous", "both", "link", "untracked", "unrelated", "oversize",
                "shared/pkg/index.js", "tied/pkg/index.js")
    for leaf in (*controls, "repeated"):
        old["before/" + leaf] = data = payload(leaf, size)
        if leaf != "untracked":
            current["after/" + leaf] = payload("replacement", block) + data[block:]
    current["second/ambiguous"] = old["before/ambiguous"][:-block]
    current["second/shared/pkg/index.js"] = old["before/shared/pkg/index.js"][:-block]
    old["elsewhere/tied/pkg/index.js"] = old["before/tied/pkg/index.js"][block:]
    old["elsewhere/both"] = old["before/both"][block:]
    current["after/oversize"] = old["before/oversize"] + payload("tail", size + 1)
    old["before/page"] = payload("single", block)
    current["after/page"] = payload("header", block) + old["before/page"]
    current["after/unrelated"] = payload("unrelated-control", size)
    old["elsewhere/copy"] = old["before/repeated"]
    before = commit(src, old, "before", {"before/run"})
    (src / "before").rename(root / (fmt + "-previous"))
    (src / "elsewhere").rename(root / (fmt + "-other"))
    run(src, "git", "add", "-u")
    commit(src, current, "move and edit", set())
    outside = root / (fmt + "-link")
    (src / "after/link").rename(outside)
    (src / "after/link").symlink_to(outside)
    (src / "after/untracked").write_bytes(payload("different", block) + old["before/untracked"][block:])
    with (src / "after/dirty.bin").open("r+b") as f:
        f.seek(20 * block)
        f.write(payload("dirty", block))
    paths = [src / p for p in current] + [outside, src / "after/untracked"]
    starting = snapshot(src, paths)
    for mode, flags in (("linked", ["--linked"]), ("standalone", []), ("copy", ["--copy", "--linked"])):
        dest = root / f"{fmt}-{mode}"
        text = run(src, binary, "add", dest, before, *flags)
        require(run(dest, "git", "rev-parse", "HEAD") == before, "wrong checkout")
        require(not run(dest, "git", "status", "--porcelain"), "not clean")
        require((dest / ".git").is_dir() == (mode == "standalone"), "wrong registration")
        for name, expected in old.items():
            path = dest / name
            require(not path.is_symlink() and path.stat().st_nlink == 1 and path.read_bytes() == expected, name)
            require(bool(path.stat().st_mode & 0o111) == (name == "before/run"), name)
        require(snapshot(src, paths) == starting, "source or external file changed")
        for leaf in names:
            path = dest / "before" / leaf
            # btrfs du deliberately prints path names unescaped. Use the extent
            # union for the tab and newline cases as well as ordinary names.
            donor = src / "after" / leaf
            private = unique([donor, path]) - unique([donor])
            expected = 0 if leaf in ("prefix.bin", "cli/header.dat") else 2 * block if leaf == "dirty.bin" else block
            require(private == (size if mode == "copy" else expected), f"{mode}: {leaf!r} private={private}; {text}")
        for leaf in controls:
            require(exclusive([dest / "before" / leaf]) == size, f"{leaf}: unexpected share")
        require(exclusive([dest / "before/page"]) == (block if mode == "copy" else 0), "single page")
        pair = [dest / "before/repeated", dest / "elsewhere/copy"]
        require(unique(pair) == size * (2 if mode == "copy" else 1), "repeated blob split across guesses")
        probe = dest / "before/edit.dat"
        with probe.open("r+b") as f:
            f.write(payload(("local", fmt, mode), block))
        require(run(dest, "git", "status", "--porcelain") == "M before/edit.dat", "edit not detected")
        require(snapshot(src, paths) == starting, "edit escaped the checkout")


if __name__ == "__main__":
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-relocated-")).resolve()
    print("Retained fixture:", root)
    ENV.update(GIT_OPTIONAL_LOCKS="0", XDG_CONFIG_HOME=str(root / "isolated"))
    require(run(root, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to Btrfs")
    for fmt in ("sha1", "sha256"):
        check(root, Path(sys.argv[1]).resolve(strict=True), fmt)
    print("ok: changed paths, size shifts, dirty and ambiguous donors, symlinks, duplicates, copy mode and SHA-256")
