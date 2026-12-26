#!/usr/bin/env python3
"""Build bloodtrees using its own checkouts. Run on a trusted, committed tree."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def run(cwd, *args):
    return subprocess.check_output(args, cwd=cwd, text=True, timeout=180).strip()


def main():
    cli = Path(sys.argv[1]).absolute()
    compiler = sys.argv[2] if len(sys.argv) > 2 else "blood"
    root = Path(tempfile.mkdtemp(prefix="btree-dogfood-")).resolve()
    print("Retained fixture:", root, flush=True)
    origin = Path(__file__).resolve().parents[1]
    repo = root / "primary"
    run(root, "git", "clone", "--quiet", "--no-local", origin, repo)
    revision = run(repo, "git", "rev-parse", "HEAD")
    original = (repo / "README.md").read_bytes()
    (repo / "README.md").write_bytes(b"private primary edits\n")

    def checkout(i):
        path = root / f"worker {i}"
        run(repo, cli, "add", "--linked", path)
        assert run(path, "git", "rev-parse", "HEAD") == revision
        assert run(path, "git", "status", "--porcelain") == ""
        assert (path / "README.md").read_bytes() == original
        with (path / "README.md").open("ab") as f:
            f.write(f"\nworker {i}\n".encode())
        return path

    with ThreadPoolExecutor(max_workers=8) as pool:
        copies = list(pool.map(checkout, range(8)))
    assert run(repo, cli, "wt", "list", "--porcelain").count("worktree ") == 9
    assert (repo / "README.md").read_bytes() == b"private primary edits\n"
    for i, path in enumerate(copies):
        assert (path / "README.md").read_bytes() == original + f"\nworker {i}\n".encode()
    print(f"{revision}: 8 concurrent checkouts and 9 isolated edits")

    tree = copies[0]
    admin = Path(run(tree, "git", "rev-parse", "--absolute-git-dir"))
    out = admin / "bloodtrees/build"
    binary = out / ("btree.exe" if os.name == "nt" else "btree")
    run(tree, cli, "run", "--", compiler, "build", "-o", binary)
    assert run(tree, binary, "--version") == run(repo, cli, "--version")
    assert run(tree, binary, "wt", "list", "--porcelain") == run(repo, "git", "worktree", "list", "--porcelain")
    keep = out / "unmanaged"
    keep.write_bytes(b"keep")
    preview = run(tree, cli, "clean")
    print(preview)
    assert binary.is_file() and "Reclaimable: 0 files" not in preview
    removed = run(tree, cli, "clean", "--apply")
    assert removed == preview.splitlines()[0].replace("Reclaimable:", "Removed:")
    assert not binary.exists() and keep.read_bytes() == b"keep"
    print("Rebuilt CLI ran successfully; cleanup matched preview and preserved the unmanaged file.")


if __name__ == "__main__":
    main()
