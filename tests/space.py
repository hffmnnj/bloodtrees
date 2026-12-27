#!/usr/bin/env python3
"""Read-only `btree space` savings report on Linux Btrfs.
Usage: python3 tests/space.py ./bloodtrees
`--repo` repeats (canonical duplicates rejected); no `--repo` uses the
current repo, even from a linked checkout. `--under DIR` repeats as a
filter on the locations of the worktrees. Results must match `compact --pool`.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bench"))
from run import ENV, digest, exclusive, payload, require, run  # noqa: E402
from pool import unique  # noqa: E402

SIZE = 1 << 20
ORDER = ["tracked", "node_modules", "target", "build"]
FLAGS = {"tracked": [], "node_modules": ["--dependencies"], "target": ["--artifacts"], "build": ["--artifacts=build"]}
TRACKED = ["app/shared.bin", "app2/other.bin", "common.bin"]
IGNORED = ["node_modules/pkg/index.js", "node_modules/nested/deep.js",
           "target/debug/app.bin", "target/node_modules/sneaky.js", "build/generated/out.class"]
DECOYS = ["cache/junk.bin", "notes.txt", "app/local.txt"]
FILES = TRACKED + IGNORED + DECOYS
ZERO = (0, 0, 0)
FIRST = {"tracked": (3 * SIZE, 3, 0), "node_modules": ZERO, "target": ZERO, "build": ZERO}
SECOND = {"tracked": (3 * SIZE, 3, 0), "node_modules": (3 * SIZE, 3, 0), "target": (SIZE, 1, 0), "build": (SIZE, 1, 0)}


def put(tree, name, tag):
    path = tree / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload(f"{tag}:{name}", SIZE))


def build(primary, first, second, tag):
    primary.mkdir(parents=True)
    run(primary, "git", "init", "-q", "-b", "main")
    (primary / ".git/info/exclude").write_text("node_modules/\ntarget/\nbuild/\ncache/\n")
    for name in TRACKED:
        put(primary, name, tag)
    run(primary, "git", "add", "--", "app", "app2", "common.bin")
    run(primary, "git", "-c", "user.name=Space", "-c", "user.email=space@example.invalid", "commit", "-qm", tag)
    for wt in (second, first):  # created out of sorted order on purpose
        run(primary, "git", "worktree", "add", "-q", "--detach", str(wt))
    for tree in (primary, first, second):
        for name in IGNORED + DECOYS:
            put(tree, name, tag)
        (tree / "empty").mkdir(exist_ok=True)


def proc(binary, cwd, *args):
    return subprocess.run([str(binary), *args], cwd=str(cwd), env=ENV, capture_output=True, text=True, timeout=300)


def must(binary, cwd, *args):
    result = proc(binary, cwd, *args)
    require(result.returncode == 0, f"{args}: exit={result.returncode} {result.stdout!r} {result.stderr!r}")
    return result


def space_json(binary, cwd, *args):
    doc = json.loads(must(binary, cwd, "space", *args, "--json").stdout)
    require(isinstance(doc, dict), "space --json is not an object")
    return doc


def verify(doc, want, scopes):
    require(doc["version"] == 1 and doc["complete"] is True, f"bad header: {doc!r}")
    rows = {r["primary"]: r for r in doc["repositories"]}
    require(set(rows) == set(want), f"repo primaries: {sorted(rows)}")
    for primary, wts in want.items():
        row = rows[primary]
        require([w["path"] for w in row["worktrees"]] == sorted(wts), "worktrees sorted, primary excluded")
        require(row["matched_bytes"] == sum(v[s][0] for v in wts.values() for s in scopes), "repo total")
        for w in row["worktrees"]:
            expect = wts[w["path"]]
            require([s["name"] for s in w["scopes"]] == scopes, "scope order")
            require(w["matched_bytes"] == sum(expect[s][0] for s in scopes), "worktree total")
            for s in w["scopes"]:
                got = (s["matched_bytes"], s["candidates"], s["unavailable"])
                require(got == expect[s["name"]], f"{w['path']} {s['name']}: {got} != {expect[s['name']]}")
    total = sum(v[s][0] for wts in want.values() for v in wts.values() for s in scopes)
    require(doc["matched_bytes"] == total, "top total")
    require(doc["worktrees"] == sum(map(len, want.values())), "tree count")
    require([s["name"] for s in doc["scopes"]] == scopes, "summary scope order")
    for s in doc["scopes"]:
        for i, key in enumerate(("matched_bytes", "candidates", "unavailable")):
            want_count = sum(v[s["name"]][i] for wts in want.values() for v in wts.values())
            require(s[key] == want_count, f"{s['name']} total {key}")


def pool_previews(binary, primary, wts):
    previews = {}
    for scope in ORDER:
        out = must(binary, primary, "compact", "--pool", *[str(w) for w in wts], *FLAGS[scope]).stdout
        rows = {p: (int(m), int(c), int(u)) for m, c, u, p in
                re.findall(r"^(\d+) private bytes; (\d+) candidates; (\d+) unavailable: (.+)$", out, re.M)}
        require(list(rows) == [str(w) for w in wts], f"{scope} pool rows: {rows}")
        total = re.search(r"^Preview only: (\d+) matching private bytes across \d+ worktrees$", out, re.M)
        require(total and int(total.group(1)) == sum(v[0] for v in rows.values()), f"{scope} pool total")
        previews[scope] = rows
    return previews


def snap(tree):
    admin = Path(run(tree, "git", "rev-parse", "--absolute-git-dir"))
    status = run(tree, "git", "--no-optional-locks", "status", "--porcelain", "--ignored=matching")
    records = tuple((p.stat().st_ino, p.stat().st_size, p.stat().st_mtime_ns, digest(p.read_bytes()))
                    for p in (tree / n for n in FILES))
    return (status, digest((admin / "index").read_bytes()), records)


def checks(binary, scratch):
    p1, p2 = scratch / "repo-one", scratch / "repo-two"
    a1, b1 = scratch / "app/r1-a", scratch / "app2/r1-b"
    a2, b2 = scratch / "r2-a", scratch / 'r2-\u2603 "quoted" \u00e9\tend'
    build(p1, a1, b1, "one")
    build(p2, a2, b2, "two")
    (scratch / "link").symlink_to(a1.parent, target_is_directory=True)
    trees = [p1, a1, b1, p2, a2, b2]
    for tree in trees:  # exclusive() also fsyncs, materialising delayed extents
        require(exclusive([tree / n for n in FILES]) == len(FILES) * SIZE, f"{tree} baseline extents")
    before = {str(t): snap(t) for t in trees}
    repos = [(p1, (a1, b1)), (p2, (a2, b2))]
    for primary, wts in repos:  # pin the table space must reproduce to explicit pool previews
        previews, want = pool_previews(binary, primary, wts), {str(wts[0]): FIRST, str(wts[1]): SECOND}
        for scope in ORDER:
            require(previews[scope] == {str(w): want[str(w)][scope] for w in wts}, f"pool {scope} {primary}")
    tracked_only = {str(p1): {str(a1): {"tracked": FIRST["tracked"]}, str(b1): {"tracked": SECOND["tracked"]}}}
    verify(space_json(binary, b1), tracked_only, ["tracked"])  # no --repo, from a linked checkout
    human = must(binary, p1, "space")  # no --repo, from the primary; breakdown lists worktrees
    require(str(a1) in human.stdout and str(b1) in human.stdout, "human breakdown paths")
    quoted = must(binary, p2, "space").stdout
    require("\t" not in quoted and "\\tend" in quoted, "unescaped control character in a worktree name")
    both = {str(p): {str(a): FIRST, str(b): SECOND} for p, (a, b) in repos}
    verify(space_json(binary, scratch, "--repo", str(p2), "--repo", str(p1), "--include-ignored"), both, ORDER)
    verify(space_json(binary, p1, "--include-ignored", "--under", "../link"), {str(p1): {str(a1): FIRST}}, ORDER)
    verify(space_json(binary, p1, "--under", "../app", "--under", str(a1), "--under", str(b1)), tracked_only, ["tracked"])
    verify(space_json(binary, p1, "--include-ignored", "--under", "empty"), {str(p1): {}}, ORDER)
    rejected = [(p1, ("--apply",)), (p1, (str(a1), "--json")), (p1, ("--under", "missing")),
                (p1, ("--under", "--json")), (p1, ("--repo", str(a1), "--repo", str(p1) + "/", "--json"))]
    for cwd, args in rejected:
        require(proc(binary, cwd, "space", *args).returncode != 0, f"space {args} accepted")
    for tree in trees:
        require(snap(tree) == before[str(tree)], f"{tree} written by previews")
        require(exclusive([tree / n for n in FILES]) == len(FILES) * SIZE, f"{tree} extents changed")
    files = [t / name for t in (p2, a2, b2) for name in FILES]
    initial = unique(files)
    prediction = space_json(binary, p2, "--include-ignored")["matched_bytes"]
    for flags in FLAGS.values():
        must(binary, p2, "compact", "--pool", str(a2), str(b2), *flags, "--apply")
    require(initial - unique(files) == prediction == 11 * SIZE, "physical union vs preview")
    require(space_json(binary, a2, "--include-ignored")["matched_bytes"] == 0, "repeat survey counted shared data")
    require(all(snap(t) == before[str(t)] for t in (p2, a2, b2)), "sharing changed bytes or Git state")
    gone = scratch / "r1-b-gone"
    b1.rename(gone)  # registration is stale now; the tree is moved, not deleted
    stale = proc(binary, p1, "space", "--repo", str(p1), "--json")
    require(stale.returncode != 0, "stale registration accepted as complete")
    doc = json.loads(stale.stdout)
    require(doc["version"] == 1 and doc["complete"] is False, "stale header")
    rows = {r["primary"]: r for r in doc["repositories"]}
    wrows = {w["path"]: w for w in rows[str(p1)]["worktrees"]} if str(p1) in rows else {}
    s0 = wrows.get(str(a1), {}).get("scopes", [{}])[0]
    got = (s0.get("matched_bytes"), s0.get("candidates"), s0.get("unavailable"))
    require(s0.get("name") == "tracked" and got == FIRST["tracked"], f"stale valid row: {s0}")
    require("directory is missing" in wrows[str(b1)]["error"], "missing directory reported as unsupported filesystem")
    require(doc["matched_bytes"] == rows[str(p1)]["matched_bytes"] ==
            sum(w["matched_bytes"] for w in rows[str(p1)]["worktrees"]), "stale totals")
    require(str(b1) in run(p1, "git", "worktree", "list", "--porcelain"), "stale registration pruned")
    require(snap(gone) == before[str(b1)] and snap(a1) == before[str(a1)] and snap(p1) == before[str(p1)], "stale wrote files")
    b1.mkdir()
    (b1 / ".git").write_bytes((a2 / ".git").read_bytes())
    fake = proc(binary, p1, "space", "--json")
    require(fake.returncode != 0 and json.loads(fake.stdout)["complete"] is False, "foreign gitdir trusted")
    bare = scratch / "bare"
    run(scratch, "git", "init", "-q", "--bare", str(bare))
    bare_doc = proc(binary, scratch, "space", "--repo", str(bare), "--repo", str(p1), "--under", str(a1), "--json")
    require(bare_doc.returncode != 0, "bare primary accepted")
    partial = json.loads(bare_doc.stdout)
    require(not partial["complete"] and partial["matched_bytes"] == 3 * SIZE and partial["repositories"][0]["error"],
            "bare repository suppressed a valid result or was silently skipped")
    invalid = proc(binary, scratch, "space", "--repo", str(p1), "--repo", str(scratch), "--under", str(a1), "--json")
    partial = json.loads(invalid.stdout)
    require(invalid.returncode != 0 and not partial["complete"] and partial["matched_bytes"] == 3 * SIZE
            and partial["repositories"][1]["error"], "non-repository suppressed other results")


def main(argv):
    if len(argv) != 2 or not Path(argv[1]).is_file() or not os.access(argv[1], os.X_OK):
        print("usage: python3 tests/space.py ./bloodtrees", file=sys.stderr)
        return 2
    if not sys.platform.startswith("linux"):
        print("tests/space.py requires Linux Btrfs", file=sys.stderr)
        return 2
    binary = Path(argv[1]).resolve()
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-space-")).resolve()
    print("Retained fixture:", scratch)
    ENV["XDG_CONFIG_HOME"] = str(scratch / "isolated")
    ENV["GIT_CEILING_DIRECTORIES"] = str(scratch.parent)
    require(run(scratch, "stat", "-f", "-c", "%T", ".") == "btrfs", "scratch is not Btrfs")
    checks(binary, scratch)
    print("ok: space matched pool previews and Btrfs extents without writing")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
