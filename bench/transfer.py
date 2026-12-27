#!/usr/bin/env python3
"""Measure conversion of deep, partially staged checkouts in both directions."""
import argparse
import itertools
import json
import os
from pathlib import Path
import platform
import shlex
import statistics
import sys
import tempfile

from pool import unique
from run import ENV, digest, exclusive, payload, require, run, seed


def state(tree):
    git = lambda *args: run(tree, "git", "--no-optional-locks", *args)
    return [git("rev-parse", "HEAD"), git("ls-files", "-sz"), git("status", "--porcelain", "-z", "-uall")]


def prepare(root, count):
    paths = [f"data/apps/group-{i // 64:03}/src/runtime/service/handlers/generated/v1/{i:04}.bin"
             for i in range(count)]
    primary = seed(root, [(p, p, 4096) for p in paths])
    linked = root / "linked"
    run(primary, "git", "worktree", "add", "--detach", "-q", linked)
    solo = root / "solo"
    run(root, "git", "clone", "-q", "--local", primary, solo)
    for tree in (linked, solo):
        for name in paths[:6]:
            (tree / name).write_bytes(payload(f"stage:{name}", 4096))
        run(tree, "git", "add", "--", *paths[:6])
        for name in paths[3:9]:
            (tree / name).write_bytes(payload(f"edit:{name}", 4096))
        (tree / paths[-1]).unlink()
        (tree / "local").mkdir()
        (tree / "local/untracked").write_bytes(payload("untracked", 4096))
        (tree / "local/dangling").symlink_to("../missing")
        (tree / "build").mkdir()
        (tree / "build/cache").write_bytes(payload("exclude", 262144))
        run(tree, "git", "write-tree")  # populate cache-tree before recording the source index
    expected = {p.relative_to(solo).as_posix(): digest(p.read_bytes()) for parent in ("data", "src")
                for p in (solo / parent).rglob("*") if p.is_file()}
    for name in (".gitignore", "local/untracked"):
        expected[name] = digest((solo / name).read_bytes())
    require(state(linked) == state(solo), "source states disagree")
    return primary, linked, solo, expected


def check(tree, want, contents):
    require(state(tree) == want, "HEAD, staging or working status differs")
    link = tree / "local/dangling"
    require(link.is_symlink() and os.readlink(link) == "../missing", "dangling symlink lost")
    require(not (tree / "build").exists(), "ignored output copied")
    for name, content in contents.items():
        path = tree / name
        require(not path.is_symlink() and path.stat().st_nlink == 1 and digest(path.read_bytes()) == content, name)


def measure(root, meter, tools, target, primary, source, expected):
    want = state(source)
    index = Path(run(source, "git", "rev-parse", "--absolute-git-dir")) / "index"
    stamp = digest(index.read_bytes())
    measured = [source / name for name in expected if (source / name).stat().st_size == 4096]
    before = unique(measured)
    require(before == len(measured) * 4096, "source extents")
    samples = []
    indexes = {}
    for i, order in enumerate(itertools.permutations(["previous", "btree", "compact"])):
        for label in order:
            dest = root / f"{target}-{i}-{label}"
            tool = tools["previous" if label == "previous" else "btree"]
            cmd = [meter, tool, "convert", "--to", target, dest, "--detach"]
            if label == "compact":
                cmd += ["--compact-index"]
            if target == "worktree":
                cmd += ["--repo", primary]
            text, line = run(source, *cmd).rsplit("\n", 1)
            preview, _, preview_writes = json.loads(line)
            require(not dest.exists() and "Preview only" in text and not preview_writes, "preview wrote files")
            text, line = run(source, *cmd, "--apply").rsplit("\n", 1)
            apply, peak, writes = json.loads(line)
            require("Original retained" in text and not run(dest, "git", "branch", "--show-current"), "not detached")
            require((dest / ".git").is_file() == (target == "worktree"), "wrong registration")
            check(dest, want, expected)
            path = Path(run(dest, "git", "rev-parse", "--absolute-git-dir")) / "index"
            header = path.read_bytes()[:8]
            version = int.from_bytes(header[4:], "big")
            require(header[:4] == b"DIRC" and version == (4 if label == "compact" else 2), "index format")
            sizes = dict(version=version, bytes=path.stat().st_size, private_bytes=exclusive([path]))
            require(indexes.setdefault(label, sizes) == sizes, "index measurement changed")
            added = unique(measured + [dest / p.relative_to(source) for p in measured]) - before
            require(added == 0, "copied 4 KiB working data")
            require(state(source) == want and digest(index.read_bytes()) == stamp, "source Git state changed")
            samples.append([label, preview, apply, peak, writes, added])
    for name, value in expected.items():
        require(digest((source / name).read_bytes()) == value, "source content changed")
    medians = {label: [round(statistics.median(s[i] for s in samples if s[0] == label), 3) for i in range(1, 6)]
               for label in indexes}
    print(target, medians, indexes, file=sys.stderr, flush=True)
    return dict(files=len(expected) + 1, measured_bytes=before, indexes=indexes, medians=medians, samples=samples)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--parent", type=Path, required=True)
    args = parser.parse_args()
    parent = args.parent.resolve(strict=True)
    require(os.geteuid() and run(parent, "stat", "-f", "-c", "%T", ".") == "btrfs", "use non-root Btrfs")
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-conversion-", dir=parent))
    print("Retained fixture:", root, file=sys.stderr, flush=True)
    ENV.update(GIT_OPTIONAL_LOCKS="0", XDG_CONFIG_HOME=str(root / "xdg"), TMPDIR=str(root))
    tools = {"previous": args.baseline.resolve(strict=True), "btree": args.binary.resolve(strict=True)}
    meter = root / "meter"
    run(root, *shlex.split(os.environ.get("CC", "cc")), "-O2", "-Wall", "-Wextra", "-Werror",
        Path(__file__).resolve().with_name("meter.c"), "-o", meter)
    primary, linked, solo, contents = prepare(root, 2048)
    print(json.dumps(dict(host=platform.platform(), git=run(root, "git", "--version"),
                          binaries={label: digest(p.read_bytes()).hex() for label, p in tools.items()},
                          columns=["tool", "preview_ms", "apply_ms", "peak_kib", "output_blocks", "extra_work_bytes"],
                          standalone=measure(root, meter, tools, "standalone", primary, linked, contents),
                          worktree=measure(root, meter, tools, "worktree", primary, solo, contents)), indent=2))
