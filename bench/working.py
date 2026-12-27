#!/usr/bin/env python3
"""Measure source, a private TypeScript dependency and in-tree outputs. No network or package manager."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import sys
import tempfile

from compression import snapshot, usage
from run import ENV, digest, require, run

MODES = ("git", "linked", "zstd")
FOLDERS = ("src", "build", "node_modules")


def module(index, edit=0):
    rows = []
    for j in range(196):
        token = digest(f"{index}-{j}".encode()).hex()[:24]
        rows.append(f'    {{ id: {index*196+j}, category: "group-{index:03}", '
                    f'action: "event-{j:04}", token: "{token}" }},\n')
    return (f"// Status records for package {index:03}.\nexport const records = [\n"
            + "".join(rows) + f"]\nexport const count = records.length + {edit}\n")


def project(root):
    source = root / "source"
    run(root, "git", "init", "-qb", "main", source)
    (source / "src").mkdir()
    for i in range(80):
        (source / f"src/m{i}.ts").write_text(module(i))
    main = "".join(f'import {{ count as c{i} }} from "./m{i}"\n' for i in range(80))
    main += "declare const console: {log: (size: number) => void}\n"
    main += "console.log(" + "+".join(f"c{i}" for i in range(80)) + ")\n"
    (source / "src/index.ts").write_text(main)
    options = dict(target="ES2022", module="Node16", lib=["ES2022"], strict=True,
                   rootDir="src", outDir="build", sourceMap=True, declaration=True,
                   incremental=True, tsBuildInfoFile="build/state.tsbuildinfo")
    (source / "tsconfig.json").write_text(json.dumps(dict(compilerOptions=options, include=["src"])))
    (source / ".gitignore").write_text("node_modules/\nbuild/\n")
    run(source, "git", "add", "--", ".")
    run(source, "git", "-c", "user.name=Bench", "-c", "user.email=bench@example.invalid",
        "commit", "-qm", "TypeScript project")
    return source


def materialize(package, target):
    # Deliberately model independent package files, not a package manager
    # with a shared hard-link or reflink cache.
    for p in sorted(package.rglob("*")):
        require(not p.is_symlink(), "choose a local TypeScript package without symlinks")
        if p.is_file():
            dest = target / "node_modules/typescript" / p.relative_to(package)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(p.read_bytes())


def check(tree, compressed):
    checksum = hashlib.sha256()
    for name in FOLDERS:
        for p in sorted((tree / name).rglob("*")):
            require(not p.is_symlink(), "unexpected symlink")
            if p.is_file():
                require(p.stat().st_nlink == 1, "unexpected hard link")
                label = os.getxattr(p, "btrfs.compression") if "btrfs.compression" in os.listxattr(p) else None
                require(label == (b"zstd" if compressed else None), "unexpected compression inheritance")
                checksum.update(str(p.relative_to(tree)).encode() + b"\0" + digest(p.read_bytes()))
    return checksum.hexdigest()


def validate(root, sample):
    name = sample["mode"]
    require(name in MODES, "invalid checkout")
    tree = root / name
    require(tree.resolve() == tree and run(tree, "git", "status", "--porcelain") == "M src/m7.ts",
            "unexpected working files")
    require(sample["snapshot"] == [snapshot(tree / d) for d in FOLDERS], "result changed")
    require(sample["sha256"] == check(tree, name == "zstd"), "data or policy changed")


def build(binary, root, source, package, mode):
    tree = root / mode
    if mode == "git":
        run(source, "git", "worktree", "add", "-q", "--detach", tree)
    else:
        run(source, binary, "add", tree, "--linked", *(["--zstd"] if mode == "zstd" else []))
    require(not run(tree, "git", "status", "--porcelain"), "not clean at creation")
    materialize(package, tree)
    for edit in (0, 1):
        if edit:
            (tree / "src/m7.ts").write_text(module(7, edit))
        run(tree, "node", "./node_modules/typescript/bin/tsc", "-p", ".")
        require(run(tree, "node", "./build/index.js") == str(80 * 196 + edit), "wrong program output")
    data = dict(mode=mode, snapshot=[snapshot(tree / d) for d in FOLDERS],
                sha256=check(tree, mode == "zstd"))
    validate(root, data)
    return data


def prepare(binary, parent, package):
    require(run(parent, "stat", "-f", "-c", "%T", ".") == "btrfs", "choose a Btrfs parent")
    meta = json.loads((package / "package.json").read_text())
    require(meta["name"] == "typescript" and meta["version"] == "6.0.3", "expected TypeScript 6.0.3")
    root = Path(tempfile.mkdtemp(dir=parent, prefix="bloodtrees-typescript-"))
    print("Retained fixture:", root, file=sys.stderr)
    ENV.update(XDG_CONFIG_HOME=str(root / "xdg"), GIT_OPTIONAL_LOCKS="0", TMPDIR=str(root))
    source = project(root)
    before = snapshot(source / "src")
    rows = [build(binary, root, source, package, name) for name in MODES]
    require(len({s["sha256"] for s in rows}) == 1, "tools produced different bytes")
    require(snapshot(source / "src") == before and not run(source, "git", "status", "--porcelain"),
            "primary changed")
    result = dict(host=platform.platform(), binary_sha256=digest(binary.read_bytes()).hex(),
                  git=run(root, "git", "--version"), node=run(root, "node", "--version"),
                  typescript=meta["version"], commit=run(source, "git", "rev-parse", "HEAD"),
                  baseline=before, samples=rows)
    (root / "runs.json").write_text(json.dumps(result, indent=2))
    print(root)


def report(root):
    data = json.loads((root / "runs.json").read_text())
    require([s["mode"] for s in data["samples"]] == list(MODES), "unexpected samples")
    require(snapshot(root / "source/src") == data.pop("baseline"), "source changed")
    for sample in data["samples"]:
        validate(root, sample)
        del sample["snapshot"]
        sample.update(usage(root / (sample["mode"] + ".txt"), sample["mode"] == "zstd"))
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    require(os.geteuid() != 0, "run the benchmark as an ordinary user")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("binary", type=Path, nargs="?")
    cli.add_argument("--typescript", type=Path, help="trusted local TypeScript 6.0.3 directory")
    cli.add_argument("--parent", type=Path)
    cli.add_argument("--report", type=Path)
    args = cli.parse_args()
    if args.report:
        report(args.report.resolve(strict=True))
    elif args.binary and args.typescript and args.parent:
        prepare(args.binary.resolve(strict=True), args.parent.resolve(strict=True),
                args.typescript.resolve(strict=True))
    else:
        cli.error("provide BINARY --parent DIR --typescript DIR or --report FIXTURE")
