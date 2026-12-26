# Reproduce the measurements

Run from the project root with Python 3.11+, Git 2.37+ and a built `./bloodtrees`. Pick a writable directory with room for the sources, Git history and temporary full copies. The scripts make new fixture directories, print their locations and leave the sources for inspection. They never use the caller’s working tree for edits.

```sh
# Exclusive extents: requires Linux Btrfs and btrfs-progs
python3 bench/run.py ./bloodtrees --parent /path/on/btrfs > storage.json

# Optional: add a paired comparison against a previously built executable
python3 bench/run.py ./bloodtrees --parent /path/on/btrfs --baseline /path/to/old/bloodtrees > paired.json

# Full lifecycle: also requires git-twig 0.4.0
python3 bench/race.py ./bloodtrees --parent /path/on/btrfs > race.json
for profile in small medium mixed; do
  python3 bench/race.py ./bloodtrees --parent /path/on/btrfs --profile "$profile" > "$profile.json"
done

# Tune Git, force copies, or exercise a real non-cloning volume
python3 bench/race.py ./bloodtrees --parent /path/on/btrfs --parallel-git > parallel.json
python3 bench/race.py ./bloodtrees --parent /path/on/btrfs --profile medium --copy > medium-copy.json
python3 bench/race.py ./bloodtrees --parent /dev/shm --profile medium > tmpfs.json

# Two-tool option, no git twig dependency. Use .\btree.exe on Windows.
python3 bench/race.py ./bloodtrees --parent /path/to/fixtures --profile mixed --git-only > native.json
```

The default race and storage test use the same deterministic commit. Each profile includes the listed payload, 33 tiny tracked files and a separate ignored build output. The scripts disable system and global Git configuration and isolate the XDG ignore file. Timings are wall-clock measurements on a shared host, not cold-cache guarantees. No server, prepared checkout pool, sparse tree or precomputed content cache is used.

| Profile | Payload | Edited and restored per checkout |
| --- | --- | ---: |
| [Large](race.json) | 64 × 1 MiB | 16 × 4 KiB |
| [Small](small.json) | 1,024 × 500 B across 16 directories | 16 × 500 B |
| [Medium](medium.json) | 128 × 32 KiB | 16 × 4 KiB |
| [Mixed](mixed.json) | Small plus 8 × 1 MiB | 8 × 500 B + 8 × 4 KiB |

[Tuned Git](parallel.json) replaces git twig with `git -c checkout.workers=4 -c checkout.thresholdForParallelism=16 worktree add --detach`. The default parallelism threshold of 100 would exclude the 97-path fixture. [Forced copies](medium-copy.json) add `--copy` only to btree. [tmpfs](tmpfs.json) runs the medium workload without forcing copies. These are separate races, not extra rounds pooled into the main results. The native workflow uses `--git-only` to alternate the two commands three times in each order, saving the OS, filesystem, executable hash and all samples.

## Disk and creation time

[Raw data](linux-btrfs.json) · [Harness](run.py)

