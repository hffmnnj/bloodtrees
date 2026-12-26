# Reproduce the measurements

Run from the project root on Linux with Python 3.11+, Git 2.37+ and a built `./bloodtrees`. Pick a writable Btrfs directory with room for the sources, Git history and temporary full copies. The scripts make new fixture directories, print their locations and leave the sources for inspection. They never use the caller’s working tree for edits.

```sh
# Exclusive extents: requires btrfs-progs
python3 bench/run.py ./bloodtrees --parent /path/on/btrfs > storage.json

# Optional: add a paired comparison against a previously built executable
python3 bench/run.py ./bloodtrees --parent /path/on/btrfs --baseline /path/to/old/bloodtrees > paired.json

# Full lifecycle: also requires git-twig 0.4.0
python3 bench/race.py ./bloodtrees --parent /path/on/btrfs > race.json
```

Both fixtures use the same deterministic commit: 64 seeded, incompressible 1 MiB files, 33 small files, and a separate ignored build output. They disable system and global Git configuration and isolate the XDG ignore file. All timings are wall-clock measurements on a shared host, not cold-cache guarantees. No server, prepared checkout pool, sparse tree or precomputed content cache is used.

## Disk and creation time

[Raw data](linux-btrfs.json) · [Harness](run.py)

Each of four rounds rotates the order of Git, native-compatible `worktree add`, clone-first `add --linked` and independent `add`. The paired run also alternates which binary goes first for the two clone-first modes. The baseline is the Linux build of [`12b57a9`](https://github.com/hffmnnj/bloodtrees/commit/12b57a934be7da490ed62e5c2215e336c410c4a3). Its SHA-256 is in the report.

Creation time ends at command exit. This is distinct from the usable-checkout measurement below. Each checkout must have the requested commit, correct file set and hashes, no writable hard links, no ignored build output and clean Git status.

After flushing the files, the harness totals the **exclusive** column of `btrfs filesystem du --raw -s` per path. It counts checkout-specific Git files separately and excludes immutable Git objects hardlinked to the source. File extents do not include directory metadata, inline data or peak allocation. In particular the compatible command may temporarily allocate a complete working copy. It first runs native Git, then tries in-place deduplication.

The edit pass changes one aligned 4 KiB block in each of 16 files. It checks the edited, sibling and source contents. A separate pass compacts the dirty Git checkout and checks hashes, inode identity and Git status. Finally the harness changes the first 256 KiB of one file, a single 4 KiB block of another, and moves 16 more files unchanged. It checks out the old revision and measures the two groups separately.

## Create → inspect → edit → restore → remove

[Raw data](race.json) · [Harness](race.py) · [Animation source](../art/race.d)

The README shows the packaged Linux binary. A [prior run](race-before-lock-fix.json) before the Cargo lock-file fix also put btree first in all six rounds (2.77 s, Git 3.60 s, git twig 4.83 s). Both reports include the binary's SHA-256. Timing varies with host and filesystem load.

All three tools create a full, detached, registered worktree at the same HEAD. The six rounds use every permutation of execution order. Git, git twig and btree each run six cycles. The commands are:

| Tool | Create | Retire clean checkout |
| --- | --- | --- |
| Git | `git worktree add --detach PATH HEAD` | `git worktree remove PATH` |
| git twig | `git twig new --detach PATH HEAD` | `git twig remove PATH` |
| btree | `btree add PATH HEAD --linked` | `btree wt remove PATH` |

A diagnostic with `TWIG_TRACE=1` in the isolated fixture confirmed native Linux reflink mode, 97 verified clones and zero Git-written paths. Avoid `-q` on `git twig new`: that option selects its stock Git fallback.

The reported total sums creation, first `git status --porcelain`, the same 16 in-place edits, restoring those bytes and removing the clean checkout. The first status includes filling Git's stat cache when needed. Edit and restore are buffered writes, not durability measurements. Validation is outside the timers: it checks hashes, source isolation, registry ownership and cleanliness before removal and verifies the directory and registration are gone. Git always performs removal; no force flags. Times in the replay concatenate the measured phases in order, omitting the validation gaps. Compare the totals, not sums of column medians.

## Dogfooding and artwork

Run the CLI against a fresh clone of the current commit with `python3 tests/dogfood.py ./bloodtrees /path/to/blood`. The test creates eight checkouts concurrently from a dirty source, checks independent edits to the same file, builds a new CLI inside a worktree, executes it, and checks cleanup against its preview. It retains the test clone and edits for inspection.

`ldc2 -run art/draw.d` rebuilds the static illustrations. `bash art/replay.sh` renders the recorded race with LDC, librsvg and FFmpeg. It reads `bench/race.json`, writes `art/race.gif` and prints the location of the individual frames.
