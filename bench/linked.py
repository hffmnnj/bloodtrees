#!/usr/bin/env python3
"""Fresh linked checkouts from clean and dirty Btrfs sources, then a verified Git removal."""
import argparse
import itertools
import json
import os
from pathlib import Path
import platform
import resource
import shlex
import statistics
import sys
import tempfile

from race import timed
from run import ENV, digest, exclusive, payload, require, run, seed, verify

FIELDS = ["create_ms", "first_status_ms", "ready_ms", "retire_ms", "cycle_ms",
          "create_cpu_ms", "maxrss_kib", "oublock"]


PACKED = ("clustered", "scattered", "fragments")
LAUNCH = {"small": (8, 4), "light": (32, 8), "eight": (8, 512), "sixteen": (16, 256),
          "cluster": (32, 128), "medium": (64, 64), "large": (32, 512)}


def launch_fixture(root, kind):
    from stream import fixture as exact_fixture

    tag, form = kind.split("-")
    count, kib = LAUNCH[tag]

    def files():
        for i in range(count):
            data = payload((tag, i), kib << 10)
            yield f"files/{i:04}.bin", data, data

    src, meta, expected, current = exact_fixture(root, kind, files())
    rev = meta["target_revision"]
    return src, rev, expected, current, rev if form == "id" else "HEAD"


def fixture(root, kind):
    if kind == "clustered":
        items = [(f"data/modules/views/pkg-{i // 64:04}/resources/part-{i:04}.bin", i, 8192)
                 for i in range(3072)]
    elif kind == "scattered":
        items = [(f"data/modules/views/pkg-{i // 2:04}/resources/part-{i:04}.bin", i, 12288)
                 for i in range(2048)]
    elif kind == "fragments":
        sizes = (3830, 300, 9322, 650, 1191, 2160, 572, 1017)
        items = [(f"data/modules/views/pkg-{i // 64:04}/resources/part-{i:04}.bin", i, sizes[i % len(sizes)])
                 for i in range(4096)]
    elif kind in ("deep", "branch"):
        items = [(f"data/{i // 64:02}/vendor/library/data/src/assets/raw/segment-{i:04}.bin", i, 8192)
                 for i in range(512)]
    elif kind == "many":
        items = [(f"data/{i // 64:02}/part-{i:04}.bin", i, 4096) for i in range(1536)]
    elif kind == "large":
        items = [(f"data/{i:02}.bin", i, 1048576) for i in range(64)]
    elif kind == "inline":
        items = [(f"data/{i // 64:02}/part-{i:04}.bin", i, 512 if i >= 4 else 1048576) for i in range(512)]
    else:
        items = [(f"data/{i:03}.bin", i, 32768) for i in range(128)]
        if kind == "patch":
            items.extend([(f"data/lib-{i}.bin", 128 + i, 1 << 20) for i in range(4)])
    root.mkdir()
    source = seed(root, items)
    if kind in PACKED:
        packed = root / "packed"
        run(root, "git", "clone", "-q", "--no-local", "--", source, packed)
        packed_bytes = sum(p.stat().st_size for p in (packed / ".git/objects/pack").glob("*.pack"))
        require(packed_bytes >= sum(n for _, _, n in items), "expected the fixture's random data in a pack")
        source = packed
    rev = run(source, "git", "rev-parse", "HEAD")
    expected = {p: digest((source / p).read_bytes()) for p in run(source, "git", "ls-files").splitlines()}
    verify(source, rev, expected)
    edits = {"dirty": ["data/127.bin"], "patch": ["data/lib-3.bin"]}.get(kind, [])
    for name in edits:
        with (source / name).open("r+b") as f:
            f.seek(8192)
            require(f.write(payload("dirty", 4096)) == 4096, "short edit")
    current = {p: digest((source / p).read_bytes()) for p in expected}
    require({p for p in current if current[p] != expected[p]} == set(edits), "wrong edits")
    require(run(source, "git", "diff", "--name-only").splitlines() == edits, "unexpected status")
    for name in current:
        with (source / name).open("rb") as f:
            os.fsync(f.fileno())
    return source, rev, expected, current


