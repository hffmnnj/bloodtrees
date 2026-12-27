#!/usr/bin/env python3
"""Build offline as the caller. Read separately collected compsize reports, never run as root."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import sys
import tempfile
import time

from cargo import LIB, MAIN
from run import ENV, digest, require, run, seed


# Exercise a second, dependency-heavy executable without checking in a build tree.
DEPS = """
[dependencies]
serde = { version = "=1.0.230", features = ["derive"] }
serde_json = "=1.0.157"
"""
JSON_MAIN = r'''
#[derive(serde::Serialize, serde::Deserialize)]
struct Record { name: String, bytes: usize }
fn main() {
    let input = r#"[{"name":"src","bytes":4096},{"name":"lib","bytes":8192},{"name":"src","bytes":4096}]"#;
    let records: Vec<Record> = serde_json::from_str(input).unwrap();
    let text = records.iter().map(|r| format!("{} {}", r.name, r.bytes)).collect::<Vec<_>>().join("\n");
    for (key, size) in extent_report::totals(&text) { println!("{key}: {size} bytes"); }
}
'''
MODES = {"default": [], "zstd": ["--zstd"], "lean": ["--lean-cargo"], "both": ["--lean-cargo", "--zstd"]}


def snapshot(out):
    fingerprint = hashlib.sha256()
    files = {}
    for path in sorted(out.rglob("*")):
        require(not path.is_symlink(), "unexpected symlink")
        if path.is_file():
            st = path.stat()
            with path.open("rb") as f:
                os.fsync(f.fileno())
            key = st.st_dev, st.st_ino
            if key not in files:
                files[key] = digest(path.read_bytes())
            fingerprint.update(str((str(path.relative_to(out)), key, st.st_size, st.st_mtime_ns)).encode())
            fingerprint.update(files[key])
    return fingerprint.hexdigest()


def project(root, with_deps):
    src = seed(root, [])
    body = JSON_MAIN if with_deps else MAIN
    manifest = '[package]\nname="extent-report"\nversion="0.1.0"\nedition="2021"\n'
    (src / "Cargo.toml").write_text(manifest + (DEPS if with_deps else ""))
    (src / "src/lib.rs").write_text(LIB)
    (src / "src/main.rs").write_text(body)
    run(src, "cargo", "generate-lockfile", "--offline")
    run(src, "git", "add", "--", "Cargo.toml", "Cargo.lock", "src")
    run(src, "git", "-c", "user.name=Bench", "-c", "user.email=bench@example.invalid",
        "commit", "-qm", "Cargo compression fixture")
    return src, body


def build(root, binary, src, body, name, mode):
    tree = root / name
    run(src, binary, "add", tree, "--linked")
    out = src / ".git/worktrees" / name / "bloodtrees/build"
    exe = out / "cargo/debug/extent-report"
    require(not out.exists(), "expected fresh output")
    times = []
    previous = None
    for step in ("initial", "noop", "edit"):
        if step == "edit":
            (tree / "src/main.rs").write_text(body.replace("{size} bytes", "{size} B"))
        start = time.monotonic_ns()
        run(tree, binary, "run", *MODES[mode], "--", "cargo", "build", "--frozen", "-q", "-j", "3")
        times.append(round((time.monotonic_ns() - start) / 1e6, 3))
        unit = "B" if step == "edit" else "bytes"
        require(run(tree, exe) == f"lib: 8192 {unit}\nsrc: 8192 {unit}", "wrong build output")
        current = digest(exe.read_bytes())
        require((current == previous) == (step == "noop"), "unexpected change to executable")
        previous = current
    require(not (tree / "target").exists(), "unmanaged build output")
    require(run(tree, "git", "status", "--porcelain") == "M src/main.rs", "unexpected edit")
    compressed = "--zstd" in MODES[mode]
    for path in (out, exe):
        require(("btrfs.compression" in os.listxattr(path)) == compressed, "unexpected inheritance")
        if compressed:
            require(os.getxattr(path, "btrfs.compression") == b"zstd", "wrong compression")
    inc = out / "cargo/debug/incremental"
    require(any(p.is_file() for p in inc.rglob("*")) == ("--lean-cargo" not in MODES[mode]),
            "unexpected incremental outputs")
    return dict(name=name, ms=times, digest=snapshot(out))


def prepare(parent, binary, deps):
    require(run(parent, "stat", "-f", "-c", "%T", ".") == "btrfs", "choose a Btrfs parent")
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-compression-", dir=parent))
    print(f"Retained fixture: {root}", file=sys.stderr)
    ENV.update(XDG_CONFIG_HOME=str(root / "xdg"), TMPDIR=str(root))
    for k in list(ENV):
        if k.startswith(("CARGO_PROFILE_", "CARGO_BUILD_", "RUSTC_")) or k in (
                "CARGO_INCREMENTAL", "CARGO_ENCODED_RUSTFLAGS", "RUSTFLAGS"):
            ENV.pop(k)
    src, body = project(root, deps)
    samples = []
    names = list(MODES)
    for i in range(len(names)):
        for mode in names[i:] + names[:i]:
            samples.append(build(root, binary, src, body, f"{i + 1}-{mode}", mode))
    require(not run(src, "git", "status", "--porcelain"), "changed primary")
    result = dict(host=platform.platform(), binary_sha256=digest(binary.read_bytes()).hex(),
                  git=run(src, "git", "--version"), rustc=run(src, "rustc", "--version"),
                  cargo=run(src, "cargo", "--version"), fixture=run(src, "git", "rev-parse", "HEAD"),
                  lock_sha256=digest((src / "Cargo.lock").read_bytes()).hex(), serde=deps,
                  phases=["initial", "noop", "edit"], samples=samples)
    (root / "builds.json").write_text(json.dumps(result, indent=2))
    print(root)


def usage(path, compressed):
    lines = path.read_text().splitlines()
    require(lines[0].startswith("Processed ") and "Disk Usage" in lines[1], "expected compsize -xb")
    totals = {fields[0]: int(fields[2]) for fields in map(str.split, lines[2:])}
    require(totals["TOTAL"] > 0 and totals["TOTAL"] == sum(v for k, v in totals.items() if k != "TOTAL"),
            "invalid disk usage")
    require(("zstd" in totals) == compressed, "unexpected encoding")
    return dict(disk_bytes=totals["TOTAL"], zstd_bytes=totals.get("zstd", 0))


def report(root):
    data = json.loads((root / "builds.json").read_text())
    expected = {f"{i}-{mode}" for i in range(1, 5) for mode in MODES}
    require(len(data["samples"]) == len(expected) and {s["name"] for s in data["samples"]} == expected,
            "incomplete or duplicated build samples")
    for row in data["samples"]:
        name = row["name"]
        out = root / "source/.git/worktrees" / name / "bloodtrees/build"
        require(out.resolve() == out and snapshot(out) == row.pop("digest"), "build changed")
        row.update(usage(root / f"{name}.txt", "--zstd" in MODES[name[2:]]))
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    require(os.geteuid() != 0, "run builds and report processing as a normal user")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path, nargs="?")
    parser.add_argument("--parent", type=Path)
    parser.add_argument("--serde", action="store_true", help="requires cached serde and serde_json")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.report:
        report(args.report.resolve(strict=True))
    elif args.binary and args.parent:
        prepare(args.parent.resolve(strict=True), args.binary.resolve(strict=True), args.serde)
    else:
        parser.error("provide BINARY --parent DIRECTORY or --report FIXTURE")
