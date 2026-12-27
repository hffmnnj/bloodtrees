#!/usr/bin/env python3
"""Compare old revisions and clean HEAD, measuring each command in a fresh process."""
import argparse
import hashlib
import itertools
import json
import os
from pathlib import Path
import platform
import shlex
import statistics
import subprocess
import sys
import tempfile
import time

from run import ENV, digest, exclusive, inode, payload, require, run, verify

BLOCK = 4096
COLUMNS = ["fixture", "round", "tool", "create_ms", "first_status_ms", "ready_ms",
           "maxrss_kib", "oublock", "exclusive_file_bytes"]


def single(tag):
    if tag == "text":
        target = b"".join((hashlib.shake_256(str(i).encode()).hexdigest(256).encode() + b"\n")
                          .ljust(BLOCK, b" ") for i in range(4096))
    else:
        size = (32 << 20) + 21 if tag == "clean" else (16 << 20) + 27
        target = payload(f"stream-{tag}-target", size)

    donor = bytearray(target)
    if tag != "clean":
        if tag == "longer":
            donor.extend(payload("stream-longer-tail", 8203))
        elif tag == "shorter":
            del donor[-8203:]
        span = min(len(target), len(donor))
        for i in range(64):
            if tag == "text":
                offset, edit = i * 262144 + 16384, b"New line!\n"
            else:
                offset = (i * span // (64 * BLOCK) + 2) * BLOCK
                edit = payload(f"stream-{tag}-edit-{i}", BLOCK)
            end = offset + len(edit)
            require(end <= span and edit != target[offset:end], "invalid edit")
            donor[offset:end] = edit
    yield "text.txt" if tag == "text" else "data.bin", target, donor


def batch(count, size, changed):
    # Include a growing file that crosses the 256 KiB patch threshold.
    for i in range(count):
        target = payload((i, count), size + 73)
        donor = bytearray(target)
        if i < changed:
            for j in range(8):
                offset = j * size // 8 + BLOCK
                donor[offset:offset + BLOCK] = payload((i, j), BLOCK)
            if i % 3 == 1:
                del donor[size - BLOCK + 45:]
            if i % 3 == 2:
                donor.extend(bytes(2 * BLOCK + 38))
        yield f"data/{i:03}.bin", target, donor


def uneven():
    # Put the large files together to expose schedulers that split by path count.
    for i in range(64):
        size = (2 << 20) + 59 if i < 8 else (256 << 10) + 27
        target = payload(("skew", i), size)
        donor = bytearray(target)
        for j in range(4):
            offset = j * 65536 + BLOCK
            donor[offset:offset + BLOCK] = payload(("edit", j, i), BLOCK)
        yield f"data/{i:03}.bin", target, donor


def layouts():
    # A shifted suffix can only be cloned at filesystem block boundaries.
    # Leave an incomplete last block and cross pipe windows mid-run.
    body = payload("layout", (4 << 20) + 73)
    start = 127 * BLOCK
    extra = payload("insertion", 16 * BLOCK)
    larger = body[:start] + extra + body[start:]
    gap = 3 << 20
    blank = body[:start] + bytes(gap) + body[start + gap:]
    yield "insert", [("image.bin", larger, body)]
    yield "delete", [("image.bin", body, larger)]
    yield "clear", [("image.bin", blank, body)]
    yield "extend", [("image.bin", body + bytes(gap), body)]
    yield "one-byte", [("image.bin", body[:start] + b"x" + body[start:], body)]
    yield "replace", [("image.bin", payload("replacement", len(body)), body)]


def rotations():
    # A numbered set of assets gains one new first member. The last
    # item either rotates into that slot or leaves the current version.
    for tag, count, size in (("rotate", 32, 1 << 20), ("advance", 32, 1 << 20),
                             ("tiles", 128, 65536), ("unchanged", 128, 65536)):
        old = [payload(f"{tag}:{i}", size) for i in range(count)]
        current = old if tag == "unchanged" else old[-1:] + old[:-1]
        if tag == "advance":
            current[0] = payload("newest", size)
        yield tag, [(f"assets/{i:03}.bin", old[i], current[i]) for i in range(count)]


def pages(nested=False):
    for tag, count, blocks in (("insert", 128, 8), ("remove", 128, 4),
                               ("changed", 64, 16), ("pair", 256, 2),
                               ("unrelated", 64, 16), ("clean", 128, 8)):
        files = []
        for i in range(count):
            wanted = payload((tag, i), blocks * BLOCK)
            edit = payload(("new", tag, i), BLOCK)
            at = i % blocks * BLOCK
            if tag == "insert":
                donor = edit + wanted
            elif tag == "remove":
                donor = wanted[BLOCK:]
            elif tag in ("changed", "pair"):
                donor = wanted[:at] + edit + wanted[at + BLOCK:]
            elif tag == "unrelated":
                donor = payload(("other", i), len(wanted))
            else:
                donor = wanted
            name = f"assets/pkg-{i:03}/release/lib/index.bin" if nested else f"assets/{i:03}.bin"
            files.append((name, wanted, donor))
        yield tag, files


def moves():
    # The first four donors have the same length as their targets. EOF
    # conveys no information about the aligned displacements inside them.
    body = payload("moved", 4 << 20)
    step = 32 * BLOCK
    header = payload("fresh", step)
    for name, donor in (("prepend", header + body[:-step]),
                        ("drop", body[step:] + header),
                        ("neighbors", b"".join(body[i + step:i + 2 * step] + body[i:i + step]
                                                for i in range(0, len(body), 2 * step))),
                        ("replace", payload("unrelated", len(body))),
                        ("unaligned", b"!" + body[:-1]),
                        ("longer", header + body)):
        yield name, [("image.bin", body, donor)]


def twins():
    # Every path is new to the checkout. Include a control with no
    # repeated objects and groups interleaved in Git tree order.
    for tag, groups, copies, size in (("pair", 1, 2, 4 << 20), ("fanout", 1, 16, 1 << 20),
                                      ("bundles", 8, 8, 256 << 10), ("pairs", 64, 2, 64 << 10),
                                      ("unique", 64, 1, 128 << 10)):
        contents = [payload((tag, i), size) for i in range(groups)]
        yield tag, [(f"copy-{j:03}/data-{i:03}", data, None)
                    for j in range(copies) for i, data in enumerate(contents)]


def edited_copies(root):
    # Start at the empty revision in the twins test. Supply just one
    # edited file per distinct blob at a different path in the source.
    inputs = dict(twins())
    inputs["tied"] = inputs["fanout"]
    for tag, files in inputs.items():
        src, info, expected, _ = fixture(root, tag, files)
        current = {}
        for name, data, _ in files:
            if not name.startswith("copy-000/"):
                break
            # The tied variant has no matching parent directory. All
            # 16 paths are equally close and request the same Git blob.
            path = "copy-007a/data-000" if tag == "tied" else f"rebuilt/{name}"
            source = src / path
            source.parent.mkdir(parents=True, exist_ok=True)
            changed = payload(("edit", name), BLOCK) + data[BLOCK:]
            source.write_bytes(changed)
            current[path] = digest(changed)
        run(src, "git", "add", "--", *current)
        run(src, "git", "-c", "user.name=Benchmark", "-c", "user.email=bench@example.invalid",
            "commit", "-qm", "edited donors")
        info["donor_revision"] = run(src, "git", "rev-parse", "HEAD")
        info["donor_bytes"] = info["distinct_bytes"]
        require(exclusive([src / name for name in current]) == info["donor_bytes"], "expected private donors")
        verify(src, info["donor_revision"], current)
        yield tag, src, info, expected, current


def large_copies(root):
    # Each packed clone uses the same commits as its loose counterpart.
    # Pack only after measuring the empty source; a later edit can turn
    # the requested object into a delta against the newer one.
    data = payload("big", 16 << 20)
    files = [(f"pkg/{k}.bin", data, None) for k in "ab"]
    src, info, expected, _ = fixture(root, "large", files)
    oid = run(src, "git", "rev-parse", info["target_revision"] + ":pkg/a.bin")
    current = {}
    for label in ("empty", "edit"):
        if label == "edit":
            changed = payload("header", BLOCK) + data[BLOCK:]
            (src / "after").mkdir()
            (src / "after/a.bin").write_bytes(changed)
            run(src, "git", "add", "--", "after")
            run(src, "git", "-c", "user.name=Benchmark", "-c", "user.email=bench@example.invalid",
                "commit", "-qm", "moved")
            current["after/a.bin"] = digest(changed)
        run(src, "git", "branch", label, "HEAD")
        meta = dict(info, donor_revision=run(src, "git", "rev-parse", "HEAD"),
                    donor_bytes=len(current) * len(data))
        for form in ("loose", "packed"):
            repo = src
            details = meta.copy()
            if form == "packed":
                repo = root / (label + "-packed")
                run(root, "git", "clone", "-q", "--no-local", "--branch", label, "--", src, repo)
                packs = list((repo / ".git/objects/pack").glob("*.idx"))
                require(packs, "no pack from transport clone")
                report = run(repo, "git", "verify-pack", "-v", *packs)
                rows = [s.split() for s in report.splitlines() if s.startswith(oid + " ")]
                require(len(rows) == 1 and len(rows[0]) in (5, 7), "missing target in pack")
                details["target_is_delta"] = len(rows[0]) == 7
            else:
                require((repo / ".git/objects" / oid[:2] / oid[2:]).is_file(), "expected loose target")
            verify(repo, meta["donor_revision"], current)
            if current:
                require(exclusive([repo / "after/a.bin"]) == len(data), "expected private donor")
            yield f"{label}-{form}", repo, details, expected, current


def fixture(root, tag, files):
    src = root / f"{tag}-source"
    run(root, "git", "init", "-q", "-b", "bench", src)
    targets, donors = {}, {}
    for name, target, donor in files:
        targets[name] = target
        if donor is not None:
            donors[name] = donor

    def commit(message, data):
        for name, content in data.items():
            path = src / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        run(src, "git", "add", "--", ".")
        flags = [] if data else ["--allow-empty"]
        run(src, "git", "-c", "user.name=Benchmark", "-c", "user.email=bench@example.invalid",
            "commit", *flags, "-qm", message)
        return run(src, "git", "rev-parse", "HEAD")

    if donors:
        require(donors.keys() == targets.keys(), "mixed donor fixture")
        revision = commit("target", targets)
        head = revision if targets == donors else commit("donor", donors)
    else:
        head = commit("empty", {})
        revision = commit("target", targets)
        require(not run(src, "git", "status", "--porcelain"), "dirty target")
        run(src, "git", "switch", "-q", "--detach", head)
    info = dict(files=len(targets), target_revision=revision, donor_revision=head,
                target_bytes=sum(map(len, targets.values())), donor_bytes=sum(map(len, donors.values())))
    current = {name: digest(data) for name, data in donors.items()}
    verify(src, head, current)
    if donors:
        exclusive([src / name for name in donors])  # Flush each source before its first run.
    else:
        info["distinct_bytes"] = sum(map(len, set(targets.values())))
    return src, info, {name: digest(data) for name, data in targets.items()}, current


def measure(meter, cmd, src, dest, info, expected, current, seen):
    rev = info["target_revision"]
    p = subprocess.run([meter, *cmd, dest, rev], cwd=src, env=ENV, capture_output=True,
                       text=True, timeout=300)
    require(p.returncode == 0, f"meter or command failed ({p.returncode}): {p.stdout} {p.stderr}")
    add, rss, writes = json.loads(p.stdout.splitlines()[-1])
    start = time.monotonic_ns()
    require(not run(dest, "git", "status", "--porcelain"), "dirty checkout")
    status = round((time.monotonic_ns() - start) / 1e6, 3)

    # All verification and extent queries are outside the measured commands.
    require((dest / ".git").is_file() and not (dest / ".git").is_symlink(), "not linked")
    common = run(dest, "git", "rev-parse", "--path-format=absolute", "--git-common-dir")
    require((src / ".git").samefile(common), "unexpected worktree registry")
    require(not run(dest, "git", "branch", "--show-current"), "not detached")
    verify(dest, rev, expected)
    verify(src, info["donor_revision"], current)
    paths = [dest / name for name in expected]
    for p in paths:
        identity = inode(p)
        require(identity not in seen, "checkout reused a working file inode")
        seen.add(identity)
    return [add, status, round(add + status, 3), rss, writes, exclusive(paths)]


def project(root):
    # Pin both sides. The working tree containing this script can have
    # edits; only committed objects from these exact revisions are used.
    latest = "ab0e091cf38028fb681125c53b2e11e47339dbd9"
    requests = [latest, "7045a61e43e56615b4a30d016bc56bc6b709f029", "65df88c87b418aac8ece94a36822efd707e7ba22"]
    src = root / "primary"
    repo = Path(__file__).resolve().parents[1]
    run(root, "git", "clone", "-q", "--no-local", "--no-checkout", "--", repo, src)
    require(any((src / ".git/objects/pack").glob("*.pack")), "expected a packed repository")
    for oid in requests:
        tree = src if oid == latest else root / f"expected-{oid[:7]}"
        if tree != src:
            run(root, "git", "clone", "-q", "--no-local", "--no-checkout", "--", src, tree)
        run(tree, "git", "checkout", "-q", "--detach", oid)
        names = run(tree, "git", "ls-files").splitlines()
        expected = {p: digest((tree / p).read_bytes()) for p in names}
        verify(tree, oid, expected)
        size = sum((tree / p).stat().st_size for p in names)
        if oid == latest:
            current, total = expected, size
            exclusive([src / p for p in names])
        info = dict(files=len(names), donor_revision=latest, target_revision=oid,
                    donor_bytes=total, target_bytes=size)
        yield oid[:7], src, info, expected, current


def repositories(root, cases, readers, relocate=False):
    for tag, files in cases.items():
        src, info, expected, current = fixture(root, tag, files)
        if relocate:
            run(src, "git", "mv", "--", "assets", "relocated")
            run(src, "git", "-c", "user.name=Benchmark", "-c", "user.email=bench@example.invalid",
                "commit", "-qm", "move donor directory")
            current = {"relocated/" + name.removeprefix("assets/"): value for name, value in current.items()}
            info["donor_revision"] = run(src, "git", "rev-parse", "HEAD")
            verify(src, info["donor_revision"], current)
        yield tag, src, info, expected, current
        if not readers:
            continue
        # An ordinary local clone would reuse the original loose objects.
        packed = root / f"{tag}-packed"
        run(root, "git", "clone", "-q", "--no-local", "--", src, packed)
        indexes = list((packed / ".git/objects/pack").glob("*.idx"))
        require(indexes, "transport clone produced no packs")
        report = run(packed, "git", "verify-pack", "-v", *indexes)
        deltas = sum(len(row.split()) == 7 and row.split()[1] == "blob" for row in report.splitlines())
        require(deltas, "no delta-compressed blobs found")
        verify(packed, info["donor_revision"], current)
        exclusive([packed / name for name in expected])
        yield f"{tag}-packed", packed, dict(info, delta_blobs=deltas), expected, current


def benchmark(binary, parent, baseline, case, retire):
    require(run(parent, "stat", "-f", "-c", "%T", ".") == "btrfs", "choose a Btrfs --parent")
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-stream-", dir=parent))
    print(f"Retained fixture: {root}", file=sys.stderr)
    ENV.update(XDG_CONFIG_HOME=str(root / "isolated"), TMPDIR=str(root))
    meter = root / "meter"
    run(root, *shlex.split(os.environ.get("CC", "cc")), "-std=c11", "-O2", "-Wall", "-Wextra",
        "-Werror", "-pedantic", "-o", meter, Path(__file__).resolve().with_name("meter.c"))
    commands = {"git": ["git", "worktree", "add", "--detach"], "btree": [binary, "add", "--linked"]}
    if baseline:
        commands["previous"] = [baseline, "add", "--linked"]
    samples, fixtures, medians = [], {}, {}
    repeated = case in ("twins", "native-twins")
    edited = case in ("edited-copies", "native-copies", "large-copies")
    columns = COLUMNS + (["unique_file_bytes"] if repeated else [])
    if edited:
        columns += ["added_file_bytes"]
    if case in ("native", "native-twins", "native-copies", "native-nested"):
        commands["btree"] = [binary, "wt", "add", "--detach"]
        if baseline:
            commands["previous"] = [baseline, "wt", "add", "--detach"]
        if case == "native-nested":
            cases = dict(pages(nested=True))
        elif not edited:
            cases = dict(twins() if repeated else rotations())
    elif case in ("rotations", "pages", "relocate", "nested", "moves", "twins", "project", "edited-copies"):
        commands.pop("git")
        commands["git-4"] = ["git", "-c", "checkout.workers=4", "-c", "checkout.thresholdForParallelism=16",
                             "worktree", "add", "--detach"]
        source = {"pages": pages, "relocate": pages, "nested": lambda: pages(nested=True),
                  "rotations": rotations, "moves": moves, "twins": twins}
        cases = {} if case in ("project", "edited-copies") else dict(source[case]())
    elif case == "large-copies":
        cases = {}
    elif case == "readers":
        cases = dict(many=batch(80, 256 << 10, 80), uneven=uneven(), large=batch(128, 256 << 10, 128))
    elif case == "layout":
        cases = dict(layouts())
    else:
        cases = {tag: single(tag) for tag in ("longer", "shorter", "text", "clean")}
        cases.update(mixed=batch(32, 1 << 20, 12), all=batch(16, 1 << 20, 16),
                     many=batch(80, 256 << 10, 80), few=batch(80, 256 << 10, 2))
    if case == "project":
        inputs = project(root)
    elif case == "large-copies":
        inputs = large_copies(root)
    elif edited:
        inputs = edited_copies(root)
    else:
        inputs = repositories(root, cases, case == "readers", case in ("relocate", "nested", "native-nested"))
    for tag, src, info, expected, current in inputs:
        fixtures[tag] = info
        registry = run(src, "git", "worktree", "list", "--porcelain", "-z")
        stamps = {src / name: (src / name).stat() for name in current}
        seen = {inode(path) for path in stamps}
        for i, order in enumerate(itertools.permutations(commands), 1):
            for tool in order:
                dest = root / f"{tag}-{i}-{tool}"
                values = measure(meter, commands[tool], src, dest, info, expected, current, seen)
                if repeated:
                    from pool import unique
                    # Per-inode exclusivity can report zero even though a
                    # complete copy exists. Count the actual union as well.
                    cost = unique([dest / name for name in expected])
                    if tool != "previous":
                        want = info["distinct_bytes"] if tool == "btree" else info["target_bytes"]
                        require(cost == want, f"{tag} {tool}: expected {want} bytes in union, got {cost}")
                    values.append(cost)
                if edited:
                    from pool import unique
                    # A single new page shared by two paths has zero
                    # per-inode exclusive bytes. Count that page once.
                    donors = list(stamps)
                    base = unique(donors)
                    cost = unique(donors + [dest / name for name in expected]) - base
                    require(base == info["donor_bytes"], "source allocation changed")
                    if tool != "previous":
                        shared = BLOCK * len(current) if current else info["distinct_bytes"]
                        want = shared if tool == "btree" else info["target_bytes"]
                        require(cost == want, f"{tag} {tool}: expected {want} new bytes, got {cost}")
                    values.append(cost)
                if case in ("rotations", "native") and tool != "previous":
                    private = info["target_bytes"] if tool in ("git", "git-4") else (1 << 20 if tag == "advance" else 0)
                    require(values[-1] == private, f"{tag} {tool}: expected {private} private bytes, got {values[-1]}")
                if case in ("pages", "relocate", "nested", "native-nested") and tool != "previous":
                    private = info["files"] * BLOCK if tag in ("remove", "changed", "pair") else 0
                    if tool in ("git", "git-4") or tag == "unrelated":
                        private = info["target_bytes"]
                    require(values[-1] == private, f"{tag} {tool}: expected {private} private bytes, got {values[-1]}")
                if case == "moves" and tool != "previous":
                    moved = {"prepend": 128 << 10, "drop": 128 << 10, "neighbors": 0, "longer": 0}
                    private = info["target_bytes"] if tool == "git-4" else moved.get(tag, info["target_bytes"])
                    require(values[-1] == private, f"{tag} {tool}: expected {private} private bytes, got {values[-1]}")
                for path, st in stamps.items():
                    after = path.stat()
                    require(os.path.samestat(after, st) and after.st_mtime_ns == st.st_mtime_ns, "source changed")
                samples.append([tag, i, tool, *values])
                if retire:
                    # Only our exact disposable registration, after measure() checked
                    # its identity, contents, HEAD, detached state and cleanliness.
                    now = run(src, "git", "worktree", "list", "--porcelain", "-z")
                    require(dest.parent == root and dest.resolve() == dest and
                            f"worktree {dest}" in now.split("\0"), "unexpected worktree path")
                    run(src, "git", "worktree", "remove", "--", dest)
                    require(not dest.exists() and run(src, "git", "worktree", "list", "--porcelain", "-z")
                            == registry, "registration not retired")
        medians[tag] = {}
        for tool in commands:
            rows = [r for r in samples if r[0] == tag and r[2] == tool]
            medians[tag][tool] = {columns[k]: round(statistics.median(r[k] for r in rows), 4)
                                  for k in range(3, len(columns))}
    return dict(host=platform.platform(), filesystem="btrfs", git=run(root, "git", "--version"),
                arguments={key: [*cmd[1:], "PATH", "REV"] for key, cmd in commands.items()},
                binary_sha256=digest(binary.read_bytes()).hex(),
                baseline_sha256=digest(baseline.read_bytes()).hex() if baseline else None,
                fixtures=fixtures, columns=columns, medians=medians, samples=samples)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("binary", type=Path)
    cli.add_argument("--parent", type=Path, required=True)
    cli.add_argument("--baseline", type=Path)
    cases = cli.add_mutually_exclusive_group()
    cases.add_argument("--layout", dest="case", action="store_const", const="layout", help="shifted, zeroed and unrelated data")
    cases.add_argument("--readers", dest="case", action="store_const", const="readers", help="many changed files, loose and packed")
    cases.add_argument("--rotations", dest="case", action="store_const", const="rotations", help="occupied asset names vs four-worker Git")
    cases.add_argument("--native", dest="case", action="store_const", const="native", help="same assets via wt add and stock git worktree add")
    cases.add_argument("--pages", dest="case", action="store_const", const="pages", help="8–64 KiB assets with shifted, changed or unrelated pages")
    cases.add_argument("--relocate", dest="case", action="store_const", const="relocate", help="same page edits after moving the source directory")
    cases.add_argument("--nested", dest="case", action="store_const", const="nested", help="moved packages with the same filename")
    cases.add_argument("--project", dest="case", action="store_const", const="project", help="three pinned Bloodtrees revisions, requires full history")
    cases.add_argument("--moves", dest="case", action="store_const", const="moves", help="equal-length files with moved sections and controls")
    cases.add_argument("--twins", dest="case", action="store_const", const="twins", help="repeated blobs with no source files")
    cases.add_argument("--edited-copies", dest="case", action="store_const", const="edited-copies",
                       help="repeated blobs with one renamed and edited source file each")
    cases.add_argument("--large-copies", dest="case", action="store_const", const="large-copies",
                       help="two copies of a large file, loose or packed, with and without an edited donor")
    cases.add_argument("--native-copies", dest="case", action="store_const", const="native-copies",
                       help="edited copies using wt add and stock git worktree add")
    cases.add_argument("--native-nested", dest="case", action="store_const", const="native-nested",
                       help="moved packages with the same filename using wt add and stock Git")
    cases.add_argument("--native-twins", dest="case", action="store_const", const="native-twins", help="same new files via wt add and stock git worktree add")
    cli.add_argument("--retire", action="store_true", help="retire verified disposable worktrees after measuring")
    args = cli.parse_args()
    baseline = args.baseline.resolve(strict=True) if args.baseline else None
    result = benchmark(args.binary.resolve(strict=True), args.parent.resolve(strict=True), baseline, args.case, args.retire)
    samples = result.pop("samples")
    print(json.dumps(result, indent=2).removesuffix("\n}") + ',\n  "samples": [')
    print(",\n".join("    " + json.dumps(row) for row in samples))
    print("  ]\n}")
