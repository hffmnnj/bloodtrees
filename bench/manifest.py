#!/usr/bin/env python3
"""Linux managed-output overhead. Only the harness's fresh repositories are cleaned."""
import argparse
import json
import os
from pathlib import Path
import platform
import shlex
import statistics
import sys
import tempfile

from run import ENV, digest, require, run

CREATE = """
import os, sys
from pathlib import Path
out = Path(os.environ['BLOODTREES_OUT'])
for i in range(int(sys.argv[1])):
    if not i % 64:
        folder = out / f'cache-{i // 64:06d}' / 'src/library/vendor'
        folder.mkdir(parents=True)
    (folder / f'output-{i:06d}.object').write_bytes(i.to_bytes(8, 'big'))
"""
FIELDS = ["files", "round", "tool", "manifest_bytes", "run_ms", "run_maxrss_kib", "run_oublock",
          "rewritten", "clean_ms", "clean_maxrss_kib", "clean_oublock"]


def stamp(p):
    st = p.lstat()
    return st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns


def fixture(root, binary, previous, count, label):
    repo = root / label
    run(root, "git", "init", "-qb", "main", repo)
    run(repo, "git", "-c", "user.name=Benchmark", "-c", "user.email=bench@example.invalid",
        "commit", "--allow-empty", "-qm", "fixture")
    # Each tool must read a manifest produced by the same old executable.
    run(repo, previous, "run", "--", sys.executable, "-Bc", CREATE, str(count))
    state = repo / ".git/bloodtrees"
    out = state / "build"
    require(out.resolve(strict=True) == out and out.is_relative_to(root), "redirected output")
    keep = out / "personal"
    keep.write_bytes(b"not managed")
    original = stamp(keep)
    record = state / "outputs.json"
    before, contents = stamp(record), record.read_bytes()
    require(len(json.loads(contents)) == count, "wrong fixture size")
    files = sorted(out.rglob("*.object"))
    require(len(files) == count, "missing outputs")
    snapshots = [stamp(p) for p in files]

    def measure(*args):
        lines = run(repo, root / "meter", binary, *args).splitlines()
        return json.loads(lines[-1])

    noop = measure("run", "--", "/usr/bin/true")
    rewrite = int(stamp(record) != before)
    require(record.read_bytes() == contents, "manifest contents changed on no-op")
    for i, (p, st) in enumerate(zip(files, snapshots)):
        require(stamp(p) == st and p.read_bytes() == i.to_bytes(8, "big"), "managed output changed")
    expected = f"{count} files, {count * 8} logical bytes"
    require(expected in run(repo, binary, "clean"), "unexpected cleanup preview")
    require(repo.parent == root and out.resolve(strict=True) == out, "unexpected cleanup root")
    clean = measure("clean", "--apply")
    require(not any(os.path.lexists(p) for p in files), "cleanup missed outputs")
    require(stamp(keep) == original and keep.read_bytes() == b"not managed", "unmanaged file changed")
    require(not run(repo, "git", "status", "--porcelain"), "checkout changed")
    return [len(contents), *noop, rewrite, *clean]


def benchmark(binary, previous, parent):
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-manifest-", dir=parent))
    print("Retained fixtures:", root, file=sys.stderr)
    ENV.update(XDG_CONFIG_HOME=str(root / "isolated"), TMPDIR=str(root), GIT_OPTIONAL_LOCKS="0")
    run(root, *shlex.split(os.environ.get("CC", "cc")), "-std=c11", "-O2", "-Wall", "-Wextra",
        "-Werror", "-o", root / "meter", Path(__file__).resolve().with_name("meter.c"))
    tools = [("previous", previous), ("btree", binary)]
    rows, medians = [], {}
    for count in (64, 4096, 16384):
        for i in range(6):
            order = tools if i % 2 == 0 else reversed(tools)
            for name, exe in order:
                result = fixture(root, exe, previous, count, f"{count}-{i}-{name}")
                rows.append([count, i, name, *result])
        medians[count] = {}
        for name, _ in tools:
            samples = [r for r in rows if r[0] == count and r[2] == name]
            medians[count][name] = {key: round(statistics.median(r[j] for r in samples), 4)
                                    for j, key in enumerate(FIELDS) if j >= 3}
    return dict(host=platform.platform(), filesystem=run(root, "stat", "-f", "-c", "%T", "."),
                git=run(root, "git", "--version"), binary_sha256=digest(binary.read_bytes()).hex(),
                baseline_sha256=digest(previous.read_bytes()).hex(), columns=FIELDS, medians=medians, samples=rows)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("binary", type=Path)
    cli.add_argument("--baseline", required=True, type=Path)
    cli.add_argument("--parent", required=True, type=Path)
    args = cli.parse_args()
    report = benchmark(args.binary.resolve(strict=True), args.baseline.resolve(strict=True),
                       args.parent.resolve(strict=True))
    samples = report.pop("samples")
    print(json.dumps(report, indent=2).removesuffix("\n}") + ',\n  "samples": [')
    print(",\n".join("    " + json.dumps(row) for row in samples))
    print("  ]\n}")
