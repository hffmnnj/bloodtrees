#!/usr/bin/env python3
"""Build browser bundles and source maps with Bun, then measure dist/ only. No downloads."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import sys
import tempfile

from dependencies import COUNT, MODES, compact, copies
from compression import snapshot, usage
from run import ENV, digest, require, run

# A small client search index, five independent sections and a smaller
# landing page. One entry point receives a different edit per checkout.
COUNTS = (2048, 2048, 2048, 2048, 2048, 256)


def make_source(root):
    src = root / "source"
    run(root, "git", "init", "-qb", "main", src)
    (src / ".gitignore").write_text("dist/\n")
    (src / "src").mkdir()
    for section, count in enumerate(COUNTS):
        records = []
        for i in range(count):
            key = hashlib.sha256(f"{section}:{i}".encode()).hexdigest()[:18]
            records.append(dict(id=key, label=f"Record {i} in section {section}", active=i % 3 != 0,
                                path=f"/browse/{section}/items/{key}", order=i))
        text = "const rows = " + json.dumps(records, indent=2) + ";\n"
        text += "const count: number = rows.filter(r => r.active).length;\nconsole.log(count);\n"
        (src / f"src/page{section}.ts").write_text(text)
    run(src, "git", "add", "--", "src", ".gitignore")
    run(src, "git", "-c", "user.name=Benchmark", "-c", "user.email=bench@example.invalid", "commit", "-qm", "site")
    return src


def check(tree, edit, execute):
    expected = set()
    content = hashlib.sha256()
    for i, count in enumerate(COUNTS):
        name = f"page{i}.js"
        expected.update([name, name + ".map"])
        value = count - (count + 2) // 3 + (edit if not i else 0)
        if execute:
            require(run(tree, "node", f"dist/{name}") == str(value), "wrong browser entry output")
        mapping = json.loads((tree / "dist" / (name + ".map")).read_text())
        require(mapping["version"] == 3 and mapping["mappings"] and mapping["sourcesContent"], "bad source map")
    folder = tree / "dist"
    require({p.name for p in folder.iterdir()} == expected, "unexpected outputs")
    for p in sorted(folder.iterdir()):
        require(p.is_file() and not p.is_symlink() and p.stat().st_nlink == 1, "unexpected file")
        content.update(digest(p.read_bytes()))
    admin = Path(run(tree, "git", "rev-parse", "--absolute-git-dir"))
    require(run(tree, "git", "status", "--porcelain") == "M src/page0.ts", "wrong edit")
    return [content.hexdigest(), snapshot(folder), snapshot(tree / "src"), digest((admin / "index").read_bytes()).hex(),
            run(tree, "git", "rev-parse", "HEAD")]


def verify(trees, *, execute=False):
    return [check(tree, i, execute) for i, tree in enumerate(trees, 1)]


def prepare(tool, parent):
    require(run(parent, "stat", "-f", "-c", "%T", ".") == "btrfs", "choose a Btrfs parent")
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-web-builds-", dir=parent))
    print("Retained fixture:", root, file=sys.stderr, flush=True)
    ENV.update(XDG_CONFIG_HOME=str(root / "isolated"), TMPDIR=str(root), GIT_OPTIONAL_LOCKS="0")
    src = make_source(root)
    data = dict(host=platform.platform(), git=run(src, "git", "--version"), bun=run(src, "bun", "--version"),
                node=run(src, "node", "--version"), binary=digest(tool.read_bytes()).hex(),
                source=snapshot(src / "src"), trees_per_mode=COUNT, runs={})
    for mode in MODES:
        trees = copies(root, mode)
        for i, tree in enumerate(trees, 1):
            run(src, "git", "worktree", "add", "-q", "--detach", tree)
            entry = tree / "src/page0.ts"
            entry.write_text(entry.read_text().replace("console.log(count)", f"console.log(count + {i})"))
            run(tree, "bun", "build", "--target=browser", "--minify", "--sourcemap=external", "--outdir=dist",
                *(f"./src/page{j}.ts" for j in range(len(COUNTS))))
        before = verify(trees, execute=True)
        files = [p for t in trees for p in (t / "dist").iterdir()]
        hashes = [row[0] for row in before]
        require(len(set(hashes)) == COUNT, "edits did not reach bundles")
        require(data.setdefault("output_hashes", hashes) == hashes, "builds differ between storage policies")
        require(data.setdefault("outputs", len(files)) == len(files), "path count differs")
        size = sum(p.stat().st_size for p in files)
        require(data.setdefault("logical_bytes", size) == size, "not the same files")
        row = compact(tool, src, trees, mode, "--web")
        require(verify(trees, execute=True) == before and snapshot(src / "src") == data["source"], "tree or source changed")
        print(mode, row, file=sys.stderr, flush=True)
        data["runs"][mode] = dict(row, checks=before)
    (root / "runs.json").write_text(json.dumps(data, indent=2))
    print(root)


def report(root):
    ENV.update(XDG_CONFIG_HOME=str(root / "isolated"), TMPDIR=str(root), GIT_OPTIONAL_LOCKS="0")
    data = json.loads((root / "runs.json").read_text())
    require(snapshot(root / "source/src") == data.pop("source"), "primary changed")
    require(list(data["runs"]) == list(MODES), "missing policies")
    for mode, row in data["runs"].items():
        require(verify(copies(root, mode)) == row.pop("checks"), "checkout changed")
        row.update(usage(root / f"{mode}.txt", mode not in ("plain", "pool")))
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    require(os.geteuid() != 0, "run unprivileged")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("binary", type=Path, nargs="?")
    cli.add_argument("--parent", type=Path)
    cli.add_argument("--report", type=Path)
    args = cli.parse_args()
    if args.report:
        report(args.report.resolve(strict=True))
    elif args.binary and args.parent:
        prepare(args.binary.resolve(strict=True), args.parent.resolve(strict=True))
    else:
        cli.error("provide BINARY --parent DIR or --report FIXTURE")
