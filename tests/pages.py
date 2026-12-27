#!/usr/bin/env python3
"""One-sector file growth, insertion, deletion and rotated dirty donors on Linux Btrfs."""
from pathlib import Path
import sys
import tempfile

sys.dont_write_bytecode = True
from rotated import BLOCK, ENV, commit, exclusive, payload, require, run, snapshot


def check(root, binary, algorithm):
    src = root / algorithm
    run(root, "git", "init", "-q", "-b", "main", "--object-format=" + algorithm, src)
    prefix = payload("new page", BLOCK)
    old = {"x/one": payload("one", BLOCK), "x/partial": payload("partial", BLOCK + 1),
           "x/two": payload("two", 2 * BLOCK), "x/replaced": payload("new", 2 * BLOCK),
           "x/cut": payload("cut", 7 * BLOCK + 35), "x/clear": bytes(4 * BLOCK),
           "x/first": payload("first", 65536), "x/second": payload("second", 65536),
           "x/unaligned": payload("unaligned", 3 * BLOCK), "x/tiny": b"small\n",
           "x/short": payload("short", 262144), "x/end": payload("end", 262143)}
    mode = {"x/one", "x/second"}
    previous = commit(src, old, "wanted", mode)
    new = {"x/one": prefix + old["x/one"], "x/partial": old["x/partial"][:-1],
           "x/two": old["x/two"][BLOCK:], "x/replaced": payload("replaced", 2 * BLOCK),
           "x/cut": prefix + old["x/cut"], "x/clear": payload("clear", 4 * BLOCK),
           "x/first": old["x/second"], "x/second": old["x/first"],
           "x/unaligned": b"!" + old["x/unaligned"], "x/tiny": b"different\n",
           "x/short": old["x/short"][:131071], "x/end": old["x/end"] + b"!"}
    commit(src, new, "changed", set())
    # The index still claims exact matches under swapped names. Neither
    # working file is clean, and their lengths changed in opposite directions.
    (src / "x/first").write_bytes(new["x/first"][BLOCK:])
    (src / "x/second").write_bytes(prefix + new["x/second"])
    files = [src / name for name in old]
    exclusive(files)
    before = snapshot(src, files)
    private = {"x/one": 0, "x/partial": 1, "x/two": 1, "x/replaced": 2, "x/cut": 0,
               "x/clear": 0, "x/first": 0, "x/second": 1, "x/unaligned": 3,
               "x/short": 33, "x/end": 1}
    for kind, flags in (("independent", []), ("linked", ["--linked"])):
        dest = root / f"{algorithm}-{kind}"
        report = run(src, binary, "add", dest, previous, *flags)
        require(run(dest, "git", "rev-parse", "HEAD") == previous, "wrong revision")
        require((dest / ".git").is_file() == bool(flags), "wrong Git ownership")
        require(not run(dest, "git", "status", "--porcelain"), "dirty checkout")
        for name, data in old.items():
            p = dest / name
            require(not p.is_symlink() and p.is_file() and p.stat().st_nlink == 1, name)
            require(p.read_bytes() == data and bool(p.stat().st_mode & 0o111) == (name in mode), name)
        measured = {name: exclusive([dest / name]) for name in private}
        require(measured == {name: n * BLOCK for name, n in private.items()}, f"{measured}: {report}")
        (dest / "x/one").write_bytes(prefix)
        require(run(dest, "git", "status", "--porcelain") == "M x/one", "edit not visible")
        require(snapshot(src, files) == before, "source bytes, file identity or Git state changed")


if __name__ == "__main__":
    binary = Path(sys.argv[1]).resolve(strict=True)
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-pages-")).resolve()
    print("Retained fixture:", root)
    ENV.update(XDG_CONFIG_HOME=str(root / "isolated"), GIT_OPTIONAL_LOCKS="0")
    require(run(root, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to Btrfs")
    for algo in ("sha1", "sha256"):
        check(root, binary, algo)
    print("ok: one-page and shifted patches, dirty rotations, sparse zeros, unrelated controls and isolation")
