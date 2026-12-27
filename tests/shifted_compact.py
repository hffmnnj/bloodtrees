#!/usr/bin/env python3
"""Plain Git and in-place compaction: changed paths, aligned shifts and dirty files."""
from pathlib import Path
import os
import sys
import tempfile

sys.dont_write_bytecode = True
from rotated import BLOCK, ENV, commit, exclusive, payload, require, run, snapshot
from pool import unique


def exercise(binary, root, algorithm):
    src = root / algorithm
    run(root, "git", "init", "-q", "-b", "main", "--object-format=" + algorithm, src)
    before, after, private = {}, {}, {}
    # A suffix can cross a 16 MiB comparison window. The last sector
    # of unequal files stays private when it isn't complete.
    for i, (pages, offset, tail) in enumerate(((1, 0, 0), (7, 3, 0), (9, 1, 17),
                                               (17, 5, 0), (4099, 4095, 41))):
        # Distinct payloads in opposite directions prevent an exact
        # object-ID donor from bypassing the aligned-range comparison.
        for extra, tag in enumerate(("longer", "shorter")):
            a = payload((algorithm, tag, i), pages * BLOCK + tail)
            n = offset * BLOCK
            b = a[:n] + payload(("add", tag, i), BLOCK) + a[n:]
            name = f"same/{tag}-{i}"
            before[name], after[name] = (b, a) if extra else (a, b)
            private[name] = (extra + int(bool(tail))) * BLOCK
    same = payload("twice", 9 * BLOCK)
    # Two target regions may legitimately share the same source.
    before["same/twice"], after["same/twice"] = same + same, same
    private["same/twice"] = 0
    # One unaligned insertion, and an insertion beyond the search budget.
    for name, k in (("same/unaligned", 1), ("same/large", len(same) + BLOCK)):
        data = payload(name, 9 * BLOCK)
        before[name], after[name] = data, payload("skip", k) + data
        private[name] = len(data)
    repeat = payload("repeat", 16 * BLOCK)
    before["a/fanout"] = before["moved/pkg/repeat"] = repeat
    before["another/pkg/repeat"] = before["z/pkg/repeat"] = repeat
    after["new/pkg/repeat"] = payload("first", BLOCK) + repeat[BLOCK:]
    for i in range(3):
        moved = payload(("component", i), 32 * BLOCK)
        before[f"moved/pkg-{i}/js/index.bin"] = moved
        after[f"new/pkg-{i}/js/index.bin"] = payload(("insert", i), BLOCK) + moved
    ambiguous = payload("tied", len(same))
    before["moved/tie"] = ambiguous
    for name in ("new/tie", "other/tie"):
        after[name] = payload(name, BLOCK) + ambiguous[BLOCK:]
    rev = commit(src, before, "wanted", {"moved/pkg/repeat"})
    require(set(before.values()).isdisjoint(after.values()), "unexpected exact donor")
    for folder in ("moved", "a", "another", "z"):
        (src / folder).rename(root / f"{algorithm}-saved-{folder}")
    run(src, "git", "add", "-u")
    commit(src, after, "edited", set())
    # Two independent edits inside a shifted tail: one staged in the
    # destination, one dirty in the donor.
    name = "same/longer-3"
    with (src / name).open("r+b") as stream:
        stream.seek(8 * BLOCK)
        stream.write(payload("local donor edit", BLOCK))
    private[name] += BLOCK
    source_files = [src / key for key in after]
    start = snapshot(src, source_files)
    for method in ("literal", "default", "wt"):
        target = root / (algorithm + "-" + method)
        args = [binary, "wt"] if method == "wt" else ["git", "worktree"]
        run(src, *args, "add", "-q", "--detach", target, rev)
        paths = [target / key for key in before]
        expected = dict(before)
        cost = dict(private)
        if method != "wt":
            name = "same/shorter-1"
            with (target / name).open("r+b") as stream:
                stream.seek(5 * BLOCK)
                stream.write(payload("staged", BLOCK))
            run(target, "git", "add", "--", name)
            expected[name] = (target / name).read_bytes()
            cost[name] += BLOCK
            options = ["--against", src] if method == "literal" else []
            prior = snapshot(target, paths)
            allocated = unique(paths)
            preview = run(target, binary, "compact", *options)
            require("Preview only" in preview and unique(paths) == allocated and
                    snapshot(target, paths) == prior, "preview changed checkout")
            report = run(target, binary, "compact", *options, "--apply")
            require("0 files unavailable" in report and snapshot(target, paths) == prior, report)
            if method == "literal":
                matched = sum(((len(expected[key]) + BLOCK - 1) // BLOCK * BLOCK) - value
                              for key, value in cost.items())
                require(f"{matched} matching bytes" in report, report)
        else:
            require(not run(target, "git", "status", "--porcelain"), "wt is dirty")
        require(all((target / key).read_bytes() == data for key, data in expected.items()), "wrong bytes")
        require(snapshot(src, source_files) == start, "changed source")
        for key, wanted in cost.items():
            charged = exclusive([target / key])
            require(charged == wanted, f"{method} {key}: expected {wanted}, measured {charged}")
        for i in range(3):
            p = target / f"moved/pkg-{i}/js/index.bin"
            require(exclusive([p]) == (32 * BLOCK if method == "literal" else 0), p)
        require(exclusive([target / "moved/tie"]) == len(ambiguous), "accepted ambiguous suffix")
        donor = src / "new/pkg/repeat"
        copies = [target / path for path in ("a/fanout", "moved/pkg/repeat", "another/pkg/repeat", "z/pkg/repeat")]
        added = unique([donor, *copies]) - unique([donor])
        require(added == (len(copies) * len(repeat) if method == "literal" else BLOCK), f"added {added} bytes")
        require(all(p.stat().st_nlink == 1 for p in paths), "unexpected hard link")
        require(not os.access(copies[0], os.X_OK) and os.access(copies[1], os.X_OK), "mode changed")
        copies[0].write_bytes(b"isolated")
        require(copies[1].read_bytes() == repeat and snapshot(src, source_files) == start, "edit leaked")


if __name__ == "__main__":
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-shifted-compact-")).resolve()
    print("Retained fixture:", root, flush=True)
    require(run(root, "stat", "-f", "-c", "%T", ".") == "btrfs", "use Btrfs")
    ENV.update(GIT_OPTIONAL_LOCKS="0", XDG_CONFIG_HOME=str(root / "isolated"))
    for algo in ("sha1", "sha256"):
        exercise(Path(sys.argv[1]).resolve(strict=True), root, algo)
    print("ok: aligned shifts, repeated names, batch edges, staged edits, dirty sources and native Git")
