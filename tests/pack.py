#!/usr/bin/env python3
"""Black-box Linux Btrfs checks for compact --zstd; fixtures are retained."""

import fcntl
import json
import os
import stat
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from run import ENV, digest, payload, require, run  # noqa: E402

K = 1024
M = K * K
MIN = 128 * K
TAIL = 32 * K
MIXED = 16 * M + TAIL
PROP = "btrfs.compression"
IGNORE = b"*.ignored\n*.lock\n*.part.bin\nnode_modules/\n"
FIELDS = ("candidates", "files", "input_bytes", "estimated_savings_bytes", "unavailable")
MTIME = 1_700_000_000_123_456_789
LAST, ENCODED, INLINE, SHARED = 1, 8, 0x200, 0x2000


def put(root, name, data, mode=0o644):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(mode)
    os.utime(path, ns=(MTIME, MTIME))
    return path


def packed(key, size):
    chunk = payload("pack:" + key, 32 * K)
    units, remaining = divmod(size, MIN)
    data = (chunk * 4) * units  # Four identical 32 KiB chunks per whole unit.
    if remaining:
        half = chunk[: 16 * K]
        data += (half * ((remaining + len(half) - 1) // len(half)))[:remaining]
    return data


def proc(binary, cwd, *args):
    return subprocess.run(
        [str(binary), *map(str, args)], cwd=cwd, env=ENV, capture_output=True, text=True, timeout=300
    )


def prop(path):
    return (
        os.getxattr(path, PROP, follow_symlinks=False)
        if PROP in os.listxattr(path, follow_symlinks=False)
        else None
    )


def fiemap(path):
    rows, start = [], 0
    with path.open("rb") as stream:
        os.fsync(stream.fileno())
        while True:
            buf = bytearray(32 + 64 * 56)
            struct.pack_into("=QQIIII", buf, 0, start, (1 << 64) - 1 - start, 0, 0, 64, 0)
            fcntl.ioctl(stream, 0xC020660B, buf)  # FS_IOC_FIEMAP
            count = struct.unpack_from("=I", buf, 20)[0]
            if not count:
                return rows
            for i in range(count):
                logical, physical, length, flags = struct.unpack_from("=QQQ16xI", buf, 32 + i * 56)
                require(logical >= start and length > 0, f"invalid FIEMAP: {path}")
                rows.append((logical, physical, length, flags))
                start = logical + length
                if flags & LAST:
                    return rows


def whole(rows, size):
    end = 0
    for logical, _physical, length, _flags in sorted(rows):
        if logical > end:
            return False
        end = max(end, min(size, logical + length))
    return end == size


def extent_check(path, size, applied=False, partial=False):
    rows = fiemap(path)
    require(whole(rows, size), f"file has holes: {path}: {rows}")
    flags = [row[3] for row in rows]
    if not applied:
        require(not any(f & (ENCODED | SHARED | INLINE) for f in flags), f"not plain/private: {path}: {rows}")
        return
    require(
        rows and all(f & ENCODED for f in flags) and not any(f & (SHARED | INLINE) for f in flags),
        f"not privately encoded: {path}: {rows}",
    )
    if partial:
        require(
            any(
                f & ENCODED and logical <= size - TAIL and logical + length >= size
                for logical, _physical, length, f in rows
            ),
            f"partial tail not encoded: {path}",
        )


def record(path):
    st = path.lstat()
    policy = prop(path)
    meta = (st.st_dev, st.st_ino, st.st_mode, st.st_nlink, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    if stat.S_ISREG(st.st_mode):
        return meta, digest(path.read_bytes()), policy, fiemap(path)
    if stat.S_ISLNK(st.st_mode):
        return meta, os.readlink(path), policy
    if stat.S_ISDIR(st.st_mode):
        return meta[:4], policy  # Directory timestamps may change during temporary I/O.
    return meta, policy


def tree(root):
    yield root
    for base, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [name for name in dirs if name != ".git"]
        for name in dirs + files:
            if name != ".git":
                yield Path(base) / name


def git_state(path):
    admin = Path(run(path, "git", "rev-parse", "--absolute-git-dir"))
    index = admin / "index"
    pointer = path / ".git"
    status = run(
        path,
        "git",
        "--no-optional-locks",
        "-c",
        "core.fsmonitor=false",
        "status",
        "--porcelain=v1",
        "--untracked-files=all",
        "--ignored=matching",
    )
    return (
        run(path, "git", "rev-parse", "HEAD"),
        run(path, "git", "show-ref"),
        status,
        run(path, "git", "ls-files", "-s"),
        run(path, "git", "diff", "--no-ext-diff", "--no-textconv"),
        run(path, "git", "diff", "--cached", "--no-ext-diff", "--no-textconv"),
        digest(index.read_bytes()) if index.is_file() else None,
        pointer.read_bytes() if pointer.is_file() else None,
    )


def snapshot(root, trees, registries):
    files = {str(path.relative_to(root)): record(path) for path in tree(root)}
    return (
        files,
        tuple(git_state(path) for path in trees),
        tuple(run(path, "git", "worktree", "list", "--porcelain") for path in registries),
    )


def repo(path, outputs=()):
    run(path.parent, "git", "init", "-qb", "main", path)
    put(path, ".gitignore", IGNORE)
    put(path, "tracked.txt", b"tracked\n")
    for name in outputs:
        put(path, name, packed(name, MIN))
    run(path, "git", "add", "-f", "--", ".gitignore", "tracked.txt", *outputs)
    run(path, "git", "-c", "user.name=Pack", "-c", "user.email=pack@example.invalid", "commit", "-qm", "seed")


def reflink(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as src, destination.open("x+b") as dst:
        fcntl.ioctl(dst, 0x40049409, src.fileno())
        os.fsync(dst.fileno())  # FICLONE
    os.utime(destination, ns=(MTIME, MTIME))
    return destination


def build(root):
    primary, a, b = root / "primary", root / "linked one", root / "nested/linked two"
    foreign_primary, foreign = root / "foreign-primary", root / "foreign-linked"
    repo(primary, ("target/tracked.ignored", "build/tracked-build.ignored"))
    repo(foreign_primary)
    b.parent.mkdir(parents=True)
    for path in (a, b):
        run(primary, "git", "worktree", "add", "-q", "--detach", path)
    run(foreign_primary, "git", "worktree", "add", "-q", "--detach", foreign)
    eligible = {}

    def add(path, name, size, mode=0o644, partial=False):
        file = put(path, name, packed(f"{path.name}:{name}", size), mode)
        eligible[file] = (path, name, size, partial)

    for args in (
        (a, "target/debug/exact.ignored", MIN, 0o640, False),
        (a, "build/nested/tail.ignored", MIN + TAIL, 0o604, True),
        (b, "app/target/deep/other.ignored", 2 * MIN + TAIL, 0o755, True),
        (b, "app/build/deep/build.ignored", MIN, 0o644, False),
        (b, "app/build/mixed.ignored", MIXED, 0o644, True),  # Whole units plus partial across 16 MiB.
        (b, "target/staged.ignored", MIN, 0o644, False),
    ):
        add(*args)
    put(a, "target/staged.ignored", packed("staged", MIN))
    run(a, "git", "add", "-f", "--", "target/staged.ignored")
    for path, name in ((primary, "target/primary.ignored"), (foreign, "target/foreign.ignored")):
        put(path, name, packed(name, MIN))
    controls = (
        (a, "target/visible.bin", MIN),
        (a, "build/visible.bin", MIN),
        (b, "target/visible.bin", MIN),
        (b, "build/visible.bin", MIN),
        (a, "target/node_modules/hidden.ignored", MIN),
        (a, "node_modules/target/hidden.ignored", MIN),
        (b, "app/build/node_modules/hidden.ignored", MIN),
        (a, "target/debug/run.lock", MIN),
        (a, "build/nested/cache.part.bin", MIN),
        (a, "target/tiny.ignored", MIN - 1),
        (a, "build/empty.ignored", 0),
        (a, "other/ignored.ignored", MIN),
        (a, "other/building/ignored.ignored", MIN),
        (a, "targetish/ignored.ignored", MIN),
    )
    for path, name, size in controls:
        put(path, name, packed(f"{path.name}:{name}", size))
    hard = put(a, "target/hard.ignored", packed("hard", MIN))
    external = root / "external-hardlink"
    os.link(hard, external)
    outside = put(root, "outside.bin", packed("outside", MIN))
    (a / "target/link.ignored").symlink_to(outside)
    outside_dir = root / "outside-dir"
    put(outside_dir, "inside.ignored", packed("outside-dir", MIN))
    (a / "target/linkdir.ignored").symlink_to(outside_dir, target_is_directory=True)
    donor = put(root, "donor.bin", packed("donor", MIN))
    shared = reflink(donor, a / "target/shared.ignored")
    compressed = put(a, "build/already.ignored", b"")
    os.setxattr(compressed, PROP, b"zstd")
    compressed.write_bytes(packed("already", MIN))
    os.utime(compressed, ns=(MTIME, MTIME))
    random = put(b, "target/random.ignored", payload("random", 2 * MIN))
    sparse = put(a, "target/sparse.ignored", b"")
    with sparse.open("r+b") as stream:
        stream.write(packed("sparse-head", 4 * K))
        stream.seek(2 * MIN - 4 * K)
        stream.write(packed("sparse-tail", 4 * K))
        stream.truncate(2 * MIN)
    os.utime(sparse, ns=(MTIME, MTIME))
    (a / "target/empty-directory.ignored").mkdir()
    policy = root / "policy-dir"
    policy.mkdir()
    os.setxattr(policy, PROP, b"zstd")
    put(policy, "sentinel.bin", packed("policy", MIN))
    listings = {
        path: set(
            run(path, "git", "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--").split("\0")
        )
        for path in (a, b)
    }
    for file, (path, name, size, _partial) in eligible.items():
        st = file.lstat()
        ignored = proc("git", path, "check-ignore", "-q", "--", name).returncode == 0
        require(
            stat.S_ISREG(st.st_mode)
            and st.st_nlink == 1
            and st.st_size == size
            and size >= MIN
            and ignored
            and name in listings[path],
            f"bad eligible fixture: {file}",
        )
        extent_check(file, size)
    for path in (a, b):
        for name in ("target/visible.bin", "build/visible.bin"):
            require(
                proc("git", path, "check-ignore", "-q", "--", name).returncode != 0 and name not in listings[path],
                f"visible control listed: {path / name}",
            )
        for name in ("target/tracked.ignored", "build/tracked-build.ignored"):
            require(name not in listings[path], f"tracked control listed: {path / name}")
    for path, name, _size in controls:
        if name.endswith((".ignored", ".lock", ".part.bin")):
            require(name in listings[path], f"excluded control not listed: {path / name}")
    for name in (
        "target/hard.ignored",
        "target/link.ignored",
        "target/linkdir.ignored",
        "target/shared.ignored",
        "build/already.ignored",
        "target/sparse.ignored",
    ):
        require(name in listings[a], f"special control not listed: {a / name}")
    require(
        "target/staged.ignored" not in listings[a]
        and "target/staged.ignored" in listings[b]
        and run(a, "git", "ls-files", "--", "target/staged.ignored") == "target/staged.ignored",
        "staged fixture",
    )
    require("target/random.ignored" in listings[b], "random control not listed")
    require(hard.stat().st_nlink == 2 and hard.stat().st_ino == external.stat().st_ino, "hardlink fixture")
    require(
        sparse.stat().st_blocks * 512 < sparse.stat().st_size and not whole(fiemap(sparse), sparse.stat().st_size),
        "sparse fixture",
    )
    require(
        any(f & SHARED for _a, _b, _c, f in fiemap(shared))
        or any(x[1] == y[1] for x in fiemap(shared) for y in fiemap(donor)),
        "shared fixture",
    )
    require(
        prop(compressed) == b"zstd" and any(f & ENCODED for _a, _b, _c, f in fiemap(compressed)),
        "compressed fixture",
    )
    require(
        stat.S_ISREG(random.stat().st_mode) and random.stat().st_nlink == 1 and random.stat().st_size == 2 * MIN,
        "random fixture",
    )
    extent_check(random, 2 * MIN)
    require(
        (a / "target/link.ignored").is_symlink() and (a / "target/linkdir.ignored").is_symlink(), "symlink fixture"
    )
    return primary, a, b, foreign, foreign_primary, eligible


def report(binary, cwd, args, apply, targets, eligible, zero=False):
    doc = json.loads(run(cwd, binary, *args))
    require(
        isinstance(doc, dict) and {"version", "complete", "apply", "worktrees", *FIELDS} <= doc.keys(),
        f"bad fields: {doc!r}",
    )
    require(
        type(doc["version"]) is int and doc["version"] == 1 and doc["complete"] is True and doc["apply"] is apply,
        f"bad header: {doc!r}",
    )
    for field in FIELDS:
        require(type(doc[field]) is int and doc[field] >= 0, f"bad {field}: {doc!r}")
    require(doc["candidates"] >= doc["files"], f"candidate count: {doc!r}")
    rows = doc["worktrees"]
    require([row["path"] for row in rows] == list(map(str, targets)), f"wrong worktrees: {doc!r}")
    for field in FIELDS:
        require(doc[field] == sum(row[field] for row in rows), f"wrong {field} sum")
    for row in rows:
        names = [v for v in eligible.values() if str(v[0]) == row["path"] and not zero]
        require(row["files"] == len(names) and row["input_bytes"] == sum(v[2] for v in names), row)
        require(not row["error"], row["error"])
    count = 0 if zero else len(eligible)
    size = 0 if zero else sum(value[2] for value in eligible.values())
    require(
        doc["files"] == count and doc["input_bytes"] == size and doc["unavailable"] == 0, f"wrong totals: {doc!r}"
    )
    require(
        doc["estimated_savings_bytes"] == 0 if zero else 0 < doc["estimated_savings_bytes"] <= size,
        f"bad estimate: {doc!r}",
    )
    return doc


def main(argv):
    if len(argv) != 2 or not sys.platform.startswith("linux"):
        print("usage: python3 tests/pack.py ./bloodtrees (Linux Btrfs)", file=sys.stderr)
        return 2
    binary = Path(argv[1]).resolve(strict=True)
    require(binary.is_file() and os.access(binary, os.X_OK), "not executable")
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-pack-")).resolve()
    print("Retained fixture:", scratch)
    require(run(scratch, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to Btrfs")
    ENV.update(XDG_CONFIG_HOME=str(scratch / "xdg"), GIT_OPTIONAL_LOCKS="0")
    root = scratch / "fixture"
    root.mkdir()
    primary, a, b, foreign, foreign_primary, eligible = build(root)
    trees, registries, targets = (primary, a, b, foreign_primary, foreign), (primary, foreign_primary), (a, b)
    keys = {str(path.relative_to(root)) for path in eligible}
    before = snapshot(root, trees, registries)
    report(binary, primary, ["compact", "--zstd", a, "--json", b], False, targets, eligible)
    # node_modules wins even inside build/ and target/, in either nesting order.
    nested = json.loads(run(primary, binary, "compact", "--zstd", a, "--dependencies", b, "--json"))
    require(nested["complete"] and not nested["apply"] and nested["input_bytes"] == 3 * MIN
            and [r["files"] for r in nested["worktrees"]] == [2, 1], nested)
    require(snapshot(root, trees, registries) == before, "preview mutated fixture")
    bad = [
        ["compact", "--zstd"],
        ["compact", "--zstd", "--json", "--apply"],
        ["compact", "--zstd", a, "--json", "--json", "--apply"],
        ["compact", "--zstd", a, "--apply", "--json", "--apply"],
        ["compact", "--zstd", "--zstd", a, "--apply"],
        ["compact", "--zstd", a, primary, "--apply", "--json"],
        ["compact", "--zstd", a, foreign, "--apply", "--json"],
        ["compact", "--zstd", a, root / "missing", "--apply", "--json"],
        ["compact", "--zstd", a, str(a) + "/.", "--apply", "--json"],
        ["compact", "--zstd", a, "--unknown", "--apply", "--json"],
        ["compact", "--zstd", a, "--json=yes", "--apply"],
        ["compact", "--json", "--zstd", a, "--apply"],
        ["compact", "--apply", "--zstd", a],
    ]
    for flag in (
        "--pool",
        "--build",
        "--dependencies=build",
        "--artifacts",
        "--artifacts=build",
        "--from-primary",
        "--against",
        "--",
    ):
        bad.append(["compact", "--zstd", a, flag, "--apply"])
    for args in bad:
        result = proc(binary, primary, *args)
        require(result.returncode != 0, f"accepted {args}: {result.stdout!r} {result.stderr!r}")
        require(snapshot(root, trees, registries) == before, f"invalid apply mutated: {args}")
    result = proc(binary, a, "compact", "--zstd", b, "--apply", "--json")
    require(result.returncode != 0 and snapshot(root, trees, registries) == before, "linked caller")
    report(binary, primary, ["compact", "--zstd", a, "--apply", "--json", b], True, targets, eligible)
    after = snapshot(root, trees, registries)
    require(before[1:] == after[1:] and before[0].keys() == after[0].keys(), "Git or paths changed")
    for name, old in before[0].items():
        new = after[0][name]
        require(old[:3] == new[:3] if name in keys else old == new, f"metadata/content changed: {name}")
    for file, (_path, _name, size, partial) in eligible.items():
        extent_check(file, size, True, partial)
    for args, apply in (
        (["compact", "--zstd", a, b, "--json"], False),
        (["compact", "--zstd", "--json", a, "--apply", b], True),
    ):
        report(binary, primary, args, apply, targets, eligible, zero=True)
        require(snapshot(root, trees, registries) == after, "repeat mutated fixture")
    print("ok: compact --zstd guards, JSON, FIEMAP, metadata, mixed tail and idempotence")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
