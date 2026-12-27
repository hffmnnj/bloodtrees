#!/usr/bin/env python3
"""Measure ignored node_modules listing on two linked Linux Btrfs worktrees."""
import argparse
import json
import os
from pathlib import Path
import platform
import shlex
import statistics
import sys
import tempfile

from pool import unique
from run import ENV, digest, payload, require, run

WIDTH = 96
ELIGIBLE = {"dist/index.js": 0, "dist/index.css": 1}


def package_name(i):
    if i % 16 == 0:
        return f"@tüte/pkg-{i:03d}+β"
    if i % 16 == 1:
        return f"pkg-{i:03d} [x]#"
    return f"pkg-{i:03d}"


def package_files(i):
    tag = "-café+#" if i % 13 == 0 else ""
    rows = ["package.json", "README.md", "dist/index.js", "dist/index.css"]
    rows += [f"lib/{group}/{n:02d}{tag}.js"
             for group in ("core", "util") for n in range(46)]
    require(len(rows) == WIDTH, "wrong package width")
    return rows


def fixture(root, packages):
    src = root / "source"
    run(root, "git", "init", "-q", "-b", "main", src)
    (src / ".git/info/exclude").write_bytes(b"node_modules/\n")
    run(src, "git", "-c", "user.name=Benchmark", "-c", "user.email=bench@example.invalid",
        "commit", "--allow-empty", "-qm", "seed")
    trees = [root / "a", root / "b"]
    for tree in trees:
        run(src, "git", "worktree", "add", "-q", "--detach", tree)
    paths, eligible = [], []
    for tree in trees:
        for i in range(packages):
            package = package_name(i)
            base = tree / "node_modules" / package
            for sub in ("dist", "lib/core", "lib/util"):
                (base / sub).mkdir(parents=True, exist_ok=True)
            for j, name in enumerate(package_files(i)):
                rel = Path("node_modules") / package / name
                path = tree / rel
                if name in ELIGIBLE:
                    size = 4096 * (1 + (i + ELIGIBLE[name]) % 4)
                    data = payload(f"eligible:{rel.as_posix()}", size)
                    eligible.append(path)
                else:
                    size = 0 if (i + j) % 7 == 0 else 1 + (i * 31 + j * 17) % 1024
                    data = payload(f"tiny:{rel.as_posix()}", size)
                path.write_bytes(data)
                paths.append(path)
    per_tree = packages * 2
    require(len(paths) == 2 * packages * WIDTH and len(eligible) == 2 * per_tree,
            "wrong fixture counts")
    for left, right in zip(eligible[:per_tree], eligible[per_tree:]):
        require(left.relative_to(trees[0]) == right.relative_to(trees[1]) and
                left.read_bytes() == right.read_bytes(), "eligible copies differ")
    return src, trees, paths, eligible


def stamp(paths):
    rows = []
    for path in paths:
        st = path.stat()
        rows.append((st.st_dev, st.st_ino, st.st_mode, st.st_mtime_ns, st.st_ctime_ns,
                     st.st_nlink, digest(path.read_bytes())))
    return rows


def state(src, trees, paths):
    everywhere = [src, *trees]
    status = [run(tree, "git", "--no-optional-locks", "status", "--porcelain")
              for tree in everywhere]
    require(not any(status), "dirty source or destination")
    ignored = [digest(run(tree, "git", "--no-optional-locks", "ls-files", "-z", "--others",
                          "--ignored", "--exclude-standard").encode()).hex() for tree in trees]
    return status, ignored, stamp(paths)


