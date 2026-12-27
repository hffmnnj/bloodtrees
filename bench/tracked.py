#!/usr/bin/env python3
"""Measure space scans over full, partly materialized and empty Git worktrees."""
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
from run import ENV, digest, inode, require, run, verify
from rescan import observed_files
from sparse_scan import prepare, WIDTH, SIZE
from stream import fixture, twins


def snapshot(trees, head, files, projects, visible):
    paths, indexes = [], []
    for tree in trees:
        require(run(tree, "git", "rev-parse", "HEAD") == head, "revision changed")
        admin = Path(run(tree, "git", "rev-parse", "--absolute-git-dir"))
        index = (admin / "index").read_bytes()
        require(index[:8] == b"DIRC\0\0\0\4" and int.from_bytes(index[8:12], "big") == projects * WIDTH,
                "unexpected Git index size")
        changes = run(tree, "git", "status", "--porcelain", "-z", "--ignored")
        require(changes.count("\0") == (projects - visible) * WIDTH, "unexpected Git status")
        indexes.append((digest(index), digest(changes.encode())))
        require({p.name for p in tree.iterdir()} == {".git", *(f"app-{i:04}" for i in range(visible))},
                "unexpected files")
        for i in range(visible):
            group = list((tree / f"app-{i:04}").iterdir())
            require({p.name for p in group} == files.keys(), "wrong file list")
            for p in sorted(group):
                require(not p.is_symlink() and p.stat().st_nlink == 1 and
                        digest(p.read_bytes()) == files[p.name], "unexpected file data")
                paths.append(p)
    return (indexes, [(inode(p), p.stat().st_mtime_ns) for p in paths]), unique(paths)


def profile(root, tools, meter, projects, visible, rounds=6):
    root.mkdir()
    head, trees, expected = prepare(root, projects, visible)
    src, one, two = trees
    initial, before = snapshot(trees, head, expected, projects, visible)
    predicted = 2 * WIDTH * SIZE * visible
    require(before == 3 * WIDTH * SIZE * visible, "fixture is not private")

    def preview(want):
        samples, reference = [], None
        for i in range(rounds):
            for name in (reversed(tools) if i % 2 else tools):
                report, last = run(src, meter, tools[name], "space", "--json").rsplit("\n", 1)
                ms, rss, writes = json.loads(last)
                require(writes == 0 and (reference is None or reference == report), "preview mismatch")
                reference = report
                doc = json.loads(report)
                require(doc["complete"] and doc["worktrees"] == 2 and doc["matched_bytes"] == want, doc)
                require(doc["scopes"][0]["candidates"] == 2 * WIDTH * visible, "unexpected eligibility")
                samples.append([name, ms, rss, writes])
        medians = {t: [round(statistics.median(s[i] for s in samples if s[0] == t), 3) for i in (1, 2)]
                   for t in tools}
        # IN_OPEN, outside the timing loop. The first primary directory
        # contains WIDTH potential donors whether shared or private.
        opened = {t: observed_files(binary, src, src / "app-0000", 0x20, ()) for t, binary in tools.items()} if visible else {}
        if visible:
            require(opened["btree"] == (WIDTH if want else 0), "unexpected donor opens")
        print(projects * WIDTH, visible * WIDTH, medians, opened, file=sys.stderr, flush=True)
        return dict(matched=want, medians=medians, distinct_donors_opened=opened, samples=samples)

    first = preview(predicted)
    require(snapshot(trees, head, expected, projects, visible) == (initial, before), "preview changed files")
    run(src, tools["btree"], "compact", "--pool", one, two, "--apply")
    final, after = snapshot(trees, head, expected, projects, visible)
    require(initial == final and before - after == predicted, "physical result disagreed with preview")
    repeat = preview(0) if visible else None
    require(snapshot(trees, head, expected, projects, visible) == (initial, after), "repeat changed files")
    return dict(revision=head, paths_per_tree=projects * WIDTH, present_per_tree=visible * WIDTH,
                unique_before=before, unique_after=after, first=first, repeat=repeat)


def reclaim(root, tools):
    """Measure a single existing, unoptimized Git worktree per revision."""
    for tag, groups in twins():
        src, info, expected, current = fixture(root, tag, groups)
        dest = root / tag
        run(src, "git", "worktree", "add", "-q", "--detach", dest, info["target_revision"])
        paths = [dest / n for n in expected]

        def state():
            verify(src, info["donor_revision"], current)
            verify(dest, info["target_revision"], expected)
            admin = Path(run(dest, "git", "rev-parse", "--absolute-git-dir"))
            return digest((admin / "index").read_bytes()), [(inode(p), p.stat().st_mtime_ns) for p in paths]

        start, before = state(), unique(paths)
        require(before == info["target_bytes"], "unexpected initial sharing")
        previews = {}
        for name, binary in tools.items():
            doc = json.loads(run(src, binary, "space", "--json"))
            require(doc["complete"] and doc["worktrees"] == 1, "incomplete estimate")
            previews[name] = doc["matched_bytes"]
            report = run(src, binary, "compact", "--pool", dest)
            require(f"Preview only: {previews[name]} matching" in report and unique(paths) == before,
                    "wrong or destructive preview")
        run(src, tools["btree"], "compact", "--pool", dest, "--apply")
        after = unique(paths)
        require(start == state() and after == info["distinct_bytes"] and
                before - after == previews["btree"], "wrong extent union or working files")
        repeat = json.loads(run(src, tools["btree"], "space", "--json"))
        require(repeat["complete"] and not repeat["matched_bytes"], "not idempotent")
        yield dict(case=tag, revision=info["target_revision"], previews=previews, before=before, after=after)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--parent", type=Path, required=True)
    args = parser.parse_args()
    parent = args.parent.resolve(strict=True)
    require(os.geteuid() and run(parent, "stat", "-f", "-c", "%T", ".") == "btrfs", "use non-root Btrfs")
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-tracked-", dir=parent))
    print("Retained fixture:", root, file=sys.stderr)
    ENV.update(GIT_OPTIONAL_LOCKS="0", XDG_CONFIG_HOME=str(root / "xdg"), TMPDIR=str(root))
    meter = root / "meter"
    run(root, *shlex.split(os.environ.get("CC", "cc")), "-O2", "-Wall", "-Wextra", "-Werror",
        Path(__file__).resolve().with_name("meter.c"), "-o", meter)
    tools = {"previous": args.baseline.resolve(strict=True)} if args.baseline else {}
    tools["btree"] = args.binary.resolve(strict=True)
    print(json.dumps(dict(host=platform.platform(), git=run(root, "git", "--version"),
                          binaries={label: digest(p.read_bytes()).hex() for label, p in tools.items()},
                          columns=["tool", "elapsed_ms", "peak_process_kib", "output_blocks"],
                          existing_checkouts=list(reclaim(root, tools)),
                          results=[profile(root / f"case-{n}-{k}", tools, meter, n, k)
                                   for n, k in [(8, 8), (256, 1), (256, 0)]]), indent=2))