Each of four rounds rotates the order of Git, native-compatible `worktree add`, clone-first `add --linked` and independent `add`. The paired run alternates which binary goes first for the two clone-first modes. The baseline is the Linux build of [`94a0ba1`](https://github.com/hffmnnj/bloodtrees/commit/94a0ba1f66d0a2e9967dbe6c399a91ce35310e9d). The report includes both executable hashes. [Earlier storage results](https://github.com/hffmnnj/bloodtrees/blob/94a0ba1f66d0a2e9967dbe6c399a91ce35310e9d/bench/linux-btrfs.json) used `1eaa4df` as the baseline.

Creation time ends at command exit. This is distinct from the usable-checkout measurement below. Each checkout must have the requested commit, correct file set and hashes, no writable hard links, no ignored build output and clean Git status.

After flushing the files, the harness totals the **exclusive** column of `btrfs filesystem du --raw -s` per path. It counts checkout-specific Git files separately and excludes immutable Git objects hardlinked to the source. File extents do not include directory metadata, inline data or peak allocation. In particular the compatible command may temporarily allocate a complete working copy. It first runs native Git, then tries in-place deduplication.

The edit pass changes one aligned 4 KiB block in each of 16 files. It checks the edited, sibling and source contents. A separate pass compacts the dirty Git checkout and checks hashes, inode identity and Git status. Finally the harness changes the first 256 KiB of one file, a single 4 KiB block of another, and moves 16 more files unchanged. It checks out the old revision and measures the two groups separately.

## Create → inspect → edit → restore → remove

[Raw data](race.json) · [Harness](race.py) · [Animation source](../art/race.d)

The README shows the packaged Linux binary. [Earlier measurements](https://github.com/hffmnnj/bloodtrees/tree/94a0ba1f66d0a2e9967dbe6c399a91ce35310e9d/bench) and a [pre-lock-fix run](race-before-lock-fix.json) are available for comparison. Timing varies with host and filesystem load.

All three tools create a full, detached, registered worktree at the same HEAD. The six rounds use every permutation of execution order. Git, git twig and btree each run six cycles. The commands are:

| Tool | Create | Retire clean checkout |
| --- | --- | --- |
| Git | `git worktree add --detach PATH HEAD` | `git worktree remove PATH` |
| git twig | `git twig new --detach PATH HEAD` | `git twig remove PATH` |
| btree | `btree add PATH HEAD --linked` | `btree wt remove PATH` |

A diagnostic with `TWIG_TRACE=1` in the isolated fixture confirmed native Linux reflink mode, 97 verified clones and zero Git-written paths. Avoid `-q` on `git twig new`: that option selects its stock Git fallback.

The reported total sums creation, first `git status --porcelain`, the same 16 in-place edits, restoring those bytes and removing the clean checkout. The first status includes filling Git's stat cache when needed. Edit and restore are buffered writes, not durability measurements. Validation is outside the timers: it checks hashes, source isolation, registry ownership and cleanliness before removal and verifies the directory and registration are gone. Git always performs removal; no force flags. Times in the replay concatenate the measured phases in order, omitting the validation gaps. Compare the totals, not sums of column medians.

## Finding the bottleneck

Use a separate diagnostic run for Git tracing. The harness strips inherited `GIT_*` variables, so run the individual commands in a disposable source checkout. Use fresh paths and put the trace file outside the checkout.

```sh
export GIT_TRACE2_EVENT=/absolute/path/to/trace.jsonl
btree add ../trace-linked HEAD --linked
git -C ../trace-linked status --porcelain
git -c checkout.workers=4 -c checkout.thresholdForParallelism=16 worktree add --detach ../trace-parallel HEAD
git -C ../trace-parallel status --porcelain
unset GIT_TRACE2_EVENT
```

Look at `start` and `exit` events for `read-tree`, `ls-tree`, `check-attr`, `hash-object` and `diff`. The gap between hashing and the final comparison includes publication. On Linux, verified files with a common parent can move into place as one directory. `checkout--worker` events confirm that tuned Git actually went parallel.

For removal, trace `btree wt remove PATH` only after verifying the identity and cleanliness of the disposable checkout. Look inside `worktree remove` for the `status` child and its `index` refresh. Git may reread recently modified files to detect edits that landed within the filesystem timestamp window. These checks stay enabled, and the benchmark does not delay retirement to wait out that window.

## Dogfooding and artwork

Run the CLI against a fresh clone of the current commit with `python3 tests/dogfood.py ./bloodtrees /path/to/blood`. The test creates eight checkouts concurrently from a dirty source, checks independent edits to the same file, builds a new CLI inside a worktree, executes it, and checks cleanup against its preview. It retains the test clone and edits for inspection.

`ldc2 -run art/draw.d` rebuilds the static illustrations. `ldc2 -run art/field.d` draws the [field test](../art/field.svg) from the four Btrfs races. `bash art/replay.sh` renders the recorded race with LDC, librsvg and FFmpeg. It reads `bench/race.json`, writes `art/race.gif` and prints the location of the individual frames.