def measure(src, tools, meter, trees, expected):
    samples, reference, scopes = [], None, None
    for round_no in range(6):
        order = list(tools)
        if round_no % 2:
            order.reverse()
        for name in order:
            text = run(src, meter, tools[name], "space", "--include-ignored", "--json")
            report, last = text.rsplit("\n", 1)
            ms, rss, writes = json.loads(last)
            doc = json.loads(report)
            require(writes == 0, "space wrote output blocks")
            require(doc["complete"] and doc["worktrees"] == len(trees) and
                    doc["matched_bytes"] == expected and len(doc["repositories"]) == 1,
                    "wrong or incomplete space report")
            amounts = [row["matched_bytes"] for row in doc["repositories"][0]["worktrees"]]
            require(amounts == [0, expected], "wrong per-tree sharing estimate")
            rows = {row["name"]: row for row in doc["scopes"]}
            require(rows["node_modules"]["matched_bytes"] == expected and
                    all(row["matched_bytes"] == 0 for key, row in rows.items() if key != "node_modules") and
                    all(row["unavailable"] == 0 for row in rows.values()), "wrong scope accounting")
            if reference is None:
                reference, scopes = report, doc["scopes"]
            else:
                require(report == reference, "tools produced different JSON")
            samples.append([name, ms, rss, writes])
    medians = {}
    for name in tools:
        rows = [row for row in samples if row[0] == name]
        require(len(rows) == 6, "missing samples")
        medians[name] = dict(median_ms=round(statistics.median(row[1] for row in rows), 3),
                             peak_kib_median=statistics.median(row[2] for row in rows),
                             output_blocks_median=statistics.median(row[3] for row in rows))
    return dict(samples=samples, medians=medians, scopes=scopes, per_tree=[0, expected],
                report_sha256=digest(reference.encode()).hex())


def benchmark(tools, parent, packages):
    require(platform.system() == "Linux" and
            run(parent, "stat", "-f", "-c", "%T", ".") == "btrfs" and
            os.statvfs(parent).f_bsize == 4096, "use Linux Btrfs with 4 KiB blocks")
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-listing-", dir=parent)).resolve()
    print(f"Retained fixture: {root}", file=sys.stderr, flush=True)
    ENV.update(XDG_CONFIG_HOME=str(root / "xdg"), GIT_OPTIONAL_LOCKS="0", TMPDIR=str(root))
    meter = root / "meter"
    run(root, *shlex.split(os.environ.get("CC", "cc")), "-O2", "-Wall", "-Wextra", "-Werror",
        Path(__file__).resolve().with_name("meter.c"), "-o", meter)
    src, trees, paths, eligible = fixture(root, packages)
    per_tree = packages * 2
    sizes = [path.stat().st_size for path in eligible]
    private = [unique([path]) for path in eligible]
    require(private == sizes, "eligible files must have private block-aligned extents")
    allocated = unique(eligible)
    require(allocated == sum(private), "eligible files started shared")
    donor = unique(eligible[:per_tree])
    expected = allocated - donor
    require(donor == sum(sizes[:per_tree]) and expected == sum(sizes[per_tree:]) and expected > 0,
            "extent union does not match repeated data")
    initial = state(src, trees, paths)
    result = measure(src, tools, meter, trees, expected)
    require(state(src, trees, paths) == initial and unique(eligible) == allocated,
            "survey changed files, extents or Git state")
    return dict(host=platform.platform(), git=run(src, "git", "--version"),
                binaries={name: digest(path.read_bytes()).hex() for name, path in tools.items()},
                packages=packages, worktrees=len(trees), files_per_package=WIDTH,
                names_per_tree=packages * WIDTH, names_total=len(paths),
                eligible_per_tree=per_tree, tiny_per_tree=packages * (WIDTH - 2),
                eligible_bytes_per_tree=sum(sizes[:per_tree]), extent_union_bytes=allocated,
                donor_extent_bytes=donor, matched_bytes=expected, runs_per_binary=6,
                columns=["tool", "wall_ms", "peak_process_kib", "output_blocks"], **result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--parent", type=Path, required=True)
    parser.add_argument("--packages", type=int, default=512)
    args = parser.parse_args()
    require(args.packages > 0, "--packages must be positive")
    tools = {"previous": args.baseline.resolve(strict=True), "btree": args.binary.resolve(strict=True)}
    print(json.dumps(benchmark(tools, args.parent.resolve(strict=True), args.packages), indent=2))
