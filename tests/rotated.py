#!/usr/bin/env python3
"""Exercise older revisions whose assets traded names, on Linux Btrfs."""
from pathlib import Path
import os
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from run import ENV, digest, exclusive, inode, payload, require, run

BIG = 512 << 10
SMALL = 64 << 10
BLOCK = 4096
ODD = "assets/sp ace\tünïcødé ☃.bin"


def commit(src, files, message, modes):
    for name, data in files.items():
        path = src / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o755 if name in modes else 0o644)
    run(src, "git", "add", "--", ".")
    run(src, "git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", message)
    return run(src, "git", "rev-parse", "HEAD")


def stamp(path):
    if path.is_symlink():
        return path.lstat().st_ino, os.readlink(path)
    if not path.exists():
        return None
    st = path.stat()
    return inode(path), st.st_nlink, st.st_mode, st.st_mtime_ns, digest(path.read_bytes())


def snapshot(src, paths):
    index = Path(run(src, "git", "rev-parse", "--absolute-git-dir")) / "index"
    return (run(src, "git", "rev-parse", "HEAD"), run(src, "git", "status", "--porcelain", "-z"),
            digest(index.read_bytes()), [stamp(p) for p in paths])


def check(root, binary, algorithm):
    src = root / algorithm
    run(root, "git", "init", "-q", "-b", "main", "--object-format=" + algorithm, src)
    names = ["assets/alpha", ODD, "assets/gamma", "swap/a", "swap/b", "dirty/a", "dirty/b"]
    data = [payload(i, SMALL if i in (3, 4) else BIG) for i in range(len(names))]
    old = dict(zip(names, data))
    current = {name: data[i] for name, i in zip(names, (1, 2, 0, 4, 3, 6, 5))}
    for case in ("missing", "symlink", "stale", "unrelated"):
        old["other/" + case] = payload(case, SMALL)
        current["other/" + case] = payload("new-" + case, SMALL)
        if case != "unrelated":
            current["hint/" + case] = old["other/" + case]
    # Don't redirect a good same-name source to an arbitrary dirty duplicate.
    old["copy/a"] = current["copy/a"] = current["copy/b"] = payload("repeated", BIG)
    executable = {"assets/alpha", "swap/b"}
    previous = commit(src, old, "original contents", executable)
    commit(src, current, "rotate assets and reuse names", executable)
    require(not run(src, "git", "status", "--porcelain"), "dirty rotation fixture")
    for name in ("missing", "symlink"):
        (src / "hint" / name).rename(root / (algorithm + "-" + name))
    outside = root / (algorithm + "-symlink")
    (src / "hint/symlink").symlink_to(outside)
    (src / "hint/stale").write_bytes(payload("unrelated-stale", SMALL))
    (src / "copy/b").write_bytes(payload("unrelated-copy", BIG))
    with (src / "dirty/b").open("r+b") as f:
        f.seek(32 * BLOCK)
        require(f.write(payload("edit", BLOCK)) == BLOCK, "short edit")
    paths = [src / p for p in current] + [outside]
    before = snapshot(src, paths)
    for mode, flags in (("linked", ["--linked"]), ("standalone", [])):
        dest = root / f"{algorithm}-{mode}"
        report = run(src, binary, "add", dest, previous, *flags)
        require((dest / ".git").is_dir() == (mode == "standalone"), "wrong Git ownership")
        require(run(dest, "git", "rev-parse", "HEAD") == previous, "wrong revision")
        require(not run(dest, "git", "status", "--porcelain"), "dirty checkout")
        for name, want in old.items():
            p = dest / name
            require(not p.is_symlink() and p.is_file() and p.stat().st_nlink == 1, name)
            require(p.read_bytes() == want and bool(p.stat().st_mode & 0o111) == (name in executable), name)
        require(snapshot(src, paths) == before, "source, external donor or Git state changed")
        for files, expected in ((names[:5], 0), (["dirty/a", "dirty/b"], BLOCK), (["copy/a"], 0),
                                (["other/symlink"], SMALL)):
            private = exclusive([dest / p for p in files])
            require(private == expected, f"{files}: {private} private bytes, expected {expected}; {report}")


if __name__ == "__main__":
    binary = Path(sys.argv[1]).resolve(strict=True)
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-rotated-")).resolve()
    print("Retained fixture:", root)
    ENV.update(XDG_CONFIG_HOME=str(root / "isolated"), GIT_OPTIONAL_LOCKS="0")
    require(run(root, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to Btrfs")
    for algo in ("sha1", "sha256"):
        check(root, binary, algo)
    print("ok: swaps, dirty and duplicate donors, symlink exclusions, modes, SHA-1 and SHA-256 in both modes")
