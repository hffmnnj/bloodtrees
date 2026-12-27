#!/usr/bin/env python3
"""Compare managed Cargo dev builds in fresh linked checkouts, offline on Linux Btrfs."""
import argparse
import json
import platform
import sys
import tempfile
import time
from pathlib import Path

from pool import unique
from run import ENV, digest, require, run, seed


# No crates to download. Edit only the reporting code between builds.
LIB = """\
use std::collections::BTreeMap;
pub fn totals(lines: &str) -> BTreeMap<&str, usize> {
    let mut sums = BTreeMap::new();
    for line in lines.lines() {
        let (name, bytes) = line.split_once(' ').unwrap();
        *sums.entry(name).or_default() += bytes.parse::<usize>().unwrap();
    }
    sums
}
"""
MAIN = """\
fn main() {
    let totals = extent_report::totals("src 4096\\nlib 8192\\nsrc 4096");
    for (key, size) in totals { println!("{key}: {size} bytes"); }
}
"""


def build(tree, binary, mode, stage, out):
    flags = ["--lean-cargo"] if mode == "lean" else []
    start = time.perf_counter()
    run(tree, binary, "run", *flags, "--", "cargo", "build", "--frozen", "-q", "-j", "2")
    ms = round((time.perf_counter() - start) * 1000, 3)
    exe = out / "debug/extent-report"
    unit = "B" if stage == "edit" else "bytes"
    require(run(tree, exe) == f"lib: 8192 {unit}\nsrc: 8192 {unit}", "unexpected result")
    require(not (tree / "target").exists(), "build escaped managed storage")
    files = [p for p in out.rglob("*") if not p.is_symlink() and p.is_file()]
    inodes = {(s.st_dev, s.st_ino): s.st_size for s in map(Path.stat, files)}
    logical = sum(inodes.values())
    require(f", {logical} logical bytes in " in run(tree, binary, "status"),
            "reported size disagrees with unique inodes")
    caches = [p for p in files if "incremental" in p.relative_to(out).parts]
    if mode == "lean":
        require(not caches, "incremental output retained")
    return {"stage": stage, "ms": ms, "logical_bytes": logical, "extent_bytes": unique(files),
            "incremental_bytes": unique(caches), "executable_bytes": exe.stat().st_size}


def measure(root, binary):
    require(run(root, "stat", "-f", "-c", "%T", ".") == "btrfs", "requires Btrfs")
    ENV.update(CARGO_HOME=str(root / "cargo-home"), XDG_CONFIG_HOME=str(root / "xdg"))
    for k in list(ENV):
        if k.startswith(("CARGO_PROFILE_", "CARGO_BUILD_", "RUSTC_")) or k in (
                "CARGO_INCREMENTAL", "CARGO_ENCODED_RUSTFLAGS", "RUSTFLAGS"):
            ENV.pop(k)
    src = seed(root, [])
    (src / "Cargo.toml").write_text('[package]\nname="extent-report"\nversion="0.1.0"\nedition="2021"\n')
    (src / "src/lib.rs").write_text(LIB)
    (src / "src/main.rs").write_text(MAIN)
    run(src, "cargo", "generate-lockfile", "--offline")
    run(src, "git", "add", "--", "Cargo.toml", "Cargo.lock", "src")
    run(src, "git", "-c", "user.name=Bench", "-c", "user.email=bench@example.invalid",
        "commit", "-qm", "Cargo project")
    samples = []
    finished = {}
    for n, modes in enumerate((("default", "lean"), ("lean", "default")), 1):
        for mode in modes:
            tree = root / f"{n}-{mode}"
            run(src, binary, "add", tree, "HEAD", "--linked")
            admin = Path(run(tree, "git", "rev-parse", "--absolute-git-dir"))
            out = admin / "bloodtrees/build/cargo"
            require(not out.exists(), "expected a fresh output directory")
            exe = out / "debug/extent-report"
            for stage in ("initial", "noop", "edit"):
                if stage == "edit":
                    (tree / "src/main.rs").write_text(MAIN.replace(" bytes", " B"))
                result = build(tree, binary, mode, stage, out)
                samples.append({"round": n, "mode": mode, **result})
            require(run(tree, "git", "status", "--porcelain") == "M src/main.rs", "unexpected edits")
            finished[exe] = digest(exe.read_bytes())
    require(len(finished) == 4 and all(digest(p.read_bytes()) == v for p, v in finished.items()),
            "one build changed another executable")
    require(not run(src, "git", "status", "--porcelain"), "primary changed")
    return {"host": platform.platform(), "binary_sha256": digest(binary.read_bytes()).hex(),
            "rustc": run(src, "rustc", "--version"), "cargo": run(src, "cargo", "--version"),
            "fixture": run(src, "git", "rev-parse", "HEAD"), "samples": samples}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--parent", type=Path)
    args = parser.parse_args()
    root = Path(tempfile.mkdtemp(dir=args.parent, prefix="bloodtrees-cargo-")).resolve()
    print("Retained fixture:", root, file=sys.stderr)
    print(json.dumps(measure(root, args.binary.resolve(strict=True)), indent=2))