def run_case(root, kind, binaries, *, launch=False):
    if launch:
        src, rev, wanted, current, revision = launch_fixture(root, kind)
    else:
        src, rev, wanted, current = fixture(root / kind, kind)
        revision = "HEAD"
    registry = run(src, "git", "worktree", "list", "--porcelain", "-z")
    status = run(src, "git", "--no-optional-locks", "status", "--porcelain")
    samples, storage = [], {}
    tools = ["Git-4", *binaries]
    for i, order in enumerate(itertools.permutations(tools), 1):
        for tool in order:
            dest = root / f"{kind}-{i}-{tool}"
            branch = f"fix/{kind}-{i}-{tool}" if kind == "branch" else ""
            if tool == "Git-4":
                cmd = ["git", "-c", "checkout.workers=4", "-c", "checkout.thresholdForParallelism=16",
                       "worktree", "add", "-q", *(["-b", branch] if branch else ["--detach"]), dest, revision]
            else:
                cmd = [binaries[tool], "add", dest, revision, "--linked"]
                if branch:
                    cmd.extend(["--branch", branch])
            before = resource.getrusage(resource.RUSAGE_CHILDREN)
            result = run(src, root / "meter", *cmd)
            after = resource.getrusage(resource.RUSAGE_CHILDREN)
            cpu = (after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime) * 1000
            add, rss, writes = json.loads(result.splitlines()[-1])
            dirty, first = timed(run, dest, "git", "status", "--porcelain")
            require(not dirty, "dirty destination")

            # Outside the timed commands, validate the exact checkout before retiring it.
            require(dest.resolve() == dest and dest.parent == root and (dest / ".git").is_file()
                    and not (dest / ".git").is_symlink(), "unexpected checkout")
            common = run(dest, "git", "rev-parse", "--path-format=absolute", "--git-common-dir")
            require((src / ".git").samefile(common), "wrong registry")
            require(run(dest, "git", "branch", "--show-current") == branch, "wrong branch")
            verify(dest, rev, wanted)
            require(not run(dest, "git", "status", "--porcelain", "--ignored"), "unexpected output")
            verify(src, rev, current, clean=False)
            require(run(src, "git", "--no-optional-locks", "status", "--porcelain") == status, "source changed")
            if i == 1:
                storage[tool] = exclusive([dest / p for p in wanted])
            _, retire = timed(run, src, "git", "worktree", "remove", "--", dest)
            require(not dest.exists() and run(src, "git", "worktree", "list", "--porcelain", "-z") == registry,
                    "unexpected registration after removal")
            samples.append([i, tool, add, first, round(add + first, 3), retire,
                            round(add + first + retire, 3), round(cpu, 3), rss, writes])
    medians = {t: {k: round(statistics.median(row[j] for row in samples if row[1] == t), 3)
                   for j, k in enumerate(FIELDS, 2)} for t in tools}
    if launch:
        require(storage["Git-4"] == sum((src / p).stat().st_size for p in wanted)
                and all(storage[b] == 0 for b in binaries), f"unexpected private bytes: {storage}")
    return dict(revision=rev, paths=len(wanted), exclusive_bytes=storage, medians=medians, samples=samples)


def preview_case(root, kind, binaries):
    src, rev, expected, _ = fixture(root / kind, kind)
    dest = root / f"{kind}-linked"
    run(src, "git", "worktree", "add", "--detach", "-q", dest, rev)
    candidates = sum((dest / p).stat().st_size >= 4096 for p in expected)

    def snapshot():
        state = [run(src, "git", "worktree", "list", "--porcelain", "-z")]
        for tree in (src, dest):
            verify(tree, rev, expected)
            admin = Path(run(tree, "git", "rev-parse", "--absolute-git-dir"))
            state.append(digest((admin / "index").read_bytes()))
            for name in expected:
                s = (tree / name).stat()
                state.append((s.st_dev, s.st_ino, s.st_mode, s.st_mtime_ns, s.st_ctime_ns))
        return state

    before = snapshot()
    samples = []
    for i, order in enumerate(itertools.islice(itertools.cycle(itertools.permutations(binaries)), 6), 1):
        for name in order:
            text, timing = run(dest, root / "meter", binaries[name], "compact").rsplit("\n", 1)
            require(text.startswith(f"{candidates} candidate files against {src}\nPreview only."), text)
            ms, rss, blocks = json.loads(timing)
            require(blocks == 0, "unexpected output blocks during preview")
            samples.append([i, name, ms, rss, blocks])
    require(snapshot() == before, "preview changed files or Git state")
    medians = {t: {k: round(statistics.median(r[j] for r in samples if r[1] == t), 3)
                   for j, k in enumerate(PREVIEW, 2)} for t in binaries}
    return dict(revision=rev, paths=len(expected), candidates=candidates, medians=medians, samples=samples)


PREVIEW = ["preview_ms", "maxrss_kib", "oublock"]


def benchmark(parent, binaries, packed=False, preview=False, launch=False):
    require(os.geteuid() and run(parent, "stat", "-f", "-c", "%T", ".") == "btrfs", "use non-root Btrfs")
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-linked-", dir=parent))
    print("Retained sources:", root, file=sys.stderr)
    ENV.update(TMPDIR=str(root), XDG_CONFIG_HOME=str(root / "isolated"))
    run(root, *shlex.split(os.environ.get("CC", "cc")), "-O2", "-Wall", "-Wextra", "-Werror",
        Path(__file__).resolve().with_name("meter.c"), "-o", root / "meter")
    cases = {}
    kinds = PACKED if packed or preview else ("clean", "dirty", "patch", "deep", "branch", "inline", "many", "large")
    if launch:
        kinds = [f"{tag}-{form}" for tag in LAUNCH for form in ("tip", "id")]
    if preview:
        ENV.update(GIT_OPTIONAL_LOCKS="0")
    time_field = "preview_ms" if preview else "ready_ms"
    for kind in kinds:
        cases[kind] = preview_case(root, kind, binaries) if preview else run_case(root, kind, binaries, launch=launch)
        print(kind, {t: (v[time_field], v["maxrss_kib"]) for t, v in cases[kind]["medians"].items()},
              file=sys.stderr, flush=True)
    return dict(host=platform.platform(), git=run(root, "git", "--version"),
                binaries={k: digest(v.read_bytes()).hex() for k, v in binaries.items()},
                columns=["round", "tool", *(PREVIEW if preview else FIELDS)], cases=cases)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--parent", type=Path, required=True)
    cases = parser.add_mutually_exclusive_group()
    cases.add_argument("--packed", action="store_true", help="test packed repositories with three asset layouts")
    cases.add_argument("--preview", action="store_true", help="compare compact previews in linked packed checkouts")
    cases.add_argument("--launch", action="store_true", help="test small linked batches at HEAD and its full ID")
    args = parser.parse_args()
    binaries = {"previous": args.baseline.resolve(strict=True), "btree": args.binary.resolve(strict=True)}
    require(not binaries["previous"].samefile(binaries["btree"]), "supply a different baseline")
    print(json.dumps(benchmark(args.parent.resolve(strict=True), binaries, args.packed, args.preview, args.launch), indent=2))
