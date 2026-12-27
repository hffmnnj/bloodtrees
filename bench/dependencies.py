#!/usr/bin/env python3
"""Compare four private TypeScript installs per storage policy. No downloads."""
import argparse
import json
import os
from pathlib import Path
import platform
import sys
import tempfile
import time

from working import ENV, check, digest, materialize, project, require, run, snapshot, usage

MODES = ("plain", "pool", "zstd", "small", "both")
COUNT = 4


def copies(root, mode):
    return [root / f"{mode}-{i}" for i in range(COUNT)]


def stamp(tree):
    index = Path(run(tree, "git", "rev-parse", "--absolute-git-dir")) / "index"
    return [snapshot(tree / "node_modules"), digest(index.read_bytes()).hex(),
            run(tree, "git", "rev-parse", "HEAD"), run(tree, "git", "status", "--porcelain")]


def compact(tool, source, trees, mode, scope="--dependencies"):
    result = {}
    if mode in ("zstd", "small", "both"):
        cmd = [tool, "compact", "--zstd", scope, *trees, "--json"]
        if mode != "zstd":
            cmd.append("--small-files")
        preview = json.loads(run(source, *cmd))
        require(preview["complete"] and not preview["apply"] and preview["files"] > 0, "missing candidates")
        start = time.monotonic()
        actual = json.loads(run(source, *cmd, "--apply"))
        result["compress_ms"] = round(1000 * (time.monotonic() - start), 3)
        require(actual == dict(preview, apply=True), "apply did not match preview")
        require(json.loads(run(source, *cmd))["files"] == 0, "not idempotent")
        result.update({k: actual[k] for k in ("files", "reused_files", "input_bytes", "estimated_savings_bytes")})
    if mode in ("pool", "both"):
        cmd = [tool, "compact", "--pool", scope, *trees]
        preview = run(source, *cmd)
        start = time.monotonic()
        applied = run(source, *cmd, "--apply")
        result["share_ms"] = round(1000 * (time.monotonic() - start), 3)
        require(applied == preview.replace("Preview only:", "Remapped"), "pool disagrees with preview")
        result["pooled_bytes"] = int(applied.splitlines()[-1].split()[1])
        require("Preview only: 0 matching" in run(source, *cmd), "pool not idempotent")
    return result


def prepare(binary, parent, package):
    require(run(parent, "stat", "-f", "-c", "%T", ".") == "btrfs", "choose a Btrfs parent")
    meta = json.loads((package / "package.json").read_text())
    require((meta["name"], meta["version"]) == ("typescript", "6.0.3"), "expected TypeScript 6.0.3")
    root = Path(tempfile.mkdtemp(dir=parent, prefix="bloodtrees-dependencies-"))
    print("Retained fixture:", root, file=sys.stderr, flush=True)
    ENV.update(XDG_CONFIG_HOME=str(root / "xdg"), GIT_OPTIONAL_LOCKS="0", TMPDIR=str(root))
    source = project(root)
    before = snapshot(source / "src")
    result = dict(host=platform.platform(), binary=digest(binary.read_bytes()).hex(),
                  git=run(root, "git", "--version"), node=run(root, "node", "--version"),
                  typescript=meta["version"], trees_per_mode=COUNT, runs={})
    hashes = set()
    for mode in MODES:
        trees = copies(root, mode)
        for tree in trees:
            run(source, "git", "worktree", "add", "--detach", "-q", tree)
            materialize(package, tree)
        initial = [stamp(t) for t in trees]
        require(all(not row[-1] for row in initial), "dirty checkout")
        row = compact(binary, source, trees, mode)
        for tree in trees:
            run(tree, "node", "./node_modules/typescript/bin/tsc", "-p", ".")
            require(run(tree, "node", "./build/index.js") == "15680", "wrong program output")
            hashes.add(check(tree, False))
        require(len(hashes) == 1 and [stamp(t) for t in trees] == initial, "content or identity changed")
        result["runs"][mode] = dict(row, checks=initial)
        print(mode, row, file=sys.stderr, flush=True)
    require(snapshot(source / "src") == before and not run(source, "git", "status", "--porcelain"), "source changed")
    result.update(sha256=hashes.pop(), baseline=before)
    (root / "runs.json").write_text(json.dumps(result, indent=2))
    print(root)


def report(root):
    ENV.update(XDG_CONFIG_HOME=str(root / "xdg"), GIT_OPTIONAL_LOCKS="0")
    data = json.loads((root / "runs.json").read_text())
    require(snapshot(root / "source/src") == data.pop("baseline"), "source changed")
    require(list(data["runs"]) == list(MODES), "missing samples")
    for mode in MODES:
        row = data["runs"][mode]
        trees = copies(root, mode)
        require(all(t.resolve() == t and check(t, False) == data["sha256"] for t in trees), "unexpected contents")
        require([stamp(t) for t in trees] == row.pop("checks"), "tree changed")
        row.update(usage(root / f"{mode}.txt", mode not in ("plain", "pool")))
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    require(os.geteuid() != 0, "run unprivileged")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path, nargs="?")
    parser.add_argument("--typescript", type=Path)
    parser.add_argument("--parent", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.report:
        report(args.report.resolve(strict=True))
    elif args.binary and args.parent and args.typescript:
        prepare(*(p.resolve(strict=True) for p in (args.binary, args.parent, args.typescript)))
    else:
        parser.error("provide BINARY --parent DIR --typescript DIR or --report FIXTURE")
