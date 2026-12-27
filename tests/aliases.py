#!/usr/bin/env python3
"""Exercise both executable names without resolving away a symlink."""
import json
from pathlib import Path
import sys
import tempfile

from compat import GIT, git, ok, run, show


def main():
    long, short = (Path(arg).absolute() for arg in sys.argv[1:])
    assert long.is_file() and short.is_file() and short.stem == "btree" and long != short
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-aliases-")).resolve()
    print("Retained fixture:", scratch)
    repo = scratch / "repo with spaces"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "commit", "--allow-empty", "-qm", "init")

    def check(args, *, valid=True, reference=None):
        expected = run([reference or long, *args], repo)
        assert (expected.returncode == 0) == valid, show(expected)
        for binary in ([long, short] if reference else [short]):
            got = run([binary, *args], repo)
            assert (got.returncode, got.stdout, got.stderr) == (
                expected.returncode, expected.stdout, expected.stderr
            ), f"{binary} {args}: {show(got)} != {show(expected)}"

    check(["--version"])
    check(["--help"])
    check(["unknown-command"], valid=False)
    check(["space", "--apply"], valid=False)
    survey = run([long, "space", "--json"], repo)
    if survey.returncode == 0:
        data = json.loads(survey.stdout)
        assert data["complete"] and data["worktrees"] == data["matched_bytes"] == 0
    else:
        assert b"Btrfs" in survey.stdout + survey.stderr, show(survey)
    check(["space", "--json"], valid=survey.returncode == 0)
    check(["-C", str(repo), "worktree", "list", "--porcelain", "-z"], reference=GIT)
    check(["worktree", "list", "--bogus-aliases"], valid=False, reference=GIT)

    values = ["a with spaces", "--flag=value with spaces", str(repo / "spaced name.txt")]
    probe = "import json,sys; print(json.dumps(sys.argv[1:]))"
    for binary in (long, short):
        result = ok([binary, "run", "--", sys.executable, "-c", probe, *values], repo)
        assert json.loads(result.stdout) == values, show(result)
    print("ok: btree alias matches bloodtrees")


if __name__ == "__main__":
    main()
