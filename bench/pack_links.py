#!/usr/bin/env python3
"""Measure local hard-link pairs, compressed segments and smaller build outputs."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path

from pack import NAMES, fingerprint, load, usage
from run import digest, require, run


def local_pairs(tree):
    names = Counter()
    for path in (tree / "target").rglob("*"):
        info = path.lstat()
        if path.is_file() and info.st_nlink == 2 and 131072 <= info.st_size <= 1073741824:
            names[info.st_dev, info.st_ino, info.st_size] += 1
    return sorted(size for (_, _, size), count in names.items() if count == 2)


def measure(root, binary, name):
    before = load(root, "after")
    require(before["together"], "prepare with --together, run the default pass and measure combined-after.txt first")
    segments = name == "segments"
    small = name == "small"
    require(not (root / f"{name}.json").exists(), "already measured")
    trees = [root / name for name in NAMES]
    sizes = [size for tree in trees for size in local_pairs(tree)]
    args = ["compact", "--segments" if segments else "--zstd", *trees, "--json"]
    data = dict(
        host=before["host"], cargo=before["cargo"], rustc=before["rustc"], fixture=before["fixture"],
        lock_sha256=before["lock_sha256"], names=sum(t["names"] for t in before["samples"]),
        baseline_sha256=before["binary_sha256"], binary_sha256=digest(binary.read_bytes()).hex(),
        before=before["before"], compressed=before["after"], pair_sizes=sizes,
    )
    if segments or small:
        links = report_data(root, "links")
        data.update(pairs=links["after"], pairs_sha256=links["binary_sha256"])
    if small:
        previous = report_data(root, "segments")
        require(previous["pairs"] == data["pairs"], "unexpected segment baseline")
        data.update(segments=previous["after"], segments_sha256=previous["binary_sha256"])
        args.append("--link-pairs")
    for step in ("default", "preview", "apply", "repeat"):
        flags = [] if step == "default" else ["--small-files" if small else "--link-pairs"]
        if step == "apply":
            flags.append("--apply")
        raw = run(root / "source", root / "meter", binary, *args, *flags)
        report, metrics = (json.loads(line) for line in raw.splitlines() if line.strip())
        require(report["complete"] and report["apply"] == (step == "apply") and not report["unavailable"], report)
        require([row["path"] for row in report.pop("worktrees")] == list(map(str, trees)), "wrong scope")
        if segments:
            require(report["matched_bytes"] == report["segments"] * 131072, "wrong segment accounting")
            require((report["files"] == 0) == (step == "repeat"), "unexpected segment matches")
        else:
            require((report["files"] == 0) == (step in ("default", "repeat")), "unexpected files")
        ms, rss, blocks = metrics
        require(step == "apply" or not blocks, "preview wrote data")
        for sample, path in zip(before["samples"], trees, strict=True):
            require(fingerprint(path)["sha256"] == sample["sha256"], "build or Git state changed")
        if step == "apply":
            for key, value in report.items():
                if key != "apply":
                    require(value == data["preview"][key], f"applied {key} differs from preview")
            if small:
                require(4096 * report["files"] < report["input_bytes"] < 131072 * report["files"],
                        "unexpected size range")
            elif not segments:
                require(report["files"] == len(sizes) and report["input_bytes"] == sum(sizes), "pair accounting")
        data[step] = dict(ms=ms, maxrss_kib=rss, output_blocks=blocks, **report)
    with (root / f"{name}.json").open("x") as stream:
        json.dump(data, stream, indent=2)


def report_data(root, name):
    previous = load(root, "after")
    data = json.loads((root / f"{name}.json").read_text())
    require(previous["fixture"] == data["fixture"] and previous["after"] == data["compressed"], "wrong baseline")
    data["after"] = usage(root / f"combined-{name}.txt", True)
    return data


if __name__ == "__main__":
    require(os.geteuid() != 0, "run this harness without privileges")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("binary", type=Path, nargs="?")
    stage = cli.add_mutually_exclusive_group()
    stage.add_argument("--segments", action="store_const", const="segments", dest="name",
                       help="measure sharing after the hard-link pass")
    stage.add_argument("--small-files", action="store_const", const="small", dest="name",
                       help="measure smaller outputs after sharing compressed segments")
    cli.set_defaults(name="links")
    phase = cli.add_mutually_exclusive_group(required=True)
    phase.add_argument("--apply", type=Path, metavar="FIXTURE")
    phase.add_argument("--report", type=Path, metavar="FIXTURE")
    args = cli.parse_args()
    if args.report:
        root = args.report.resolve(strict=True)
        data = report_data(root, args.name)
        print(json.dumps(data, indent=2))
    elif args.binary:
        measure(args.apply.resolve(strict=True), args.binary.resolve(strict=True), args.name)
    else:
        cli.error("provide BINARY with --apply")
