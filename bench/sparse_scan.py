#!/usr/bin/env python3
"""Cost of asking Git for a sparse storage inventory before sharing any data."""
import argparse
import json
import os
from pathlib import Path
import platform
import shlex
import statistics
import subprocess
import sys
import tempfile

from pool import unique
from run import ENV, digest, payload, require, run

WIDTH, SIZE = 512, 4096


def prepare(root, projects, visible=None):
    src, one, two = (root / name for name in ("source", "one", "two"))
    run(root, "git", "init", "-q", "-b", "main", src)

    def pipe(args, text):
        return subprocess.check_output(["git", *args], input=text, cwd=src, text=True, env=ENV, timeout=120).strip()

    # Reuse Git's tree object to keep the benchmark fixture small. No need
    # to create, stage or delete a full copy of the omitted files.
    blobs = [root / f"part-{i:04}.bin" for i in range(WIDTH)]
    for f in blobs:
        f.write_bytes(payload(f.name, SIZE))
    ids = pipe(["hash-object", "-w", "--stdin-paths"], "".join(f"{p}\n" for p in blobs)).splitlines()
    require(len(set(ids)) == WIDTH, "unexpected Git object count")
    subtree = pipe(["mktree"], "".join(f"100644 blob {oid}\t{p.name}\n" for oid, p in zip(ids, blobs)))
    tree = pipe(["mktree"], "".join(f"040000 tree {subtree}\tapp-{i:04}\n" for i in range(projects)))
    head = pipe(["-c", "user.name=Bench", "-c", "user.email=bench@example.invalid", "commit-tree", tree], "apps\n")
    run(src, "git", "update-ref", "HEAD", head)
    for target in (src, one, two):
        if target != src:
            run(src, "git", "worktree", "add", "-q", "--detach", "--no-checkout", target, head)
        if visible is None:
            run(target, "git", "sparse-checkout", "set", "--cone", "--sparse-index", "--", "app-0000")
            run(target, "git", "-c", "index.version=4", "read-tree", "-mu", head)
        else:
            # A full Git index with tracked paths missing from disk.
            # Never remove files to set up this measurement.
            run(target, "git", "-c", "index.version=4", "read-tree", head)
            for i in range(visible):
                run(target, "git", "checkout-index", "--", *(f"app-{i:04}/{p.name}" for p in blobs))
    return head, (src, one, two), {p.name: digest(p.read_bytes()) for p in blobs}


def snapshot(trees, head, expected, projects):
    indexes, files = [], []
    for tree in trees:
        require(run(tree, "git", "rev-parse", "HEAD") == head and
                not run(tree, "git", "status", "--porcelain", "--ignored"), "changed Git state")
        admin = Path(run(tree, "git", "rev-parse", "--absolute-git-dir"))
        index = (admin / "index").read_bytes()
        require(int.from_bytes(index[4:8], "big") == 4 and
                int.from_bytes(index[8:12], "big") == WIDTH + projects - 1, "unexpected sparse index")
        indexes.append(digest(index))
        require({f.name for f in tree.iterdir()} == {".git", "app-0000"}, "expanded working tree")
        visible = sorted((tree / "app-0000").iterdir())
        require([f.name for f in visible] == sorted(expected), "wrong selection")
        for f in visible:
            require(not f.is_symlink() and f.stat().st_nlink == 1 and
                    digest(f.read_bytes()) == expected[f.name], "unexpected file data")
            files.append(f)
    identities = [(p.stat().st_dev, p.stat().st_ino, p.stat().st_mtime_ns) for p in files]
    return (indexes, identities), unique(files)


def benchmark(root, tools, projects):
    ENV.update(GIT_OPTIONAL_LOCKS="0", XDG_CONFIG_HOME=str(root / "xdg"), TMPDIR=str(root))
    meter = root / "meter"
    run(root, *shlex.split(os.environ.get("CC", "cc")), "-O2", "-Wall", "-Wextra", "-Werror",
        Path(__file__).resolve().with_name("meter.c"), "-o", meter)
    head, trees, expected = prepare(root, projects)
    src, one, two = trees
    initial, before = snapshot(trees, head, expected, projects)
    require(before == 3 * WIDTH * SIZE, "fixture must start with three private copies")
    predicted = before - WIDTH * SIZE
    pool = ["compact", "--pool", one, two]
    cases = {"space": (src, ["space", "--json"]), "pool": (src, pool), "pair": (one, ["compact"])}
    result = {}
    for name, (cwd, args) in cases.items():
        samples, reference = [], None
        for i in range(6):
            for tool in (reversed(tools) if i % 2 else tools):
                report, last = run(cwd, meter, tools[tool], *args).rsplit("\n", 1)
                ms, rss, writes = json.loads(last)
                require(writes == 0 and (reference is None or report == reference), "write or different prediction")
                reference = report
                if name == "space":
                    doc = json.loads(report)
                    require(doc["complete"] and doc["matched_bytes"] == predicted, "wrong estimate")
                elif name == "pool":
                    require(f"Preview only: {predicted} matching private bytes" in report, "wrong pool")
                else:
                    require(f"{WIDTH} candidate files" in report and "Preview only" in report, "wrong pairs")
                samples.append([tool, ms, rss, writes])
        medians = {t: [round(statistics.median(s[i] for s in samples if s[0] == t), 3) for i in (1, 2)]
                   for t in tools}
        result[name] = dict(medians=medians, samples=samples)
        print(name, medians, file=sys.stderr, flush=True)
    require(snapshot(trees, head, expected, projects) == (initial, before), "preview caused changes")
    run(src, tools["btree"], *pool, "--apply")
    final, after = snapshot(trees, head, expected, projects)
    require(initial == final and before - after == predicted, "physical savings disagreed with estimate")
    repeat = json.loads(run(src, tools["btree"], "space", "--json"))
    require(repeat["complete"] and repeat["matched_bytes"] == 0, "unexpected repeat savings")
    return dict(host=platform.platform(), git=run(src, "git", "--version"), revision=head,
                binaries={label: digest(p.read_bytes()).hex() for label, p in tools.items()},
                paths_per_tree=WIDTH * projects, selected=WIDTH, entries=WIDTH + projects - 1,
                before=before, after=after, predicted=predicted,
                columns=["tool", "elapsed_ms", "peak_process_kib", "output_blocks"], results=result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--projects", type=int, choices=(512, 4096), default=512)
    parser.add_argument("--parent", type=Path, required=True)
    args = parser.parse_args()
    parent = args.parent.resolve(strict=True)
    require(os.geteuid() and run(parent, "stat", "-f", "-c", "%T", ".") == "btrfs", "use non-root Btrfs")
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-inventory-", dir=parent))
    print("Retained fixture:", root, file=sys.stderr)
    tools = {"previous": args.baseline.resolve(strict=True)} if args.baseline else {}
    tools["btree"] = args.binary.resolve(strict=True)
    print(json.dumps(benchmark(root, tools, args.projects), indent=2))
