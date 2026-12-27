#!/usr/bin/env python3
"""Btrfs exclusive data when checking out an older revision with scattered edits."""
import argparse
import json
from pathlib import Path
import platform
import resource
import statistics
import sys
import tempfile
import time

from run import ENV, digest, exclusive, payload, require, run, seed, verify


def measure(binary, parent, baseline):
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-pages-", dir=parent))
    print(f"Retained fixture: {root}", file=sys.stderr)
    require(run(root, "stat", "-f", "-c", "%T", ".") == "btrfs", "choose a Btrfs --parent")
    ENV["XDG_CONFIG_HOME"] = str(root / "isolated")
    size, page, changes = 16 << 20, 4096, 64
    name = "data/pages.bin"
    src = seed(root, [(name, "pages", size)])
    target = run(src, "git", "rev-parse", "HEAD")
    original = {p: digest((src / p).read_bytes()) for p in run(src, "git", "ls-files").splitlines()}
    with (src / name).open("r+b") as f:
        for i in range(changes):
            f.seek(i * (size // changes) + 8 * page)
            require(f.write(payload(f"patch-{i}", page)) == page, "short write")
    run(src, "git", "-c", "user.name=Bench", "-c", "user.email=bench@example.invalid", "commit", "-qam", "spread")
    head = run(src, "git", "rev-parse", "HEAD")
    current = {**original, name: digest((src / name).read_bytes())}
    verify(src, head, current)
    tools = {"Git": ["git", "worktree", "add", "--detach"],
             "Git (4 workers)": ["git", "-c", "checkout.workers=4", "-c",
                                 "checkout.thresholdForParallelism=16", "worktree", "add", "--detach"],
             "git twig": ["git", "twig", "new", "--detach"],
             "btree": [binary, "add", "--linked"]}
    if baseline:
        tools["previous"] = [baseline, "add", "--linked"]
    samples = []
    names = list(tools)
    for i in range(len(names)):
        for tool in names[i:] + names[:i]:
            dest = root / f"checkout-{len(samples)}"
            blocks = resource.getrusage(resource.RUSAGE_CHILDREN).ru_oublock
            start = time.perf_counter_ns()
            run(src, *tools[tool], dest, target)
            ms = round((time.perf_counter_ns() - start) / 1e6, 3)
            writes = resource.getrusage(resource.RUSAGE_CHILDREN).ru_oublock - blocks
            require((dest / ".git").is_file() and not dest.is_symlink(), "not a linked checkout")
            common = run(dest, "git", "rev-parse", "--path-format=absolute", "--git-common-dir")
            require((src / ".git").samefile(common), "unexpected registry")
            require(not run(dest, "git", "branch", "--show-current"), "not detached")
            verify(dest, target, original)
            verify(src, head, current)
            samples.append([i + 1, tool, ms, exclusive([dest / name]), writes])
    summary = {}
    for tool in names:
        rows = [x for x in samples if x[1] == tool]
        summary[tool] = [statistics.median(x[k] for x in rows) for k in (2, 3, 4)]
    return dict(host=platform.platform(), git=run(root, "git", "--version"),
                twig=run(root, "git", "twig", "--version"), filesystem="btrfs",
                binary_sha256=digest(binary.read_bytes()).hex(),
                baseline_sha256=digest(baseline.read_bytes()).hex() if baseline else None,
                head=head, target=target, file_bytes=size, changed_bytes=page * changes,
                columns=["round", "tool", "create_ms", "exclusive_file_bytes", "creation_ru_oublock"],
                medians=summary, samples=samples)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("binary", type=Path)
    cli.add_argument("--parent", type=Path, default=Path.cwd())
    cli.add_argument("--baseline", type=Path)
    args = cli.parse_args()
    baseline = args.baseline.resolve(strict=True) if args.baseline else None
    result = measure(args.binary.resolve(strict=True), args.parent.resolve(strict=True), baseline)
    # Keep each sample on one line so individual runs are easy to compare.
    samples = result.pop("samples")
    print(json.dumps(result, indent=2).removesuffix("\n}") + ',\n  "samples": [')
    print(",\n".join("    " + json.dumps(row) for row in samples))
    print("  ]\n}")
