# Reproduce the measurements

[58 real worktrees and a self-build](field.md) · [Ten lifecycle comparisons](#ten-lifecycle-comparisons) · [Four Cargo builds](#smaller-build-outputs) · [Dependency storage](#compress-installed-dependencies)

Run from the project root with Python 3.11+, Git 2.37+ and a built `./bloodtrees`. Pick a writable directory with room for the sources, Git history and temporary full copies. The scripts make new fixture directories, print their locations and leave the sources for inspection. They never use the caller’s working tree for edits.

```sh
# Exclusive extents: requires Linux Btrfs and btrfs-progs
python3 bench/run.py ./bloodtrees --parent /path/on/btrfs > storage.json

# Verify incremental savings on top of primary-only compaction
python3 bench/pool.py ./bloodtrees --parent /path/on/btrfs > pool.json

# Compare first and repeated surveys with a previous btree binary
python3 bench/rescan.py ./bloodtrees --baseline /path/to/previous --parent /path/on/btrfs > rescan.json

# Compile a local Rust library and executable with Cargo, without downloading crates
python3 bench/cargo.py ./bloodtrees --parent /path/on/btrfs > cargo.json

# Compare managed no-op commands and explicit cleanup in new disposable fixtures
python3 bench/manifest.py ./bloodtrees --baseline /path/to/previous --parent /path/on/btrfs > manifest.json

# Space instead of time: include stock Git, tuned Git, git twig and btree
for profile in large small medium mixed; do
  python3 bench/race.py ./bloodtrees --profile "$profile" --all-tools --space-only --parent /path/on/btrfs > "$profile-space.json"
done

# Optional: add a paired comparison against a previously built executable
python3 bench/run.py ./bloodtrees --parent /path/on/btrfs --baseline /path/to/old/bloodtrees > paired.json

# Older revision, 64 scattered 4 KiB changes in a 16 MiB file
python3 bench/pages.py ./bloodtrees --parent /path/on/btrfs --baseline /path/to/old/bloodtrees > pages.json

# Changing lengths, output blocks and peak RSS. Requires a C compiler.
python3 bench/stream.py ./bloodtrees --parent /path/on/btrfs --baseline /path/to/old/bloodtrees > stream.json
python3 bench/stream.py ./bloodtrees --layout --retire --parent /path/on/btrfs --baseline /path/to/old/bloodtrees > layout.json
python3 bench/stream.py ./bloodtrees --readers --retire --parent /path/on/btrfs --baseline /path/to/old/bloodtrees > readers.json

# Full lifecycle: also requires git-twig 0.4.0
python3 bench/race.py ./bloodtrees --parent /path/on/btrfs > race.json
for profile in small medium mixed; do
  python3 bench/race.py ./bloodtrees --parent /path/on/btrfs --profile "$profile" > "$profile.json"
done

# Tune Git on each profile, force copies, or use a non-cloning volume
for profile in large small medium mixed; do
  python3 bench/race.py ./bloodtrees --parent /path/on/btrfs --parallel-git --profile "$profile" > "parallel-$profile.json"
done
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

The tuned races replace git twig with `git -c checkout.workers=4 -c checkout.thresholdForParallelism=16 worktree add --detach`. The default parallelism threshold of 100 would exclude the 97-path fixture. See [large](parallel.json), [small](parallel-small.json), [medium](parallel-medium.json) and [mixed](parallel-mixed.json). [Forced copies](medium-copy.json) add `--copy` only to btree. [tmpfs](tmpfs.json) runs the medium workload without forcing copies. These are separate races, not extra rounds pooled into the main results.

The [native workflow](../.github/workflows/native.yml) runs the four profiles with stock Git, four-worker Git and btree. Each report includes the OS, filesystem, executable hash and every timing. For a native test, put the fixture parent on the volume you want to measure. Check the reported filesystem and `clone_report` before attributing a result to APFS, ReFS or any other sharing mechanism. A Windows run on NTFS is not evidence for ReFS.

### Why test tuned Git on every profile?

![Earlier build against stock Git and git twig. Each row compares six full checkout cycles on Btrfs.](../art/field.svg)

![Earlier build against four checkout workers. Each row compares six full cycles of btree, stock Git and tuned Git.](../art/parallel.svg)

The [first matrix](https://github.com/hffmnnj/bloodtrees/tree/3f4c45a722f31f2fb0c22cbb5df21fd75f4254fd/bench) tested four-worker Git only on the large fixture. Its other comparisons used stock Git and git twig. Extending the test on that same executable exposed three losses. Below are all six-cycle totals in milliseconds from those additional runs, before further optimization.

| Previous build | Git | Git, four workers | btree |
| --- | ---: | ---: | ---: |
| [Small](tuned-3f4c45a/small.json) | 728 | **640** | 678 |
| [Medium](tuned-3f4c45a/medium.json) | 437 | **373** | 479 |
| [Mixed](tuned-3f4c45a/mixed.json) | 1,125 | **912** | 1,048 |

## Disk and creation time

[Raw data](linux-btrfs.json) · [Harness](run.py)

For any of the four race fixtures, add `--space-only` to measure exclusive working-file extents instead of timing the commands. This creates one separate checkout per tool and leaves the 16 edits in place for inspection. It flushes files before each measurement, checks content and verifies the source is unchanged. [Four-way results](space.json) are grouped by profile. [Earlier medium run](medium-space.json).

| After 16 edits | Git | Git, four workers | git twig | btree |
| --- | ---: | ---: | ---: | ---: |
| Large | 64 MiB | 64 MiB | 64 KiB | 64 KiB |
| Medium | 4 MiB | 4 MiB | 64 KiB | 64 KiB |
| Mixed | 8 MiB | 8 MiB | 32 KiB | 32 KiB |
| Small | Inline | Inline | Inline | Inline |

Before editing, both copy-on-write tools used zero exclusive non-inline bytes on all four fixtures. Git's measurements were unchanged by the edits. The small files fit in Btrfs metadata, so the counter reports zero for all four tools. It cannot tell us which used less metadata.

Each of four rounds rotates the order of Git, native-compatible `worktree add`, clone-first `add --linked` and independent `add`. The paired run alternates which binary goes first for the two clone-first modes. The baseline is the Linux build of [`bc3932a`](https://github.com/hffmnnj/bloodtrees/commit/bc3932a05382941d6ff50655cf5f3483e577b7d0). The report includes both executable hashes. The [previous run](https://github.com/hffmnnj/bloodtrees/blob/bc3932a05382941d6ff50655cf5f3483e577b7d0/bench/linux-btrfs.json) used `2c23ad9` as the baseline.

Creation time ends at command exit. This is distinct from the usable-checkout measurement below. Each checkout must have the requested commit, correct file set and hashes, no writable hard links, no ignored build output and clean Git status.

After flushing the files, the harness totals the **exclusive** column of `btrfs filesystem du --raw -s` per path. It counts checkout-specific Git files separately and excludes immutable Git objects hardlinked to the source. File extents do not include directory metadata, inline data or peak allocation. In particular the compatible command may temporarily allocate a complete working copy. It first runs native Git, then tries in-place deduplication.

The edit pass changes one aligned 4 KiB block in each of 16 files. It checks the edited, sibling and source contents. A separate pass compacts the dirty Git checkout and checks hashes, inode identity and Git status. Finally the harness changes the first 256 KiB of one file, a single 4 KiB block of another, and moves 16 more files unchanged. It checks out the old revision and measures the two groups separately.

## Compact indexes

[All 36 samples](indexes.json) · [Harness](indexes.py) · [Index, expansion and collision tests](../tests/compact_index.py)

```sh
python3 -B bench/indexes.py ./bloodtrees --parent /path/on/btrfs > indexes.json
```

On the cone fixture we kept **257 files out of 65,569**. Ordinary `btree add --linked --only data/product-000` left every path in the index. Adding `--compact-index` left just 513 entries: the same files plus 256 excluded directories. Private index data fell **99.5%**, median time through first status fell **887 → 77 ms**, and the median peak for a single process during creation fell **35,594 → 10,630 KiB**. Tuned Git was faster. It produced the same compact index size but wrote a private copy of the selected data.

| Selection | Tool | Index | Private work files | Ready | Remove | Cycle |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 257 files | Git compact | 44 KiB | 1 MiB | **33.70 ms** | 87.22 ms | **120.60 ms** |
| | btree | 8,752 KiB | 0 B | 887.24 ms | 104.50 ms | 973.14 ms |
| | btree compact | 44 KiB | 0 B | 76.92 ms | 81.29 ms | 159.42 ms |
| 2,081 files | Git compact | 148 KiB | 8 MiB | **101.31 ms** | 136.35 ms | **237.95 ms** |
| | btree | 264 KiB | 0 B | 160.90 ms | 116.50 ms | 284.47 ms |
| | btree compact | 148 KiB | 0 B | 153.29 ms | 134.93 ms | 286.82 ms |

The 2,081-file fixture is a **full** checkout with long common prefixes. Git index v4 compresses those prefixes without dropping any paths. The cone fixture also uses Git's sparse index. Bloodtrees sets the patterns before Git writes the first index and asks Git for the collapsed listing, so setup doesn't have to enumerate every omitted file. Use `git sparse-checkout add DIR` to expand the selection. `git sparse-checkout reapply --no-sparse-index` keeps the selection but expands the index for tools that need it.

Each fixture runs all six tool orders on Linux Btrfs with Git 2.55.0. Git compact uses `index.version=4`, four checkout workers and a threshold of 16. For cones its timed sequence is `worktree add --no-checkout --detach`, `sparse-checkout set --cone --sparse-index` and `read-tree -mu HEAD`. Both btree variants use `add --linked`. Every run checks HEAD, registration, names, hashes, link counts, staged and unstaged state, index format and entry counts before normal Git removal. The source index must stay byte-identical.

Times are medians. Ready includes creation and the first `git status`; cycle adds removal, excluding verification and storage measurements. Medians don't add. Each timed command includes its [meter](meter.c) launch, three for Git's cone sequence and one for the other cases. Git can enable `extensions.worktreeConfig` on the first sparse checkout and expand the sparse index during removal. Those costs stay in the results. Storage is exclusive non-inline extent data after status, not logical size, total filesystem metadata or peak allocation. The meter records maximum single-process RSS during creation, not the sum of workers. Output blocks measure write activity, not retained space.

## Converting a dirty checkout

[All 36 conversions and previews](transfer.json) · [Harness](transfer.py) · [Index tests](../tests/convert_index.py) · [Concurrent edits](../tests/convert_handoff.py) · [Publication test](../tests/convert_publish.py)

Take a checkout with **2,082 working paths**, including partly staged binary files, an unstaged deletion, an untracked file and a dangling symlink. Convert it in each direction, without committing or stashing anything. All three modes shared the full **8 MiB** of measured working data. Adding `--compact-index` cut the new Git index from **284 to 152 KiB** of private data, a **46.5%** saving. It uses Git's v4 prefix compression, not a sparse checkout.

| From → to | Converter | Preview | Apply | Peak RSS | Private index |
| --- | --- | ---: | ---: | ---: | ---: |
| Linked → standalone | [Previous](https://github.com/hffmnnj/bloodtrees/tree/c09e1d438ce6e406de57035dd5b451adf7ca04cf) | 126.21 ms | 645.24 ms | 6,812 KiB | 284 KiB |
| | btree | 37.72 ms | **228.44 ms** | 6,838 KiB | 284 KiB |
| | btree compact | **36.61 ms** | 230.53 ms | 6,950 KiB | **152 KiB** |
| Standalone → linked | Previous | 154.31 ms | 718.53 ms | 6,678 KiB | 284 KiB |
| | btree | 67.06 ms | 260.81 ms | 6,898 KiB | 284 KiB |
| | btree compact | **65.58 ms** | **256.23 ms** | 6,838 KiB | **152 KiB** |

The default converter was **2.82× and 2.75× faster** than the previous Bloodtrees build. It creates each parent once and transfers files in batches of up to 256, with at most eight workers. Each worker checks the destination directory's identity and compares the new file with the original in chunks of at most 64 KiB. Git still writes the staged tree and checks working status. The extra checks matter: editing a file that was already dirty can leave its status unchanged. Peak memory rose slightly on this fixture.

```sh
python3 -B bench/transfer.py ./bloodtrees --baseline /path/to/c09e1d4/bloodtrees \
  --parent /path/on/btrfs > transfer.json
```

Run as a regular user with a C compiler and `btrfs-progs`. Both inputs start with a populated Git cache tree. The test runs all six tool orders in each direction on Linux Btrfs with Git 2.55.0. Each apply includes the converter's own checks but excludes the separate preview and the harness's verification. Previews wrote zero output blocks and created no destinations. All numbers are medians of six runs. Peak RSS is the largest single process during apply, not a sum.

The harness checks the commit, staged entries, status, hashes, symlink target, registration and source index. It measures the union of physical extents for 2,048 files of 4 KiB each before and after conversion, and the private index separately. It excludes inline files, Git objects, filesystem metadata and temporary allocations. The ignored 256 KiB cache stays in the original. The command retains the fixtures for inspection.

## Switching sparse cones

[All 36 samples](cones.json) · [Harness](cones.py) · [Donor and race tests](../tests/sparse_donor.py)

Start with a full primary checkout and an edited, UI-only linked worktree. From the UI worktree, create an API-only one at the same commit. The caller has none of the API files. The [previous build](https://github.com/hffmnnj/bloodtrees/tree/3598032fe5adc60d460abc61235c9ca6fb7549f5) asked Git to write them all. Now `btree add --linked --only data/api` can borrow them from the primary without checking them out in the UI tree.

| API files | Tool | Private data | Peak RSS | Create | Ready | Cycle |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 24 × 2 MiB | Git compact | 48 MiB | 6,866 KiB | 63.59 ms | **221.78 ms** | **382.10 ms** |
| | btree before | 48 MiB | 9,610 KiB | 409.69 ms | 566.25 ms | 577.23 ms |
| | btree now | **0 B** | 7,228 KiB | 150.17 ms | 309.68 ms | 426.85 ms |
| 512 × 16 KiB, one dirty | Git compact | 8 MiB | 7,184 KiB | 27.51 ms | **62.37 ms** | **117.88 ms** |
| | btree before | 8 MiB | 14,148 KiB | 98.99 ms | 132.47 ms | 193.21 ms |
| | btree now | **4 KiB** | 6,262 KiB | 95.42 ms | 132.11 ms | 189.07 ms |

The first run kept all 48 MiB shared. In the second, the primary had an uncommitted change at the start of one 16 KiB file. Git rejected the clone's hash and wrote the committed file. The kernel then matched the remaining 12 KiB. The original edit stayed in the primary. The harness checks hashes, Git state and the caller's sparse selection. It measures the extra physical ranges across both copies and checks them against exclusive file data. The index cost another **4 KiB** and **36 KiB** respectively for all three tools. Inline data and filesystem metadata are excluded.

Only an explicit `--linked --only` selection enables this lookup. Bloodtrees checks the caller's registration against the new checkout, asks Git about just the requested cones in a normal primary checkout, and matches paths and object IDs in index order. It skips untracked, conflicted, assume-unchanged and skip-worktree entries there. Git verifies the private clones, not the primary's index or timestamps. If the primary lookup fails, normal checkout continues. `--copy` bypasses the lookup.

For a complete batch of untransformed candidates, Git checks the index against HEAD and rechecks attributes before publication. **Every selected path gets a working-file check after publication**, including clean clones. On Linux, up to eight Git readers can split one complete batch. Bloodtrees checks attributes and the index again before accepting it. An editor can change a file while other directories are still being published. The [handoff tests](../tests/sparse_donor.py) require that the edit survive and that the command refuse to mark the checkout complete.

All three tools use compact indexes and all six orders, with [the same timing rules](#compact-indexes). Ready includes creation and first status. Cycle also counts normal Git removal. Peak RSS is the median maximum for a single process during creation. Git won both timing comparisons. The new build cut the large-file ready time by 45%; the smaller-file median barely moved. The samples retain a 2.02 s outlier for the previous build.

```sh
# Build the previous revision in a fresh directory, then compare on Btrfs.
prior=$(mktemp -d)
git archive 3598032fe5adc60d460abc61235c9ca6fb7549f5 | tar -x -C "$prior"
(cd "$prior" && blood build -o ./bloodtrees)
python3 -B bench/cones.py ./bloodtrees --baseline "$prior/bloodtrees" \
  --parent /path/on/btrfs > cones.json
```

### When a sparse donor has local edits

[36 checkouts](cones-shift.json) · [Harness](cones.py) · [Scope and failure tests](../tests/sparse_pages.py)

From a UI-only worktree, request 128 API files. In the primary checkout, a local edit has inserted or removed 4 KiB at the start of **every** API file. The UI worktree has no copies. All three commands must recover the committed contents and leave both existing checkouts alone.

| Primary edit | Git ready | Previous ready | btree ready | Private data, Git / previous / btree |
| --- | ---: | ---: | ---: | ---: |
| Added a header to each 32 KiB file | 40.88 ms | 121.06 ms | 95.66 ms | 4 MiB / 4 MiB / **0 B** |
| Removed a header from each 16 KiB file | 29.54 ms | 95.64 ms | 85.64 ms | 2 MiB / 2 MiB / **512 KiB** |

These are medians across all six orders, including the first status. Four-worker Git was faster. Every command produced a 9,267-byte v4 index with 131 entries, including two collapsed directories. For every checkout we checked the working files' exclusive data against the increase in physical extent union across the primary and the new checkout. Neither number includes the index or metadata.

The sparse index gives us object IDs but no blob sizes. Only after a private clone fails verification does btree ask the pinned tree for sizes, with literal path arguments for those misses. It rechecks attributes before publishing. Tests cover tabs, newlines, bracket patterns, full and sparse indexes, malformed and truncated responses, a late attribute change and a failing Git process.

```sh
# Build ab0e091 separately as above.
python3 -B bench/cones.py ./bloodtrees --shifted --parent /path/on/btrfs \
  --baseline "$prior/bloodtrees" > local-cones-shift.json
```

## Scattered edits

![Exclusive data in the older version: 16 MiB for Git and git twig, 256 KiB for btree.](../art/pages.svg)

[All samples](pages.json) · [Harness](pages.py) · [Dirty checkout and failure tests](../tests/scattered.py)

We changed one 4 KiB block in every 256 KiB of a 16 MiB binary, committed the edits and checked out the **older** commit. All five tools ran once in each position. The harness checks both revisions, hashes every file and verifies that each checkout is detached, clean and registered with the source. In a separate trace, git twig 0.4.0 reported `stock Git: requested revision differs from source HEAD`. This tests the command a user runs, not its same-revision reflink path.

| Five rotations | Exclusive file data | Median creation | Median output blocks |
| --- | ---: | ---: | ---: |
| btree | **256 KiB** | 208.6 ms | **608** |
| Before delta patches ([1334019](https://github.com/hffmnnj/bloodtrees/commit/1334019d95056da3e046658ad8d701b2d9c51dc6)) | 16 MiB | 407.7 ms | 32,976 |
| Git | 16 MiB | **71.6 ms** | 33,128 |
| Git, four workers | 16 MiB | 73.8 ms | 33,128 |
| git twig | 16 MiB | 77.7 ms | 33,128 |

**Git won on speed, btree on storage.** All five samples per tool agreed on exclusive file data. We timed creation only, not first status or removal. Output blocks are the Linux `ru_oublock` delta for creation and its children, including Git administration. This is a separate counter from file extents, not a measure of physical device writes.

The build in this comparison handled same-path, same-size, untransformed files between 256 KiB and 16 MiB on Linux Btrfs. The [streaming version](#streaming-large-files) also handles length changes and larger files.

In a live checkout, btree never writes patches. The pre-delta binary could spend all 127 kernel comparisons per 16 MiB repeatedly subdividing mismatched ranges. The new path tries the whole window once, then scans a miss for matching 4 KiB runs and submits at most the 126 longest to `FIDEDUPERANGE`. For [edited files under new names](#moving-packages-after-a-native-git-checkout) and known mismatches it can skip the initial whole-window attempt. Only the kernel can approve a remap. The dirty-file regression test verifies the private bytes fell from 16 MiB to 256 KiB and checks both files, their inodes, Git status and both indexes. The extent counter cannot tell how much storage snapshots or partly referenced physical allocations retain.

## Streaming large files

[144 samples](stream.json) · [Harness](stream.py) · [Native meter](meter.c) · [Failure tests](../tests/scattered.py)

The previous build could share blocks after Git wrote the whole file. Streaming avoids that initial write even when the two revisions have different lengths. Both btree versions ended with the same exclusive data in every case. **Git was faster on all three single-file revision changes.**

| Single-file checkout | Tool | Create | Ready | Peak KiB | Output blocks | Private data |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Longer source | btree | 144 ms | 200 ms | 21,850 | 600 | 260 KiB |
| | Previous | 429 ms | 484 ms | 22,474 | 32,944 | 260 KiB |
| | Git | 70 ms | 124 ms | 22,574 | 32,840 | 16,388 KiB |
| Shorter source | btree | 137 ms | 193 ms | 21,942 | 600 | 268 KiB |
| | Previous | 239 ms | 293 ms | 22,496 | 32,960 | 268 KiB |
| | Git | 71 ms | 126 ms | 22,528 | 32,872 | 16,388 KiB |
| Text edits | btree | 88 ms | 138 ms | 6,744 | 800 | 256 KiB |
| | Previous | 144 ms | 194 ms | 20,692 | 720 | 256 KiB |
| | Git | 24 ms | 73 ms | 7,294 | 33,040 | 16 MiB |
| Clean HEAD | btree | 123 ms | 227 ms | 5,984 | 256 | 0 B |
| | Previous | 120 ms | 224 ms | 36,992 | 192 | 0 B |
| | Git | 132 ms | 237 ms | 39,838 | 65,848 | 32,772 KiB |

Each row shows medians over all six running orders. “Previous” is [d74f7af](https://github.com/hffmnnj/bloodtrees/tree/d74f7af3e206c4e70c065b7f78bf3882523461f7). The two binary targets are 16 MiB + 27 bytes, with 64 scattered 4 KiB edits and a source longer or shorter by 8,203 bytes. The text fixture changes ten bytes in each of 64 blocks of a compressible 16 MiB file. The clean control checks out 32 MiB + 21 bytes at the current commit. The source is flushed before the first run. Each checkout must have its own inode, the right contents, registration and detached HEAD, and a clean status.

Ready is creation plus the first `git status --porcelain`. Only creation contributes to Linux `wait4` counters. Peak is the largest single process's resident set, including waited-for Git children, **not** their sum. The meter forks from a small native process to avoid inheriting the fixture generator's peak. Output blocks (`ru_oublock`) include Git administration and aren't physical writes. They fell by 98% for the two length changes, but rose slightly for the text and clean controls. Git may still map a large compressed object, so the memory reduction depends on the data.

Timings vary. In the [earlier single-reader trial](stream-single.json), the same previous build took 241 ms rather than 429 ms on the longer source. The streamed version took 144 ms in both runs. The clean control here was 3 ms slower to create than the previous build.

### When filenames get reused

[72 checkouts](rotations.json) · [Benchmark](stream.py) · [Dirty donors and edit isolation](../tests/rotated.py)

Imagine a set of numbered assets. A new version moves every asset one place to the right. The old names still exist, but none holds the file you want. Looking only for missing names forced the [previous build](https://github.com/hffmnnj/bloodtrees/tree/7045a61e43e56615b4a30d016bc56bc6b709f029) to write every asset again.

| Requested version | Previous ready | btree ready | Git, 4 workers | Private file data, previous → btree |
| --- | ---: | ---: | ---: | ---: |
| 32 × 1 MiB, complete rotation | 218.16 ms | **158.76 ms** | 166.83 ms | 32 MiB → **0 B** |
| 32 × 1 MiB, one fell out of the set | 213.78 ms | 177.99 ms | **160.24 ms** | 32 MiB → **1 MiB** |
| 128 × 64 KiB, complete rotation | 217.10 ms | 57.52 ms | **52.68 ms** | 8 MiB → **0 B** |
| 128 × 64 KiB, unchanged control | 58.22 ms | 54.52 ms | **51.23 ms** | 0 B → 0 B |

All three programs receive the full commit ID and create a detached linked checkout. Ready is creation plus first `git status --porcelain`, median of six fresh processes per tool in all six orders. Git won three ready times and allocated 32, 32, 8 and 8 MiB respectively. Storage is exclusive non-inline working-file data measured in **every** checkout, not the index, metadata or temporary space. The harness verifies the revision, contents, distinct inodes and source state before retiring each disposable worktree.

For a requested revision other than `HEAD`, the new path checks the source index for another location even when the original path exists. With known blob sizes this starts at 4 KiB and requires the alternate to have the target length. If the same ID appears several times, an existing same-name source wins. A matching ID in the source index never proves the working file is clean: Git checks the private copy. On Btrfs a dirty alternate can supply unchanged ranges for a second, independently verified file.

The [integration test](../tests/rotated.py) covers SHA-1 and SHA-256, executable bits, tabs and non-ASCII names, symlinks, missing or stale donors, and a second copy with local edits. Both linked and independent checkouts needed only 4 KiB of private data for a pair of swapped 512 KiB files with a single 4 KiB edit in the source.

```sh
# Build 7045a61 separately, as in "Switching sparse cones".
python3 -B bench/stream.py ./bloodtrees --parent /path/on/btrfs \
  --baseline "$prior/bloodtrees" --rotations --retire > local-rotations.json
```

### Moving a directory and editing its files

[108 checkouts](relocate.json) · [Benchmark](stream.py) · [Donor and isolation checks](../tests/relocated.py)

An exact rename preserves a Git blob ID. Editing the file as well loses both the old path and the ID. We repeated the [small-file experiment](#small-files-with-changed-blocks), moving `assets/` to `relocated/` before requesting the older revision. The first four cases save space; the last two are controls.

| Change in the source | Files × requested KiB | Private before | Private now | Ready before | Ready now | Git ready |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Add a 4 KiB header | 128 × 32 | 4 MiB | **0 B** | 48.76 ms | 55.29 ms | 33.96 ms |
| Remove a 4 KiB header | 128 × 16 | 2 MiB | **512 KiB** | 39.37 ms | 55.73 ms | 24.23 ms |
| Replace a block | 64 × 64 | 4 MiB | **256 KiB** | 46.82 ms | 61.68 ms | 31.60 ms |
| Replace half the file | 256 × 8 | 2 MiB | **1 MiB** | 46.22 ms | 180.27 ms | 28.54 ms |
| Replace all data | 64 × 64 | 4 MiB | 4 MiB | 45.71 ms | 43.47 ms | 31.86 ms |
| Move only | 128 × 32 | 0 B | 0 B | 37.05 ms | 37.20 ms | 33.35 ms |

Git used the full requested size and reached first status sooner in **all six** cases. The 256-file case took 70–388 ms with the new path. Even a 400.5 ms run on the header insertion stays in the data. Each cell is a median over all six orderings of the new build, [d6f4dce](https://github.com/hffmnnj/bloodtrees/tree/d6f4dce2f58f994e2dc086ffde92fbf303e2a2f3) and Git with four checkout workers. We used a busy host, not an isolated timing lab. Private bytes count exclusive Btrfs file extents, not Git or filesystem metadata.

The fallback needs a different revision, a missing path and no exact object-ID donor. This first test used a regular filename unique in both listings. [Repeated filenames](#when-every-package-uses-the-same-filename) can also match when their parent directories distinguish them. A repeated target blob can [share one verified repair](#one-repair-for-many-copies). The two sizes must be within a factor of two and meet the [block-patching limits](#small-files-with-changed-blocks). This search runs only on a full, attribute-free checkout with a successful whole-tree preflight and listings of at most 512 KiB each. The name supplies a lead, not bytes to trust. Git verifies the reconstructed blob, even if the donor was locally edited.

```sh
python3 -B bench/stream.py ./bloodtrees --parent /path/on/btrfs \
  --baseline /path/to/d6f4dce/bloodtrees --relocate --retire > local-relocate.json
```

### When every package uses the same filename

[108 checkouts](nested.json) · [Benchmark](stream.py) · [Ambiguous names and dirty donors](../tests/relocated.py)

Repeat the [directory move](#moving-a-directory-and-editing-its-files) with a separate `pkg-NNN/release/lib/index.bin` in every package. Now the filename alone can't identify a source. Bloodtrees compares paths from the filename back toward the root and stops at a suffix unique to one source and one requested file. It matches whole components, so `lib` doesn't match `xlib`. A tie gives Git the job instead.

| Source edit | Requested files × KiB | Private data, before → now | Ready before | Ready now | Git ready |
| --- | ---: | ---: | ---: | ---: | ---: |
| Add a 4 KiB header | 128 × 32 | 4 MiB → **0 B** | 73.52 ms | 87.71 ms | 50.05 ms |
| Remove a 4 KiB header | 128 × 16 | 2 MiB → **512 KiB** | 69.95 ms | 110.63 ms | 41.44 ms |
| Replace a block | 64 × 64 | 4 MiB → **256 KiB** | 56.78 ms | 77.71 ms | 40.07 ms |
| Replace half the file | 256 × 8 | 2 MiB → **1 MiB** | 106.14 ms | 261.72 ms | 64.02 ms |
| Replace all data | 64 × 64 | 4 MiB → 4 MiB | 57.42 ms | 61.05 ms | 38.24 ms |
| Move only | 128 × 32 | 0 B → 0 B | 93.09 ms | 94.30 ms | 60.67 ms |

All four storage wins cost time. Git with four checkout workers won all six ready times and wrote the full requested size every time. Ready means creation through first status. Each median covers all six orders of the new binary, [e99f2ed](https://github.com/hffmnnj/bloodtrees/tree/e99f2ed1c5dbe9c65610e613a55b30c0e591ad09) and Git. The harness verifies the revision, hashes, source state, separate inodes and exclusive non-inline working-file data before retiring each disposable checkout. No Git administration or filesystem metadata is counted as working-file data.

```sh
python3 -B bench/stream.py ./bloodtrees --parent /path/on/btrfs \
  --baseline /path/to/e99f2ed/bloodtrees --nested --retire > local-nested.json
```

### Native Git and rotated assets

[72 checkouts](native.json) · [Harness](stream.py) · [Hook and identity tests](../tests/native_rotation.py)

`btree wt add` runs your Git. After a successful checkout it can look for another name for the same blob in the source index. For the full rotation, Git wrote 32 MiB in all three cases. The difference is how much file data stayed private.

| Detached checkout | Git ready | Previous `wt` ready | New `wt` ready | Private data, Git / previous / new |
| --- | ---: | ---: | ---: | ---: |
| 32 × 1 MiB, full rotation | 240.47 ms | 487.15 ms | 454.50 ms | 32 MiB / 32 MiB / **0 B** |
| 32 × 1 MiB, one missing | 237.90 ms | 265.20 ms | 270.78 ms | 32 MiB / 32 MiB / **1 MiB** |
| 128 × 64 KiB, full rotation | 75.69 ms | 90.90 ms | 94.11 ms | 8 MiB / 8 MiB / **0 B** |
| 128 × 64 KiB, unchanged | 75.51 ms | 92.60 ms | 92.22 ms | 8 MiB / 0 B / **0 B** |

Stock Git 2.55.0 won all four timings. The two wrappers split the timing wins against each other. Ready includes creation and first status, with a fresh process per command and all six orders per layout. The [previous build](https://github.com/hffmnnj/bloodtrees/tree/30da03abaf3f550370bbe6400b8836a7b09d4c42) only compared identical paths. We measured exclusive non-inline working data in every checkout, verified source and destination bytes, registrations, distinct inodes and detached revisions, then removed only the verified disposable worktrees. The output-block medians were identical across tools in each row. **This saves retained space, not the initial write or peak allocation.**

In a separate test a Git hook edited one 4 KiB block and the donor had a different 4 KiB edit. The wrapper preserved the hook's output and left just those 8 KiB private in a 2 MiB checkout. A failing hook left all 2 MiB private. The wrapper also skips storage work for ambiguous registrations or inherited Git context such as `GIT_INDEX_FILE`. Every remap requires the original destination inode and a kernel byte comparison.

```sh
# Build 30da03a separately as in "Switching sparse cones".
python3 -B bench/stream.py ./bloodtrees --parent /path/on/btrfs \
  --baseline "$prior/bloodtrees" --native --retire > local-native.json
```

### Moving packages after a native Git checkout

[108 native checkouts](native-nested.json) · [Harness](stream.py) · [Dirty and staged files](../tests/shifted_compact.py)

Run the [same directory move](#when-every-package-uses-the-same-filename) through `btree wt add`. Git creates every file and finishes its hooks first. The wrapper then uses the names in the two indexes to find matching blocks, even if an insertion moved those blocks forward or back.

| Change in each source file | Files | Private data, previous → new | Ready, previous → new | Stock Git ready |
| --- | ---: | ---: | ---: | ---: |
| Add a 4 KiB header | 128 | 4 MiB → **0 B** | 62.59 → 81.67 ms | 51.14 ms |
| Remove a 4 KiB header | 128 | 2 MiB → **512 KiB** | 52.58 → 68.18 ms | 42.45 ms |
| Replace a block | 64 | 4 MiB → **256 KiB** | 51.17 → 98.10 ms | 38.41 ms |
| Replace half the file | 256 | 2 MiB → **1 MiB** | 80.90 → 104.19 ms | 68.13 ms |
| Replace all data | 64 | 4 MiB → 4 MiB | 49.36 → 54.19 ms | 39.28 ms |
| Move only | 128 | 0 B → 0 B | 93.81 → 93.33 ms | 73.43 ms |

**Stock Git finished first on every input** and retained the full requested size. These medians include first status. We used all six orders of Git, [bd81956](https://github.com/hffmnnj/bloodtrees/tree/bd8195697d2a773ad41392c567b308ab2cbd900d) and [0b52388](https://github.com/hffmnnj/bloodtrees/tree/0b5238841754defe669c2da60319223fef3d9bcc). Each sample measures exclusive working-file extents on Linux Btrfs, not Git administration, temporary space or metadata.

`compact --apply` in a single linked checkout also handles this case. It prefers the same offset, then tries aligning the two ends when the size change is a multiple of 4 KiB and the larger file is at most twice as long. For unequal lengths only complete sectors qualify. `--against PATH` still compares corresponding paths only. This change does not extend `compact --pool` or the `space` estimate.

```sh
python3 -B bench/stream.py ./bloodtrees --parent /path/on/btrfs \
  --baseline /path/to/bd81956/bloodtrees --native-nested --retire > local-native-nested.json
```

### More than one changed file

| Files changed | btree create / ready | Previous | Stock Git | Private data, btree / Git |
| --- | ---: | ---: | ---: | ---: |
| 12 of 32 | 59 / 166 ms | 484 / 589 ms | 133 / 240 ms | 432 / 32,896 KiB |
| 16 of 16 | 45 / 101 ms | 272 / 327 ms | 72 / 128 ms | 572 / 16,448 KiB |
| 80 of 80 | 63 / 133 ms | 306 / 375 ms | 24 / 95 ms | 2,880 / 20,800 KiB |
| 2 of 80 | 35 / 105 ms | 314 / 384 ms | 24 / 94 ms | 72 / 20,800 KiB |

The first two workloads use files of 1 MiB + 73 bytes. The other two use 256 KiB + 73 bytes. We edit eight 4 KiB blocks per changed file, cycling through an unchanged length, a 4,124-byte reduction and an 8,230-byte extension in the source. Every timing includes all files. The instrumented `git status` is separate from creation.

[Ready time vs. exclusive data](../art/stream.svg) · [Chart source](../art/stream.d)

Bloodtrees reads Git blobs in windows of at most 32 KiB. Up to eight readers can patch separate files. Large blobs get fewer readers, down to one for targets over 8 MiB. Each reader compares against a private snapshot, never the mutable source, and only writes to an unnamed file. This earlier build required a same-path source of at least 128 KiB, a target of 256 KiB to 128 MiB, and a tree-wide check that found no attributes. [The current thresholds are lower](#small-files-with-changed-blocks). Git hashes the result before publication. For raw verification above 1 MiB, the Git child uses `core.bigFileThreshold=1m` without changing repository configuration. If the filesystem can't stage an anonymous file, Git checks out the file instead.

### Small files with changed blocks

[108 checkouts](sector-edits.json) · [Harness](stream.py) · [Boundary and isolation tests](../tests/pages.py)

A version header shifts every byte that follows. Looking only at identical offsets misses the entire file. On Btrfs, btree now tries the same streaming repair on small files that it used to reserve for targets of at least 256 KiB.

| Requested files | Previous ready | btree ready | Git ready | Private data, previous → btree | Output blocks, previous → btree |
| --- | ---: | ---: | ---: | ---: | ---: |
| 128 × 32 KiB, donor added a header | 124.47 ms | **56.14 ms** | 35.38 ms | 4 MiB → **0 B** | 8,536 → 272 |
| 128 × 16 KiB, donor lost a header | 93.36 ms | **46.34 ms** | 24.60 ms | 2 MiB → **512 KiB** | 4,424 → 1,296 |
| 64 × 64 KiB, one edit each | 145.12 ms | **52.85 ms** | 34.67 ms | 256 KiB → 256 KiB | 8,408 → 648 |
| 256 × 8 KiB, one edit each | 135.53 ms | **79.28 ms** | 28.90 ms | 1 MiB → 1 MiB | 4,664 → 2,504 |
| 64 × 64 KiB, unrelated files | 139.96 ms | **43.85 ms** | 32.40 ms | 4 MiB → 4 MiB | 8,408 → 8,328 |
| 128 × 32 KiB, unchanged | 37.71 ms | 39.62 ms | 34.15 ms | 0 B → 0 B | 176 → 176 |

Four-worker Git won all six timings and allocated the full target size in every case. Against [ab0e091](https://github.com/hffmnnj/bloodtrees/tree/ab0e091cf38028fb681125c53b2e11e47339dbd9) the new build was faster on all five changed inputs and 1.91 ms slower on the clean control. Timings are medians through first status over all six orders. Headers and edits are 4 KiB. The meter's output blocks include Git administration, not just file data. Exclusive non-inline working data was measured in every checkout.

Both inputs must have at least one 4 KiB sector, and at least one must be longer. The target limit is still 128 MiB. After a sector-aligned insertion or deletion, the unchanged suffix can still share blocks. The code also checks a unique alternate filename with a different length if the smaller file is at least half the size of the larger. Git rehashes the result before publication. If either file is too small or the attributes need conversion, the normal checkout path remains available.

```sh
python3 -B bench/stream.py ./bloodtrees --parent /path/on/btrfs \
  --baseline "$prior/bloodtrees" --pages --retire > local-sector-edits.json
```

### Reusing Git readers

[108 checkouts](readers.json) · [Harness](stream.py) · [Before](https://github.com/hffmnnj/bloodtrees/tree/f852c9d93f7f14c6016e218b0b53561c9655dabe) · [After](https://github.com/hffmnnj/bloodtrees/tree/99d8369ceec268d263f4d6b8618347be5a116492)

Every file changed. Reusing Git processes cut median creation time by **5–37%** compared with starting a reader for each file. The new build was ready sooner than the previous build on all six workloads. Stock Git was ready first on five. Both btree versions used the same amount of private file data in every run.

| Changed files | Previous create / ready | btree create / ready | Git create / ready | Peak MiB, btree / Git | Private KiB, btree / Git |
| --- | ---: | ---: | ---: | ---: | ---: |
| 80, loose | 101 / 170 ms | 64 / 133 ms | 23 / 92 ms | 14.8 / 25.8 | 2,880 / 20,800 |
| 80, packed | 74 / 147 ms | 55 / 124 ms | 34 / 104 ms | 11.6 / 41.6 | 2,880 / 20,800 |
| 64 uneven, loose | 100 / 201 ms | 95 / 197 ms | 127 / 228 ms | 6.8 / 7.2 | 1,024 / 30,976 |
| 64 uneven, packed | 80 / 183 ms | 61 / 162 ms | 52 / 152 ms | 10.4 / 66.7 | 1,024 / 30,976 |
| 128, loose | 105 / 213 ms | 92 / 202 ms | 48 / 155 ms | 23.5 / 63.4 | 4,608 / 33,280 |
| 128, packed | 148 / 268 ms | 111 / 225 ms | 52 / 165 ms | 15.5 / 63.3 | 4,608 / 33,280 |

The 80- and 128-file cases use the 256 KiB pattern above. The uneven tree puts eight files of 2 MiB + 59 bytes first, then 56 of 256 KiB + 27 bytes, each with four changed blocks. For each source, `git clone --no-local` produces a second copy with identical revisions. We checked the packs with `git verify-pack`: 80, 64 and 128 delta-compressed blobs respectively. Each table entry is a median over six orders. Peak means the largest single process during creation, not the sum of concurrent processes.

[Each reader](../delta.blood) handles at most 32 requests and holds one input/output pair at a time. For groups, `git cat-file --batch` runs with a 512 KiB delta-base cache limit, 1 MiB pack windows and a 2 MiB pack mapping limit. These are per-command Git settings, not a limit on total memory. Grouping by bytes helps keep the largest files on different workers. [Fault tests](../tests/scattered.py) split the stream into uneven packets, corrupt a later header or the data, drop a delimiter, truncate or extend the output and simulate a late Git error.

Use `--retire` to save space during the benchmark. After each measurement the harness checks the worktree, removes only its own clean registration with Git and verifies the original registry. This step isn't timed. The sources remain for inspection.

**Low file limits.** A Git subprocess needs several pipe descriptors during startup. On POSIX systems, `btree add` also uses the process's soft open-file limit to choose how many clones, readers, verifiers and writers can run together. It skips speculative staging below 32 descriptors. No system settings change. In [the regression test](../tests/scattered.py), a 32-descriptor limit previously stopped the checkout. Both SHA-256 checkouts now finish at that limit: 72 files, zero private file data at HEAD and 144 KiB at the older revision. This is not a guarantee if the caller has already occupied most descriptors.

### Shifted blocks and holes

![A 64 KiB insertion moves the suffix. The worktree shares the prefix and suffix and allocates 64 KiB.](../art/layout.svg)

[108 samples](layout.json) · [Harness](stream.py) · [Before shifted clones](https://github.com/hffmnnj/bloodtrees/tree/43d1a30978e999d0ff8625e39f8026c693f0cefd) · [Measured build](https://github.com/hffmnnj/bloodtrees/tree/99d8369ceec268d263f4d6b8618347be5a116492)

Each case checks out an older version of one binary. Start with 4 MiB plus 73 bytes of deterministic data. Insert or remove 64 KiB after the first 127 blocks, replace 3 MiB with zeroes, append 3 MiB of zeroes, insert a single byte, or replace all the data. Each tool runs six times per case, once in each possible order. Every run agreed on the storage result for its tool and input.

| Target change | Git KiB | Previous btree KiB | New btree KiB | Ready, Git / new btree |
| --- | ---: | ---: | ---: | ---: |
| Insert 64 KiB | 4,164 | 3,656 | **64** | 39 / 65 ms |
| Remove 64 KiB | 4,100 | 3,592 | **0** | 41 / 78 ms |
| Clear 3 MiB | 1,044 | 3,072 | **0** | 30 / 80 ms |
| Append 3 MiB of zeroes | 4,116 | 3,076 | **4** | 50 / 93 ms |
| Insert one byte | 4,100 | 3,592 | **3,592** | 38 / 68 ms |
| Replace all data | 4,100 | 4,100 | 4,100 | 39 / 65 ms |

KiB are exclusive working-file extents, not logical sizes or Git metadata. Ready includes the first status. **Git won all six speed comparisons.** The aligned insertion used 98.5% less private data than Git. The [first shifted-clone build](https://github.com/hffmnnj/bloodtrees/blob/f852c9d93f7f14c6016e218b0b53561c9655dabe/bench/layout.json) needed an extra 4 KiB for the final 73 bytes on both insertion and deletion. Neither a one-byte shift nor unrelated input benefited from the new search.

The new file starts sparse. For each nonzero block we compare Git's bytes with the private snapshot at the same offset first, then at the offset predicted by the length difference if that difference is a whole number of blocks. A match can span many pipe reads but costs one range clone. If the filesystem refuses it, the same verified bytes are copied. A partial block can be shared when the range ends at both files' ends, even at different offsets. This is a checkout optimization, not an in-place rewrite or a general diff engine.

Run `TMPDIR=/path/on/btrfs python3 -B tests/layouts.py ./bloodtrees` for linked and independent checkouts. It checks the extent union including the source, sparse output, a shifted run split at a pipe boundary, post-checkout edits, Git status, and the original files and index.

### Moving sections without changing file size

[108 checkouts](moves.json) · [Harness](stream.py) · [Isolation and false matches](../tests/layouts.py) · [Previous build](https://github.com/hffmnnj/bloodtrees/tree/80029d9524bebfd343c98f09252b75a26b6246bc)

When two sections trade places, the file length gives no clue where either one went. We checked out the same 4 MiB binary from six newer versions. In the swap test, **all 32 sections moved and none needed a private copy**. Linux reported 64 output blocks instead of 8,256, a 99.2% reduction. That counter includes Git bookkeeping and is not a measure of physical disk space.

| Newer version on disk | Previous ready | New ready | Git ready | Private KiB, previous → new | New output blocks |
| --- | ---: | ---: | ---: | ---: | ---: |
| Add 128 KiB at front, trim end | 59.35 ms | 60.98 ms | 37.52 ms | 4,096 → **128** | 320 |
| Drop 128 KiB at front, fill end | 59.98 ms | 60.81 ms | 38.16 ms | 4,096 → **128** | 320 |
| Swap each pair of 128 KiB neighbors | 60.39 ms | 63.74 ms | 37.87 ms | 4,096 → **0** | 64 |
| Replace all data | 61.11 ms | 62.43 ms | 39.71 ms | 4,096 → 4,096 | 8,256 |
| Add one byte at front, trim end | 62.30 ms | 63.17 ms | 39.08 ms | 4,096 → 4,096 | 8,256 |
| Add 128 KiB at front, keep end | 62.93 ms | 62.44 ms | 39.99 ms | 0 → 0 | 64 |

Medians of six fresh processes per tool and input on Linux Btrfs, once in each of the six orders. Ready includes the first Git status. Four-worker Git won all six timings and used 4,096 KiB of exclusive working-file extents every time. The new `add --linked` was slower than the previous build on five inputs. Only the last row changes the length. The table excludes Git files and filesystem metadata from private KiB.

If the usual offsets miss, the reader looks for two consecutive 4 KiB blocks in a moving window of up to 256 blocks. It samples 48 bytes per block to suggest an offset, then compares **every byte** in the candidate range before sharing it. The reader keeps 2,080 bytes of state, independent of file size. Distant moves, short runs and ambiguous samples can still miss. Unmatched bytes are written normally. Git verifies the result before publication. This is a clone-first checkout optimization, not a change to `wt add` or in-place compaction.

```sh
python3 -B bench/stream.py ./bloodtrees --parent /path/on/btrfs \
  --baseline "$prior/bloodtrees" --moves --retire > local-moves.json
```

### Repeated files on a new branch

[90 checkouts](twins.json) · [Harness](stream.py) · [Failure and isolation tests](../tests/twins.py) · [Previous build](https://github.com/hffmnnj/bloodtrees/tree/6d18d5785f37703b15364cca30e9fe08ec1f2960)

The starting commit has **no working files**. The requested revision adds one or more files under several names, as when each package ships a copy of the same asset. There’s nothing in the original checkout to clone. Git writes the first instance of each missing blob and Bloodtrees clones it for the other paths. Each gets its own inode and executable bit.

| New files | Previous and Git | New btree | Previous ready | New ready | Git ready |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2 copies of one 4 MiB file | 8 MiB | **4 MiB** | 141.47 ms | 192.46 ms | 67.61 ms |
| 16 copies of one 1 MiB file | 16 MiB | **1 MiB** | 202.57 ms | 125.40 ms | 81.30 ms |
| 8 bundles of 8 × 256 KiB | 16 MiB | **2 MiB** | 210.15 ms | 129.01 ms | 83.98 ms |
| 64 pairs of 64 KiB | 8 MiB | **4 MiB** | 127.33 ms | 108.47 ms | 51.56 ms |
| 64 different 128 KiB files | 8 MiB | 8 MiB | 123.54 ms | 66.12 ms | 49.31 ms |

**Why count the union?** Per-file exclusive data added up to zero for the 16 copies. The files still needed one 1 MiB allocation. We counted that allocation once using FIEMAP on Linux Btrfs, excluding Git state and filesystem metadata. All six rounds agreed on the union for every tool and input. Changing one copy didn’t change its siblings in the isolation test.

Ready includes the first status. These are medians of fresh processes in all six orders, with four Git checkout workers and a threshold of 16 files. The new build took **15–46% less time on four inputs** than the previous build. Even the all-different control benefited from checking working files in one Git refresh instead of a second scan. Four-worker Git won all five timings.

**The 4 MiB pair took 36% longer than before.** Creation alone ranged from 114 to 329 ms. A clone of a freshly written file can [wait on writeback](#where-did-the-554-ms-creation-spike-come-from). We kept all six samples. Median peak single-process RSS fell from 13,754 to 9,424 KiB on this pair, but increased from 5,874 to 6,072 KiB on the 64 smaller pairs.

This path requires a full clone-first checkout, files over 2 KiB, and a bounded attribute check without checkout conversion. It works across staging batches. Every clone is hashed before publication. Git checks the finished working files, including the first copy. A denied clone falls back to Git; a collision or a changed first copy prevents a successful handoff. `--copy` still writes independent data.

```sh
python3 -B bench/stream.py ./bloodtrees --parent /path/on/btrfs \
  --baseline "$prior/bloodtrees" --twins --retire > local-twins.json
```

### One repair for many copies

[108 clone-first checkouts](edited-copies.json) · [108 native checkouts](native-copies.json) · [Harness](stream.py) · [Interruption and isolation tests](../tests/patch_copies.py)

Suppose 16 packages used to ship the same 1 MiB file. Today the repository has one copy under a new directory, with a different first 4 KiB. How much space does the older checkout need?

**Git added 16 MiB. The previous btree added 1 MiB. Both new modes added 4 KiB.** We measured the union of the source and checkout extents, then subtracted the source union. Counting only exclusive bytes would miss that last 4 KiB because every copy shares it. Neither figure includes index files or filesystem metadata.

| Older checkout | Git | Previous linked / native | New, both modes | Linked / tuned Git ready | Native / stock Git ready |
| --- | ---: | ---: | ---: | ---: | ---: |
| Two copies of 4 MiB | 8 MiB | 4 / 4 MiB | **4 KiB** | 112.31 / 65.99 ms | 96.02 / 68.60 ms |
| 16 copies of 1 MiB | 16 MiB | 1 / 1 MiB | **4 KiB** | 110.88 / 80.36 ms | 180.34 / 123.05 ms |
| Same, all names tied | 16 MiB | 1 / 1 MiB | **4 KiB** | 112.30 / 82.56 ms | 333.14 / 125.78 ms |
| 8 bundles of 8 × 256 KiB | 16 MiB | 2 / 2 MiB | **32 KiB** | 109.42 / 85.36 ms | 150.53 / 128.76 ms |
| 64 pairs of 64 KiB | 8 MiB | 4 / 4 MiB | **256 KiB** | 79.15 / 53.76 ms | 97.08 / 74.87 ms |
| 64 different 128 KiB files | 8 MiB | 256 KiB / 8 MiB | **256 KiB** | 69.76 / 50.33 ms | 114.78 / 71.91 ms |

**Git was faster in all 12 comparisons.** Through first status the new linked build also took longer than the previous one on five inputs. We ran each group in all six orders on a busy Linux Btrfs host. The two sets use separate fixtures: `add --linked` competes with four-worker Git, `wt add` with stock Git. All six samples agreed on storage for each tool and input. The previous build was [bd81956](https://github.com/hffmnnj/bloodtrees/tree/bd8195697d2a773ad41392c567b308ab2cbd900d), the new one [0b52388](https://github.com/hffmnnj/bloodtrees/tree/0b5238841754defe669c2da60319223fef3d9bcc).

**Initial writes differ.** With 16 copies, Linux reported 104 median output blocks for clone-first creation, down from 2,144. Four-worker Git used 32,912. The native wrapper still wrote the full checkout (32,848 blocks). Output blocks include Git state and are not a count of physical device writes.

Normally one old path has a longer matching suffix than the rest. In the tied case only the filename matches. Ties qualify only if every closest target needs the same object and there is just one source. The [ambiguity tests](../tests/relocated.py) put the source before, between and after the matches, then add a conflicting target or source.

Clone-first creation verifies a private repair before using it to supply other names. Git checks each copy and the final checkout. One test needs only a single new sector for 771 separate files, crossing a 768-file batch boundary. The native wrapper instead compares the primary file first, then the local copies. The kernel verifies every range before sharing it.

```sh
for test in edited-copies native-copies; do
  python3 -B bench/stream.py ./bloodtrees --parent /path/on/btrfs \
    --baseline /path/to/bd81956/bloodtrees --"$test" --retire > "local-$test.json"
done
```

### Large copies in packed repositories

[72 checkouts](large-copies.json) · [108 smaller controls](bounded-copies.json) · [Benchmark](stream.py) · [Failure cases](../tests/twins.py)

Two paths need the same 16 MiB file. First, start with no working files. Then repeat with a single renamed file whose first 4 KiB differ. For each case, compare loose Git objects with a transport clone of the same commits. `git verify-pack` confirmed that Git stored the requested file in full in the first pack and as a delta in the second.

| Starting point | Peak KiB, previous → new | Stock Git KiB | Ready, previous → new | Git ready | New file data, btree / Git |
| --- | ---: | ---: | ---: | ---: | ---: |
| Empty, loose | 22,276 → 22,406 | 22,506 | 329.91 → 334.26 ms | 237.74 ms | 16 / 32 MiB |
| Empty, packed | 37,898 → **7,394** | 38,418 | 279.99 → 272.38 ms | 149.66 ms | 16 / 32 MiB |
| Edited, loose | 21,772 → 21,802 | 22,564 | 380.86 → 371.61 ms | 237.93 ms | 4 KiB / 32 MiB |
| Edited, packed | 53,724 → **38,580** | 54,544 | 366.50 → 334.85 ms | 160.25 ms | 4 KiB / 32 MiB |

**Peak RSS fell 80.5% for the full packed object and 28.2% for the delta.** That's the largest individual process during creation, including Git children, not their sum. The delta still needs its base. Loose objects saw no memory improvement. Stock Git won all four ready times. These are medians through first status on Linux Btrfs, one sample per tool in each of six orders. Both btree versions used the same [incremental file data](#one-repair-for-many-copies) in every sample.

The [previous build](https://github.com/hffmnnj/bloodtrees/tree/0b5238841754defe669c2da60319223fef3d9bcc) could map the pack while also holding the full file. Bloodtrees now asks Git to use 1 MiB pack windows with a 2 MiB mapping budget for a large single-blob repair. For missing files over 1 MiB in a small, attribute-free batch, Git can stream the first copy. The final verification workers can stream too. These settings apply only to the child commands. They don't change repository configuration or cap total memory.

We repeated the six smaller [copy fixtures](bounded-copies.json) against the previous build and four-worker Git. The new build was ready sooner than the previous one on three inputs and later on three. Four-worker Git was fastest on all six. All storage measurements matched the earlier run. The [integration tests](../tests/twins.py) exercise small and large files with late edits, failed Git commands, collisions, changed attributes, conversion to CRLF and permission failures.

```sh
for test in large-copies edited-copies; do
  python3 -B bench/stream.py ./bloodtrees --parent /path/on/btrfs \
    --baseline /path/to/0b52388/bloodtrees --"$test" --retire > "local-$test.json"
done
```

### Sharing new files after Git checks them out

[90 native checkouts](native-twins.json) · [Harness](stream.py) · [Editor and hook tests](../tests/tracked_scan.py)

`btree wt add` runs Git first, including hooks. After Git succeeds, an unpaired tracked file can supply matching blocks to other paths with the same Git object ID in that checkout. `compact` does this too when comparing different commits by default. An explicit `--against PATH` still compares corresponding paths only.

| New files | Git and previous `wt` | New `wt` | Previous ready | New ready | Git ready |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2 copies of one 4 MiB file | 8 MiB | **4 MiB** | 76.69 ms | 96.54 ms | 66.68 ms |
| 16 copies of one 1 MiB file | 16 MiB | **1 MiB** | 135.57 ms | 198.72 ms | 124.92 ms |
| 8 bundles of 8 × 256 KiB | 16 MiB | **2 MiB** | 140.75 ms | 272.00 ms | 132.29 ms |
| 64 pairs of 64 KiB | 8 MiB | **4 MiB** | 88.20 ms | 130.55 ms | 76.48 ms |
| 64 different 128 KiB files | 8 MiB | 8 MiB | 84.81 ms | 83.77 ms | 72.03 ms |

These are the same inputs and union measurements as [clone-first checkout](#repeated-files-on-a-new-branch), but the comparison is with stock Git, not four-worker Git. Each tool ran six times in all orders. Ready includes the first status. The previous build was [717cbff](https://github.com/hffmnnj/bloodtrees/tree/717cbff92fde286b0442a99f1dbdaea1622079a2).

**This saves space, not initial writes.** On the 16-copy fixture, Git and both wrappers reported 32,864 median output blocks. Git won all five timings. Use `add --linked` when you want to avoid creating extra copies in the first place. Use `wt add` when Git’s own checkout semantics matter.

**Already checked out with Git?** `btree compact --pool PATH` can now find these matches in a single named worktree. On five [existing Git checkouts](tracked.json), the previous scanner found no matches. The new one predicted 4, 15, 14, 4 and 0 MiB in table order. Applying each preview reduced the union by exactly that amount. Repeating each survey found nothing left to share. An unpaired file becomes a read-only source, never a target in the same pass. Dirty files can still share the blocks they have in common.

```sh
python3 -B bench/stream.py ./bloodtrees --parent /path/on/btrfs \
  --baseline "$prior/bloodtrees" --native-twins --retire > local-native-twins.json
```

## Estimate savings

`btree space` uses the same comparisons as `compact --pool` with changes disabled. The primary supplies tracked files. Linked checkouts are processed in sorted path order and can supply blocks to later checkouts. `--include-ignored` adds three separate comparisons, one per output category. No match crosses a repository or category boundary.

Use a non-bare repository with its own `.git` directory and a Linux Btrfs filesystem with 4 KiB blocks and `openat2`. Pass `--repo` once per repository or omit it to inspect the current one. `--under` takes an existing directory relative to the caller or an absolute path. Overlapping roots select each checkout once. A checkout may itself be the root. No checkout selected means a zero estimate.

```sh
btree space --under /var/tmp --include-ignored --json > estimate.json
```

The version 1 JSON object reports `complete`, `matched_bytes`, `worktrees` (the selected count), `scopes` and `repositories`. Each repository includes its primary and an array of worktrees. Each worktree includes a path, matched bytes and scope results. Each scope reports `name`, `matched_bytes`, `candidates` and `unavailable`. `error` on a repository or worktree explains a skipped scan. Check **both** the exit code and `complete` before using the totals. Bad arguments can fail before producing JSON.

### Previewing one linked checkout

[36 previews](preview.json) · [Harness](linked.py)

Plain `btree compact` lists how many tracked files it could compare with the primary. It now checks paths in groups of 512 and reuses parent directory handles. To estimate **bytes** that are still private, use `btree space` instead.

| Tracked paths | Candidates | Previous preview | New preview | Peak KiB, previous → new |
| --- | ---: | ---: | ---: | ---: |
| 3,105, clustered | 3,072 | 81.03 ms | **16.45 ms** | 5,210 → 5,246 |
| 2,081, scattered | 2,048 | 57.19 ms | **19.06 ms** | 5,234 → 5,204 |
| 4,129, mixed sizes | 512 | 62.30 ms | **19.69 ms** | 5,318 → 5,502 |

Medians of six fresh processes per binary on the same [packed layouts](#packed-repositories), alternating the order against [30da03a](https://github.com/hffmnnj/bloodtrees/tree/30da03abaf3f550370bbe6400b8836a7b09d4c42). The primary and linked checkout were at the same revision. All previews reported the expected candidate count and zero output blocks. The harness checked file bytes, identity, modes, modification and change times, both indexes, status and worktree registration. Peak is the largest single-process RSS, not a sum.

```sh
python3 -B bench/linked.py ./bloodtrees --parent /path/on/btrfs \
  --baseline "$prior/bloodtrees" --preview > local-preview.json
```

### Sparse inventories

[262,144 paths](sparse_scan.json) · [2,097,152 paths](sparse_million.json) · [Benchmark](sparse_scan.py) · [Dirty and staged files](../tests/sparse_scan.py)

<picture>
  <source media="(max-width: 600px)" srcset="../art/press/scan-tall.svg">
  <img src="../art/press/scan-wide.svg" alt="One folder in leaf. A red maple with 512 leaves, one per checked-out file, stands over 4,095 seeds, one per folder left closed: 4,607 index entries for 2,097,152 paths in each checkout. btree space surveyed three checkouts in 77 ms, the median of six runs.">
</picture>

How much work should it take to look at 512 files? Previously `btree space` asked Git to list every tracked path and then discarded the ones outside the checkout. Now it asks for the sparse index directly. Each omitted directory takes one record. With 262,144 paths per commit, the median survey was **40.7× faster** than [the previous build](https://github.com/hffmnnj/bloodtrees/tree/3598032fe5adc60d460abc61235c9ca6fb7549f5).

| Preview | Before | Now | Peak RSS before → now | 2,097,152 paths |
| --- | ---: | ---: | ---: | ---: |
| `space` | 2,083.99 ms | **51.24 ms** | 75,324 → 4,868 KiB | 76.67 ms |
| `compact --pool` | 2,092.89 ms | **50.67 ms** | 75,144 → 4,894 KiB | 75.66 ms |
| `compact` | 794.74 ms | **11.36 ms** | 56,930 → 4,874 KiB | 17.76 ms |

These are Git trees, not millions of files on disk. The fixture reuses a subtree with 512 distinct blobs across 512 or 4,096 project directories. The primary and two linked checkouts each select one project. Their v4 indexes hold 1,023 or 4,607 entries. `space` and `compact --pool` compare all three checkouts. Plain `compact` counts candidate pairs between one linked checkout and the primary. It doesn't predict savings.

The first three numeric columns use the smaller project and six runs per tool in alternating order. The last column uses six runs of the new tool alone. A separate `space` attempt on the larger project hit the previous build's 128 MiB Git output limit. No time is assigned to that failure. Each result is a median; RSS is for the largest single process. All 54 timed previews reported zero output blocks. On each fixture the pool predicted 4 MiB. Applying it reduced the measured union from 6 MiB to 2 MiB, with unchanged file bytes, inodes, modification times and Git indexes. A repeat survey found no remaining matches.

```sh
# Build the previous revision as in "Switching sparse cones".
python3 -B bench/sparse_scan.py ./bloodtrees --baseline "$prior/bloodtrees" \
  --parent /path/on/btrfs > sparse_scan.json
python3 -B bench/sparse_scan.py ./bloodtrees --projects 4096 \
  --parent /path/on/btrfs > sparse_million.json
```

### Scanning a full index

[60 timed previews and five existing checkouts](tracked.json) · [Harness](tracked.py) · [Failure tests](../tests/tracked_scan.py) · [Previous build](https://github.com/hffmnnj/bloodtrees/tree/717cbff92fde286b0442a99f1dbdaea1622079a2)

Unlike a sparse index, a full index lists every tracked path, even when most files are missing from disk. Each `btree space --json` command scans a primary checkout and two linked checkouts. Counts below are **per checkout**. The first pass sees private data. The second sees the same files after `compact --pool --apply`.

| Index entries | Present | Pass | Previous | New | Peak process KiB, previous → new |
| ---: | ---: | --- | ---: | ---: | ---: |
| 4,096 | 4,096 | First | 268.27 ms | 248.73 ms | 6,516 → 5,730 |
| 4,096 | 4,096 | Shared | 268.64 ms | 243.67 ms | 6,340 → 5,660 |
| 131,072 | 512 | First | 770.36 ms | **167.16 ms** | 42,304 → 31,636 |
| 131,072 | 512 | Shared | 755.38 ms | 169.26 ms | 42,312 → 31,698 |
| 131,072 | 0 | First | 715.43 ms | **137.19 ms** | 41,974 → 31,708 |

Medians of six runs per build and case, alternating order. Both builds returned identical reports and wrote zero output blocks. The pooled file-data union fell from 48 to 16 MiB on the full checkout and from 6 to 2 MiB on the partial one. Both reductions matched the previews. The empty case measures traversal cost, not a storage saving.

The scanner reads NUL-delimited Git records in batches, checks file identity and retains only eligible paths. It waits for Git to finish successfully before sharing any blocks from that listing. It opens a donor only for a private, eligible extent. In a separate inotify check on the first 512-file primary directory, both builds opened all 512 files on the first pass. After pooling, the previous build still opened 512 and the new build opened **none**.

```sh
python3 -B bench/tracked.py ./bloodtrees --baseline "$prior/bloodtrees" \
  --parent /path/on/btrfs > local-tracked.json
```

### Dependency inventories

[All 12 runs](listing.json) · [Benchmark](listing.py) · [Packet boundary tests](../tests/listing.py)

Most of the files in this fixture are too small to share. Two linked worktrees have 512 packages apiece, each with 96 files. Of **98,304 paths**, only 2,048 qualify. Instead of allocating a full path for each name, Bloodtrees checks batches of up to 512 Git records, reuses the last directory handle and keeps names only for candidates.

| `btree space --include-ignored --json` | Median time | Peak process RSS | Estimate |
| --- | ---: | ---: | ---: |
| [Previous build](https://github.com/hffmnnj/bloodtrees/tree/f90e5a7674da9ac889f43cf42907f07bd9449d6a) | 501.07 ms | 7,548 KiB | 10 MiB |
| Batched metadata | **390.84 ms** | 7,660 KiB | 10 MiB |

The median scan took **22% less time** but used 112 KiB more peak memory. Six fresh processes per tool, alternating the order each round. Both builds returned identical reports, with zero output blocks. The benchmark verifies the starting extent union, donor bytes, files and Git state. It doesn't apply changes.

```sh
# Build f90e5a7 separately as in "Switching sparse cones".
python3 -B bench/listing.py ./bloodtrees --baseline "$prior/bloodtrees" \
  --parent /path/on/btrfs > local-listing.json
```

### Compare two storage plans

```sh
btree space --include-ignored --from-primary --zstd --json > plans.json
jq 'select(.complete) | {share: .pool.matched_bytes, combined: .estimated_savings_bytes}' plans.json
```

With `--zstd`, the version 1 response wraps the ordinary report in `pool` and includes a `compression` preview. The outer `estimated_savings_bytes` adds only the `tracked` and `node_modules` matches to the compression estimate. It **replaces** the `target` and `build` matches. Either plan can win. `--from-primary` affects pooling, never compression.

Add `--dependencies` to get version 2. The combined total then uses only `tracked` from the pool, plus `compression` for builds and `dependency_compression` for installed packages. The three nested reports retain their version 1 formats. `--small-files` applies to both compression previews. `--link-pairs` applies only to builds. The combined total does **not** assume any further savings from pooling leftover plain files.

The [combined survey test](../tests/space_zstd.py) compares both parts against separate previews in two repositories. It checks the worktree filter, duplicate scope, missing directories and the no-write contract.

The [chart renderer](../art/space.d) accepts the ordinary report and both plan versions. On four fresh [Cargo worktrees](#share-compressed-builds), the [read-only preview](plans.json) estimated **201.59 MiB** from sharing alone and **241.27 MiB** when compressing builds instead. Both totals include the same 16 KiB of matching tracked blocks. These are estimates, not the measured results below. Reproduce the [comparison](../art/plans.svg) with `ldc2 -run art/space.d < bench/plans.json > art/plans.svg`. To draw just the matching blocks by scope, use `jq .pool bench/plans.json | ldc2 -run art/space.d > pool.svg`.

This is a live scan, not a snapshot. It does not flush pending writes, prune stale entries or run a build. A file can change or disappear between enumeration and comparison. Inline data, hard links, shared or compressed destination mappings and metadata are outside this estimate. Snapshots can keep even a matched extent allocated.

Run `TMPDIR=/path/on/btrfs python3 tests/space.py ./bloodtrees`. This [test](../tests/space.py) compares the report with all four explicit previews, checks that data, inodes, timestamps, indexes and extents haven't changed, then applies only to a disposable fixture. Its predicted 11 MiB matches the measured reduction in the union of file extents including donors. A second survey finds zero remaining matches.

The [example](estimate.json) contains only the summary fields of this fixture’s pre-compaction JSON. Regenerate the [chart](../art/space.svg) with `ldc2 -run art/space.d < bench/estimate.json > art/space.svg`. For your own repos, keep the full report private: it contains absolute paths. The chart also accepts partial reports and labels them as such.

The matcher reads 32 KiB at a time but picks the donor independently for each 4 KiB block. [Boundary test](../tests/pool_ranges.py): `python3 tests/pool_ranges.py ./bloodtrees` checks switches within and across read windows, an unaligned shorter file, a matching partial EOF and a run longer than the 16 MiB remap limit. Both the original and batched readers predicted and shared 25,595,904 bytes. The test measures each file's private blocks by subtracting the other files' extent union from the combined union. Looking at the donor’s `btrfs du` exclusive count alone can miss private blocks in partially shared extents.

### Repeat scans

[72 timed surveys](rescan.json) · [Harness](rescan.py) · [Deferred donors](../tests/deferred.py) · [Git listing faults](../tests/listing.py)

Four linked worktrees contain the same build outputs under different names. The first scan sees independent allocations. After we apply sharing to the fixture, we scan again. Finally we rewrite one 4 KiB block with identical bytes in every eighth file in the last worktree. Those writes create private allocations eligible for sharing again.

| Files per checkout | State | Previous | btree | Files read in last checkout |
| --- | --- | ---: | ---: | ---: |
| 16 × 4 MiB | Private | 67.2 ms | 66.4 ms | 16 → 16 |
| | Shared | 55.7 ms | 30.8 ms | 16 → 0 |
| | Rewritten | 55.8 ms | 38.1 ms | 16 → 2 |
| 1,536 × 8 KiB | Private | 234.7 ms | 231.8 ms | 1,536 → 1,536 |
| | Shared | 232.9 ms | 116.3 ms | 1,536 → 0 |
| | Rewritten | 239.8 ms | 139.2 ms | 1,536 → 192 |

Each time is the median of six `space --include-ignored --json` commands. We alternate the order against [27f0b89](https://github.com/hffmnnj/bloodtrees/tree/27f0b89f898becc32e2012cb317dcd4795d0306f). Both tools must give the same per-tree predictions, agree with the extent union and write zero output blocks. Checks run outside the timer. File reads count distinct names with a Linux `IN_ACCESS` event under the fourth checkout's build directory in separate runs. This excludes Git metadata, directory scans and reads in other worktrees. A file access is not necessarily a device read.

The scanner asks Btrfs whether a file is already entirely shared. If so, it keeps the path as a potential donor without reading its contents. A private file of the same size can trigger the deferred read. Fragmented files can't be grouped by their first physical address alone. After a batch without sharing, Bloodtrees samples the next batch of small files for shared mappings; the rest get ordinary content comparisons. The diagnostic `candidates` count can fall when the scanner skips a redundant comparison. Physical addresses never authorize a remap.

Keeping deferred donors can cost memory. On the small-file rewrite test, median peak single-process RSS rose from 5,762 to 7,170 KiB. Both versions stayed below 5 MiB on the other five median measurements.

Git paths arrive as NUL-terminated records. The scanner drops small files, hard links and non-files as it goes. The 128 MiB listing limit applies to retained path bytes, not discarded names. In-memory metadata and donor tables take additional space. The scanner waits for a complete listing **and** a successful Git exit before using those records. A failed listing stops that checkout's pass, even if Git already printed valid candidates. Prior worktrees in an applied pool may already have changed.

The survey isn't an integrity check. It doesn't need to read every shared file. A deferred donor that becomes unavailable during a later comparison counts against the worktree being processed then. The report is partial and the command exits nonzero. Git writes diagnostics to stderr.

## Pool existing worktrees

[Raw data](pool.json) · [Harness](pool.py) · [Safety checks](../tests/pool.py) · [Earlier three-scope run](https://github.com/hffmnnj/bloodtrees/blob/80dfdb1e072fca4eb9cade0b39094af4472befc6/bench/pool.json)

The fixture creates a primary checkout and three Git worktrees. Each branch moves eight 1 MiB files to a different directory, changes the header of another file, and has 16 small files in common with the primary. Two worktrees also contain a 4 KiB uncommitted edit each. The primary is switched back to a commit without the moved files or header variants.

The harness measures the **union** of FIEMAP ranges for all tracked files, including donors. Adding up exclusive bytes would overstate savings: once two files share an extent, neither reports it as exclusive, but one copy still occupies space. The harness checks file hashes, inode numbers, modification times and Git status at each stage. It requires the read-only prediction to match the measured incremental reduction and a second preview to find zero remaining matches.

Use Linux with `openat2` and a Btrfs volume with 4 KiB blocks. The preview reads actual files. It does not flush pending writes or include inline, compressed, shared or unknown mappings. The apply pass uses `FIDEDUPERANGE` on consecutive equal blocks. Pause writers for a repeatable estimate. Remaps are not transactional: an unavailable file can leave other matches shared. The count does not include Git metadata and isn't a filesystem free-space measurement.

The dependency pass installs four files at three depths in ignored `node_modules` directories, then patches one 4 KiB block. It checks that only `--dependencies` finds these matches. Git enumerates only ignored, untracked files. A streaming content fingerprint groups equal-length files on the same device even across renames. Matching names and lengths can also identify partial matches. Neither is proof of equality.

**Primary donors.** `space --include-ignored --from-primary` and `compact --pool PATH --dependencies --from-primary` can read the primary's ignored files even when `--under` or the pool list selects just one linked checkout. The same flag works with `--artifacts` and `--artifacts=build`. The primary files never enter a destination batch. The scanner groups them by device and size, deferring content reads until a possible match appears. A large primary can cost more time and memory to index.

In [tests/primary.py](../tests/primary.py), the extra matches totaled **4,063,232 bytes** in one worktree: 1,441,792 dependency bytes, 1,572,864 target bytes and 1,048,576 build bytes. The first two totals include a partial match and two different-length Rust artifacts respectively. The test checks the primary's physical ranges, inode identities, contents, index and status, the preview against each change in extent union, and a second pass. It also tests a file with one block matching the primary and a different block matching an earlier worktree.

The `--artifacts` pass uses the same rules below `target`, except that it skips `node_modules`, `*.lock` and `*.part.bin`. For Rust's `dep-graph.bin` and `query-cache.bin` it compares consecutive sessions in Git path order within each incremental crate directory, even when the files have different sizes. The fixture writes three pairs of simulated graphs. Each second graph has a new first block and 512 KiB of appended data. The preview, actual remaps and measured reduction all came to 6,279,168 bytes. These are synthetic inputs, not a general prediction for a Rust build.

`--artifacts=build` checks ignored files below `build` outside `target` and `node_modules`. Three renamed copies of a 1 MiB file shared 2 MiB, while three unique files kept their own allocations. The harness places the other two ignored scopes inside `build` and verifies their extent counts don't change during this pass.

Ordinary content and name lookups require equal lengths on the same device. The pool keeps the first path and its identity without reading its contents until a second candidate appears. This applies to build and web output at all eligible sizes and to dependencies from 256 KiB. Smaller dependencies keep Git's order for the [shared-block sampling pass](#repeat-scans). Rust's variable-length cache comparison runs before this filter. A compression preview still has to inspect unique files to estimate their savings.

For the first occurrence of a size from 256 KiB through 16 MiB under `target`, the scanner also recognizes `lib<crate>-<16 hex digits>.rlib` and `.rmeta`. It compares the previous variant on the same device with the same crate, extension and 256-byte size bucket. It's a bounded search, so it can miss useful matches across a bucket boundary. Different lengths can only share whole 4 KiB blocks. Later files of exactly the same size still use the ordinary lookup. In the [regression test](../tests/pool.py), two patched libraries and two renamed copies shared **6,283,264 bytes** instead of just the 3 MiB from renamed copies. A second pass found nothing else to share.

`TMPDIR=/path/on/btrfs python3 tests/pool.py ./bloodtrees` also checks missing donors, same-size decoys, tracked exceptions, nested installs, lock files, external hard links and redirected paths.

### 423 worktrees

We used [89363a5](https://github.com/hffmnnj/bloodtrees/tree/89363a5b2b2f263ae696ca42d07fead68ed60968) to pool previously measured, disposable Btrfs checkouts. [All 40 groups](dogfood.json) matched their previews. The sum of the reductions was **5,028,827,136 bytes**.

| Retained fixture | Repos | Linked trees | Tracked entries | Before | After |
| --- | ---: | ---: | ---: | ---: | ---: |
| Checkout storage | 21 | 242 | 25,511 | 3.457 GiB | 1.326 GiB |
| Scattered edits | 5 | 125 | 4,420 | 1.647 GiB | 0.079 GiB |
| Four-way storage | 14 | 56 | 40,670 | 1.478 GiB | 0.493 GiB |
| **Total** | **40** | **423** | **70,601** | **6.581 GiB** | **1.898 GiB** |

These are historical fixtures, not a random sample of development projects. We selected known fixture commits and linked checkouts with private extents in data files of at least 64 KiB. Each group used one primary as a read-only donor. We measured the union of non-inline extents for tracked files of at least 2 KiB in that group, including the primary. Totals sum those per-repository unions, not device free space.

For each group we ran `btree compact --pool` with the linked paths in sorted order, confirmed the preview again, then ran with `--apply`. A second preview found no additional matches. We compared HEAD, Git status, index bytes, content hashes, file identities, sizes, modes and modification times before and after. No user worktree was remapped. To repeat the method on a fresh, deterministic fixture, use [pool.py](pool.py).

## TypeScript checkouts

[Measured bytes and hashes](working.json) · [Fixture](working.py)

We built 80 generated modules and one entry point with TypeScript 6.0.3 on Linux Btrfs. Each checkout got **private copies** of the same 140 package files under `node_modules`. After the first build we changed one module and rebuilt with incremental compilation, declarations and source maps. Node ran both versions and printed 15,680 and 15,681. The final 81 source files, package and 244 build outputs matched byte for byte across all three checkouts.

| Checkout | Stored bytes | Reduction vs Git |
| --- | ---: | ---: |
| Git, detached | 31,092,970 | — |
| `btree add --linked` | 29,470,954 | 5.2% |
| `btree add --linked --zstd` | 7,911,891 | 74.6% |

One disk measurement per mode, not a timing test. Each `compsize 1.5 -xb` invocation counts the primary's source **and** one edited checkout together, so a shared extent counts once. Disk Usage includes inline data but excludes Git, directory metadata, the two root configuration files and external caches. This fixture isolates the effect of new writes. It doesn't run an installer or compare against hard-linked or reflinked package caches. Compression can cost CPU and reduce the opportunity to pool files later.

Use an uncompressed Btrfs parent, Node and a trusted local TypeScript 6.0.3 package directory without symlinks. Run the build unprivileged. Inspect the four paths before measuring; only `compsize` may need elevated privileges.

```sh
root=$(python3 -B bench/working.py ./bloodtrees --parent /path/on/btrfs \
  --typescript /path/to/typescript) || exit 1
for name in git linked zstd; do
  compsize -xb "$root/source/src" "$root/$name/src" "$root/$name/build" \
    "$root/$name/node_modules" > "$root/$name.txt" || exit 1
done
python3 -B bench/working.py --report "$root" > local-typescript.json
```

### Compress installed dependencies

[Measured bytes and hashes](dependencies.json) · [Fixture](dependencies.py) · [Scope and isolation tests](../tests/pack_dependencies.py)

<picture>
  <source media="(max-width: 600px)" srcset="../art/press/packages-tall.svg">
  <img src="../art/press/packages-wide.svg" alt="Same trees. Shorter shadows. Four private TypeScript 6.0.3 installs per policy on Linux Btrfs. Together the node_modules directories use 93.40 MiB as independent files, 23.57 MiB pooled, 7.01 MiB compressed, 5.33 MiB including small files and 5.06 MiB after also pooling.">
</picture>

Four worktrees each have their own install of TypeScript 6.0.3. How small can those **four `node_modules` directories together** get? Each row starts from a fresh set of private copies. All commands use `btree compact` with `--dependencies` and the four worktree paths.

| Policy | Stored bytes | MiB | Reduction vs private |
| --- | ---: | ---: | ---: |
| No changes | 97,937,704 | 93.40 | — |
| `--pool` | 24,713,512 | 23.57 | 74.8% |
| `--zstd` | 7,350,568 | 7.01 | 92.5% |
| `--zstd --small-files` | 5,593,384 | 5.33 | 94.3% |
| `--zstd --small-files`, then `--pool` | **5,310,760** | **5.06** | **94.6%** |

Compression found 188 eligible files including 141 duplicates. The final pool pass shared another 276 KiB of uncompressed blocks. Order matters: pooling first makes those blocks shared, so compression skips them. Each pass checked preview against apply and found no further changes on a repeat preview. In the final group compression took 442 ms and pooling took 52 ms. That's one observation each, not a timing comparison.

Each of the 20 local compilers built the same 80 modules and entry point. Every program printed `15680`. File paths and bytes in `src`, `node_modules` and `build` matched across all runs. The fixture checks package identities and modification times, HEAD, Git status and index bytes before and after. The [isolation test](../tests/pack_dependencies.py) also edits one duplicate and verifies its sibling stays unchanged.

`compsize -xb` counts each shared extent once and includes inline data. This measures **package files only**, not Git, sources, builds, metadata or a package manager's cache. The fixture writes private copies from a trusted local package without running an installer. Hard links and symlinks are excluded from compression. A package manager with a shared cache can start much smaller.

Use the same setup as above with `libzstd.so.1`. Run the fixture unprivileged on an uncompressed Btrfs parent. Inspect the paths before measuring. Only `compsize` may need elevated access.

```bash
root=$(python3 -B bench/dependencies.py ./bloodtrees --parent /path/on/btrfs \
  --typescript /path/to/typescript) || exit 1
for mode in plain pool zstd small both; do
  compsize -xb "$root/$mode-"{0..3}/node_modules > "$root/$mode.txt" || exit 1
done
python3 -B bench/dependencies.py --report "$root" > local-dependencies.json
```

### Browser bundles and source maps

[Stored bytes and output hashes](web.json) · [Offline Bun build](web.py) · [Scope and late-staging tests](../tests/web.py)

Each of four worktrees builds a six-page search index with Bun 1.4.2. Every checkout has a different edit to the first page. We measured only the four `dist/` directories together: 24 minified browser bundles and 24 external source maps. Every policy starts with four fresh worktrees and the same edits.

| `btree compact` policy | Stored bytes | KiB | Reduction |
| --- | ---: | ---: | ---: |
| No changes | 15,876,096 | 15,504 | — |
| `--pool --web` | 6,291,456 | 6,144 | 60.4% |
| `--zstd --web` | 1,179,648 | 1,152 | 92.6% |
| `--zstd --web --small-files` | **802,816** | **784** | **94.9%** |
| Same, then `--pool --web` | 802,816 | 784 | 94.9% |

The small-file pass covered all 48 outputs, including 30 duplicates. The final pool pass found nothing left. Before and after each policy, Node ran all 24 entry points and the script parsed every source map. Checks covered bytes, inode identities, modification times, Git status, HEAD and index bytes. Rebuilding the same worktree under another policy produced the same outputs. This generated index has repeated structure; don't extrapolate its compression ratio to arbitrary bundles.

**The preview is not the measurement.** Pooling reported 11,870,208 matching private bytes, but `compsize` measured 9,584,640 fewer bytes. The small-file compression estimate exceeded the measured reduction by 160 KiB. A partially referenced extent can still occupy storage. We measured all four directories in a single `compsize -xb` invocation per policy, counting shared storage once. Sources, Git and filesystem metadata are excluded.

`--web` covers ignored `.js`, `.mjs`, `.cjs`, `.css`, `.html`, `.json`, `.map`, `.svg`, `.wasm`, `.d.ts`, `.rsc`, `.xml` and `.txt` files under `dist`, `.svelte-kit`, `.next`, `.nuxt`, `.output`, `.vite` or `.astro` at any depth. `node_modules`, `target` and `build` have priority. A directory simply called `web` does not qualify. This pass does not follow symlinks or accept hard links, including pairs.

`space --include-ignored --web` adds a `web` row to the pooling survey. With `--zstd`, version 3 JSON separates `compression`, `web_compression` and `dependency_compression`. The last is `null` unless you add `--dependencies`. The combined estimate replaces each compressed group's pooling estimate; it never adds both. Without `--web`, version 1 and 2 reports are unchanged. Unlike `space`, a `compact` command with `--web` targets **only** web assets.

Run unprivileged on an uncompressed Linux Btrfs parent with Git, Bun, Node and `libzstd.so.1`. Inspect the retained directories first. Only `compsize` may need elevated access.

```bash
root=$(python3 -B bench/web.py ./bloodtrees --parent /path/on/btrfs) || exit 1
for mode in plain pool zstd small both; do
  compsize -xb "$root/$mode-"{0..3}/dist > "$root/$mode.txt" || exit 1
done
python3 -B bench/web.py --report "$root" > local-web.json
```

## Cargo builds

[Raw results](cargo.json) · [Offline fixture](cargo.py)

In four new linked checkouts, `btree run -- cargo build` and `btree run --lean-cargo -- cargo build` each compiled a small Rust library and a command-line report. Each checkout used its own Cargo target directory. We reversed the order in round two. Both rounds produced the same file extent counts.

| Managed Cargo targets on Linux Btrfs | Default | Lean |
| --- | ---: | ---: |
| Fresh build | 7,796 KiB | 648 KiB |
| No source changes | 7,796 KiB | 648 KiB |
| After editing the executable's source | 7,812 KiB | 648 KiB |
| Of which incremental caches | 2,100 KiB | 0 B |

Cargo and rustc 1.100.0, `--frozen -j 2`, no external crates. These are unions of non-inline file extents, not apparent sizes or peak disk use. The harness also checks `btree status` against logical bytes counted once per inode, runs the executable at every stage and verifies earlier binaries after the other builds. Times include launching `btree` and updating its output manifest. Two runs on this small project are not a compile-speed comparison.

The flag sets `CARGO_INCREMENTAL=0` and `CARGO_PROFILE_DEV_DEBUG=0` for the child. It doesn't disable debug assertions. If you want incremental rebuilds but don't need dev debug information, try `CARGO_PROFILE_DEV_DEBUG=0 btree run -- cargo build` in a POSIX shell. Existing outputs can stay on disk when switching settings. Start from new checkouts for a fair comparison.

### Compressed builds

[96 build timings and 32 disk measurements](compression.json) · [Fixture](compression.py) · [Chart](../art/builds.svg)

Both projects compile the same Rust library. The second parses JSON using serde and serde_json. Four new linked checkouts per project and setting each perform a first build, an unchanged rebuild and a rebuild after editing `main.rs`. Each setting goes first once. The harness runs the resulting program after every build and checks its output, the edit, incremental cache presence and compression inheritance. Cargo and rustc 1.100.0, `--frozen -j 3`.

| Project | Flags | Disk after edit | First | Unchanged | Edited |
| --- | --- | ---: | ---: | ---: | ---: |
| Local | Default | 7.62 MiB | 262 ms | 26 ms | 112 ms |
| Local | `--zstd` | 2.74 MiB | 271 ms | 28 ms | 120 ms |
| Local | `--lean-cargo` | 0.63 MiB | 212 ms | 26 ms | 102 ms |
| Local | Both | 0.25 MiB | 204 ms | 25 ms | 95 ms |
| With serde | Default | 80.08 MiB | 4,428 ms | 81 ms | 170 ms |
| With serde | `--zstd` | 24.45 MiB | 4,725 ms | 65 ms | 184 ms |
| With serde | `--lean-cargo` | 38.18 MiB | 4,366 ms | 58 ms | 181 ms |
| With serde | Both | 12.67 MiB | 4,625 ms | 72 ms | 181 ms |

Medians of four runs. `--zstd` alone kept the ordinary dev profile and used 69.5% less space with serde. The median first build cost 297 ms more and the edit cost 14 ms more. Timings include Bloodtrees startup and manifest updates, not flushing files or measuring them. Four samples on a shared host don't establish a general compile-speed difference.

After the edit, we sync the files and read **Disk Usage** from the `TOTAL` row of `compsize 1.5 -xb` on each build directory. This counts compressed extents at their stored size, includes inline data and counts a shared extent once within that directory. It excludes filesystem metadata, the source checkout, external Cargo caches and peak usage. These numbers aren't directly comparable to the non-inline extent counts above. `btree status` reports logical bytes, not compressed sizes.

Use a private Btrfs directory with compression off by default. Run the benchmark as an ordinary user. Only the separate `compsize` measurement may need elevated privileges. Inspect the named directories first and don't run it on untrusted or changing inputs.

```bash
root=$(python3 -B bench/compression.py ./bloodtrees --parent /path/on/btrfs) || exit 1
for name in {1,2,3,4}-{default,zstd,lean,both}; do
  dir="$root/source/.git/worktrees/$name/bloodtrees/build"
  sudo compsize -xb "$dir" > "$root/$name.txt" || exit 1
done
python3 -B bench/compression.py --report "$root" > local-builds.json
```

Repeat with `--serde` on the first command and a different report filename. That run requires serde 1.0.230, serde_json 1.0.157 and their dependencies in the local Cargo cache. Neither project downloads crates. The report step verifies that file names, identities, modification times and contents still match the completed builds.

## Compress existing builds

[Raw observations](pack.json) · [Cargo harness](pack.py) · [CLI](https://github.com/hffmnnj/bloodtrees/tree/92a6b64c0ccd8d3f4a82f36dd3191437461501d2) · [Compression tests](../tests/pack.py)

These four Git worktrees already contained their own `target/` directories. In each one we built the same offline Rust project with 11 locked packages, edited one file and rebuilt. We measured the same directory before and after `btree compact --zstd --apply` using `compsize -xb`. There was no build between measurements.

![The median Cargo target directory shrank from 80.08 to 28.63 MiB.](../art/packing.svg)

| Median of four trials | Result |
| --- | ---: |
| Preview estimate | 48.97 MiB less |
| Measured disk usage | 80.08 → 28.63 MiB |
| Measured reduction | 51.45 MiB (64.2%) |
| Preview / apply / repeat preview | 136 ms / 2.68 s / 17 ms |
| Peak single-process RSS during apply | 4,928 KiB |

All four previews reported 29 files. Each apply remapped 29 files and each repeat preview reported zero. All eight previews recorded zero Linux output blocks. After each step the harness ran the executable and checked the index and all 283 file names, hashes, inodes, modes, link counts, sizes, mtimes and ctimes. We also verified that the files had not acquired a compression property. `compsize` measures file data, not freed space or Btrfs metadata.

**How it works.** The preview compresses 128 KiB windows in memory at zstd level 1 and rounds each result up to 4 KiB. It looks for a reduction of at least one eighth overall and a benefit in at least half the file. Apply uses `FICLONE` into an unnamed file, then asks Btrfs to compress **only the clone** at level 9 when supported, otherwise the kernel default. It checks the resulting extents, reopens the original and asks the kernel to compare and remap runs of at most 16 MiB. There is no fallback that writes to the original. Kernel settings, extent boundaries and changing data can make the actual result differ from the estimate.

**A successful ioctl can leave a shared tail.** On a 5,764,698-byte Android build output the kernel compressed only the first 3.75 MiB of the anonymous clone. Seven more requests finished the remaining 1.75 MiB. Bloodtrees resumes only if the first shared block moves forward. It checks the whole clone again before using it. [The regression test](../tests/pack_suffix.py) limits real defrag calls to 256 KiB, verifies 37 short completions including a partial final block, and simulates a stalled kernel. In the stalled case, the command refuses to remap the original.

Run the following as a normal user with a C compiler, Cargo, `libzstd.so.1`, Btrfs and `compsize`. Only the disk measurements need elevated access on this host. Use the same `--serde` dependencies as the [compressed build test](compression.py), or omit that flag for a smaller local crate without dependencies.

```sh
root=$(python3 -B bench/pack.py ./bloodtrees --parent /path/on/btrfs --serde)
for tree in one two three four; do
  sudo compsize -xb "$root/$tree/target" > "$root/$tree-before.txt"
done
python3 -B bench/pack.py ./bloodtrees --apply "$root"
for tree in one two three four; do
  sudo compsize -xb "$root/$tree/target" > "$root/$tree-after.txt"
done
python3 -B bench/pack.py --report "$root" > local-pack.json
```

### Share compressed builds

[Four runs](pack-peers.json) · [Harness](pack.py) · [Compression only](https://github.com/hffmnnj/bloodtrees/tree/3ea545b9a1865c5441c9a439a44d9b3339a90fcb) · [Compression with sharing](https://github.com/hffmnnj/bloodtrees/tree/1b9ce928e7687b6a5995f95f39ec12a679807c40) · [Isolation test](../tests/pack_peers.py)

![The same workload used 320.32 MiB before, 114.51 MiB with compression alone, and 75.01 MiB with compression and sharing.](../art/peers.svg)

Each run uses four fresh linked checkouts of the project above. We pass all four `target/` directories to **one** `compsize -xb` invocation before compaction and one afterward. Summing four separate reports would count shared extents more than once. Each run checks all 1,132 files, Git indexes, edits and executable results after preview, apply and repeat preview.

| Mean of two runs per version | Compression only | Compression + sharing |
| --- | ---: | ---: |
| Before | 320.32 MiB | 320.32 MiB |
| After | 114.51 MiB | **75.01 MiB** |
| Estimated reduction | 195.89 MiB | 241.25 MiB |
| Measured reduction | 64.3% | **76.6%** |
| Preview | 290 ms | 188 ms |
| Apply | 8.25 s | 3.08 s |
| Apply peak RSS | 5,032 KiB | 6,886 KiB |
| Apply output blocks | 581,632 | 266,720 |

Order: new, previous, previous, new. Both new runs reused **54 of 116 files**, or 160,456,374 logical bytes. All repeat previews returned zero; all previews wrote zero output blocks. The new version used more peak memory. These timings are from a shared machine doing other work and varied widely: 2.56–3.60 s for the new apply, 7.10–9.41 s for the previous one. Output blocks are Linux process accounting, not physical disk usage.

Size and fingerprint only select candidates. Before counting an exact match, Bloodtrees compares the entire file. During apply, only successfully compressed files can supply blocks. The kernel compares again before each remap. Different repositories, `target/` and `build/` have separate sets of donors. A later write remains private to its checkout. In JSON, `reused_bytes` is the logical size of duplicates, **already included** in `input_bytes`. Neither field measures the extra savings over compression alone.

The CLI now also checks previously packed files. A single pass collects plans for the named trees. It reads the contents of a compressed donor only if a private candidate in the same scope, on the same device, has a matching size. Existing compressed files are read-only sources, not targets. Before applying, Bloodtrees rechecks Git registrations and eligibility. Stop other writers first: these checks are not locks.

The [cross-run test](../tests/pack_rebuild.py) puts new files first, includes same-size decoys with long common prefixes and checks privately compressed and already-shared sources. It covers a first match, a last match, no match, and a mix of previously compressed and new copies. It also stages a donor, a recipient and an unrelated later output in separate runs. Each staged change stops the pass before the first remap. The [short-response test](../tests/pack_suffix.py) simulates a kernel declining the first donor: the next identical file is evaluated separately and can still supply the third.

Replay one run in Bash with the same prerequisites as above. Use `--together` only at creation. To compare versions, repeat with each executable and a fresh fixture.

```bash
root=$(python3 -B bench/pack.py ./bloodtrees --parent /path/on/btrfs --serde --together) || exit 1
targets=("$root"/{one,two,three,four}/target)
sudo compsize -xb "${targets[@]}" > "$root/combined-before.txt"
python3 -B bench/pack.py ./bloodtrees --apply "$root" || exit 1
sudo compsize -xb "${targets[@]}" > "$root/combined-after.txt"
python3 -B bench/pack.py --report "$root" > local-combined.json
```

### One build at a time

[Raw observations](pack-rolling.json) · [Previous CLI](https://github.com/hffmnnj/bloodtrees/tree/b8c305b8ff1616b3ab404243fb7ae3da5ad95407) · [Cross-run sharing](https://github.com/hffmnnj/bloodtrees/tree/2ba6483e218b975aed60d37f412f02ca64ef9cf0)

![Each later build reused 18 of its 29 files. Storage fell from 114.51 to 75.01 MiB.](../art/rolling.svg)

The same four Cargo worktrees now enter **four separate passes**. The first names checkout A. The next names B, A. Then C, B, A. Finally D, C, B, A. This puts the new checkout before every older donor. Both versions start with 320.32 MiB. The earlier version shares only within a single invocation, so it compresses the duplicates again. The new version reuses **54 files** and stores **34.5% less**.

| Mean of two runs per version | Previous | Cross-run sharing |
| --- | ---: | ---: |
| Final disk usage, all four trees | 114.51 MiB | **75.01 MiB** |
| Output blocks during apply | 580,032 | **267,760** |
| Peak single-process RSS during apply | 7,160 KiB | 7,054 KiB |
| Four previews, total | **586 ms** | 1,041 ms |
| Four applies, total | 5.44 s | 5.17 s |

Order: previous, new, new, previous. All runs used the same Git revision and Cargo lockfile. Each retained 1,132 outputs with unchanged fingerprints, Git edits and executable results. All 16 repeat previews found zero remaining files to compress. Comparing with older compressed files took more preview time. Apply times were noisy: 3.49–6.85 s for the new version and 4.98–5.90 s for the previous one. The disk result was consistent; don't infer an apply speedup.

Replay the [combined measurement](#share-compressed-builds) above, replacing `--together` with `--rolling` on the `--parent` command. Keep the single combined `compsize` measurements.

### Previewing the next build

[64 timed previews and four applies](pack-rebuild.json) · [Harness](pack.py) · [Baseline CLI](https://github.com/hffmnnj/bloodtrees/tree/684e762ab83e2de88133aea6079e4ff2c5464848)

How much does it cost to look back through old builds? We repeated the rolling experiment, running both versions on **the same files** before each apply. The new scanner produced the same plan in all 32 pairs. With three older builds it took **57.8 ms instead of 132.4 ms**, reading **66% fewer bytes** through system calls.

| Already packed | Median preview, previous → new | Bytes read, previous → new | Median peak RSS, previous → new |
| ---: | ---: | ---: | ---: |
| 0 | 70.5 → 68.8 ms | 70.6 → 70.6 MiB | 5,848 → 5,932 KiB |
| 1 | 101.2 → 41.7 ms | 242.9 → 122.4 MiB | 6,052 → 5,994 KiB |
| 2 | 117.4 → 50.0 ms | 297.0 → 122.6 MiB | 6,050 → 5,926 KiB |
| 3 | 132.4 → 57.8 ms | 361.9 → 123.2 MiB | 6,004 → 5,926 KiB |

The first build needs independent compression estimates. Later builds can skip that work for exact matches. For a single possible destination of a given size, the scanner compares both ends first, checks the entire middle on a match, then stops looking for another source. With multiple destinations it uses fingerprints to avoid an all-pairs search. Exact matches still require a byte comparison. The kernel verifies each range again on apply.

Each cell uses eight fresh processes per version, alternating order. Summing the four medians gives **421.5 → 218.3 ms**. Peak RSS is the largest single process, not a sum. A separate untimed pass per version reads Linux's `/proc/<pid>/io` counters before reaping the process. `rchar` includes cached reads and waited-for children, not just storage device traffic. All timed previews recorded zero output blocks.

Only the new version applied changes. The four applies took 12.80 s in total on a busy host. This test does **not** establish a write speedup. Combined `compsize` disk usage fell from 335,880,223 to 78,647,327 bytes (**76.6%**), with 54 duplicate outputs reused. All 1,132 file fingerprints, Git edits, indexes and executable checks passed. Repeat previews found no remaining work.

To reproduce, prepare the same `--serde --rolling` fixture and capture the combined before/after measurements as [above](#one-build-at-a-time). Use this in place of the apply step, with a baseline executable that supports cross-run sharing:

```sh
python3 -B bench/pack.py ./bloodtrees --apply "$root" --compare-preview /path/to/previous/btree
```

### Cargo hard-link pairs

[Raw measurements](pack-links.json) · [Reproduction script](pack_links.py) · [Ownership checks](../tests/pack_links.py) · [Mount change test](../tests/pack_mount.py)

Cargo can give one executable two names, for example `target/debug/extent-report` and a path under `target/debug/build/`. The standard pass skips hard links. **`--link-pairs` treats two eligible names as one file**, preserving the link rather than copying, replacing or removing either name.

We used the same four Cargo checkouts and the same 1,132 output paths for every step, with no rebuild between measurements. One `compsize -xb` invocation covered all four `target/` directories at each step.

| Step | Stored bytes | MiB |
| --- | ---: | ---: |
| After a source edit and rebuild | 335,879,927 | 320.32 |
| Standard `compact --zstd` | 78,647,031 | 75.00 |
| Also include `--link-pairs` | **54,791,927** | **52.25** |

The extra pass compressed eight files with 16 names, one executable and one library per checkout. It saved another **30.3%** after standard compression, or **83.7%** from the original size. It estimated 22,446,080 bytes and the measured reduction was 23,855,104 bytes. There were no new matches between checkouts: the additional saving came from compression alone. The script verified contents, inode IDs, link counts, permissions, timestamps, Git indexes and status, and ran all four executables after each step. Default and repeat previews both found zero remaining files to process.

Both names must be ignored, untracked and in the same `target/` or `build/` scope in one named, registered worktree. A third link, one external name, a staged name or a link across scopes disqualifies the pair. The scanner checks the checkout mount, rejects symlink traversal, and reopens both names before remapping. A change during remapping can still leave completed ranges shared. **Stop all writers before `--apply`.** Writes through either name will still change both names of that inode.

The mount test changes the mount ID reported for both names after staging the compressed clone. It checks that no remap request reaches the kernel, repeats with the ID missing and then runs an unmodified control. It does not require mount privileges.

Run the [combined measurement](#share-compressed-builds) first. Keep its `root` and `targets` variables, along with the original `combined-before.txt` and `combined-after.txt`. Then:

```bash
python3 -B bench/pack_links.py ./bloodtrees --apply "$root" || exit 1
sudo compsize -xb "${targets[@]}" > "$root/combined-links.txt"
python3 -B bench/pack_links.py --report "$root" > local-links.json
```

### Share compressed segments

[Raw measurements](segments.json) · [Reproduction script](pack_links.py) · [Scope and identity tests](../tests/segments.py) · [Merged extents and staging](../tests/segment_edges.py)

Two builds can differ by a version stamp but still contain megabytes of identical code. `compact --segments` finds matches inside already compressed `target/` and `build/` files. It works on existing outputs and doesn't require a special build command.

We made four new worktrees, built and edited the same Rust project, and kept all four builds in place for the following measurements. A single `compsize -xb` invocation covered all four `target/` directories at each step. These are stored file bytes, not logical file sizes, filesystem metadata or free space.

| Step | Stored bytes | MiB |
| --- | ---: | ---: |
| After the rebuild | 335,879,187 | 320.32 |
| Compress and share whole files | 78,650,387 | 75.01 |
| Also include complete hard-link pairs | 54,795,283 | 52.26 |
| Share matching compressed segments | **38,079,507** | **36.32** |

The last step saved **16,715,776 bytes**, another **30.5%**. The total reduction was **88.7%**. All 1,132 output paths retained their contents, inode IDs, link counts, permissions, modification and change times. The harness also checked the index and source edits and ran each executable after each step.

With hard links excluded, the preview found 396 segments in 25 destination files. `--link-pairs` raised that to **443 segments in 29 files**. Preview and apply agreed. The repeat preview found zero more matches. The three previews wrote zero output blocks. In this run the opt-in preview took 84 ms and the apply took 155 ms with a peak single-process RSS of 4,984 KiB.

**What the counters mean.** `segments` counts aligned 128 KiB units. `matched_bytes` is their logical length. Here that was 58,064,896 bytes, not the 16,715,776 bytes saved on disk. `files` counts destinations with at least one match. The CLI never adds this figure to a `space` estimate. Compression, snapshots, existing sharing and other references can all affect actual savings.

**What qualifies.** Each comparison stays on one device, in one repository and within one scope. By default, only whole compressed units at equal offsets in distinct files qualify. Already shared units have priority as sources, even in a later argument. The scanner fingerprints the contents, compares candidate ranges in full and asks the kernel to compare again under lock. It checks file identity, names, mount IDs, Git classification and index changes. Stop all writers before applying: these checks aren't locks. Completed requests can remain shared after interruption. A repeated pass skips shared units.

To reproduce, run the [pair benchmark](#cargo-hard-link-pairs) through the `combined-links.txt` measurement. Keep `root`, `targets` and the measurements. The reference run used [c89e355](https://github.com/hffmnnj/bloodtrees/tree/c89e35522306781a739f2785ed79d96a4e6ec788) for the two earlier passes. A current build can run all three.

```bash
python3 -B bench/pack_links.py ./bloodtrees --segments --apply "$root" || exit 1
sudo compsize -xb "${targets[@]}" > "$root/combined-segments.txt"
python3 -B bench/pack_links.py --segments --report "$root" > local-segments.json
```

### Shifted archive sections

[Raw measurements](shifted.json) · [Archive generator and checks](shifted.py) · [Shifted range tests](../tests/segment_shift.py)

Adding an entry near the beginning of an archive can move every subsequent file. `compact --segments --shifted` looks for identical 128 KiB units at different aligned positions in **distinct files**. It checks both offsets and asks Btrfs to compare the bytes again. The flag includes ordinary same-offset matches, so you can run it directly after compression.

| Four tar archives, one per checkout | Stored bytes | MiB |
| --- | ---: | ---: |
| Original | 76,836,864 | 73.28 |
| `--zstd` | 12,017,664 | 11.46 |
| `--segments` | 11,034,624 | 10.52 |
| `--segments --shifted` | **3,170,304** | **3.02** |

The last pass shared **48 MiB of logical content** and saved **7.50 MiB of stored file data** (71.3% of what remained). It took 94 ms to apply in this run. Each preview matched the applied counts, wrote zero output blocks and found nothing more on repeat. The harness checked the Git index, status, archive hashes, file identities, link counts, modes and timestamps.

This is a deliberately favorable test of alignment, not a typical build forecast. Each uncompressed tar has a 2 MiB common prefix, one to four unique 128 KiB members and the same 16 MiB body. Each member includes its 512-byte header. The final pass matched 384 moved units after the aligned pass matched 48. A one-byte insertion would break that alignment. The filesystem compresses the archives, not the tar writer.

Run as a normal user on Linux Btrfs. Only the read-only `compsize` measurements need elevated access. Each invocation covers all four files together so that shared extents count once.

```bash
root=$(python3 -B bench/shifted.py ./bloodtrees --parent /path/on/btrfs) || exit 1
files=("$root"/{one,two,three,four}/build/package.tar)
sudo compsize -xb "${files[@]}" > "$root/original.txt" || exit 1
for stage in compressed aligned shifted; do
  python3 -B bench/shifted.py ./bloodtrees --apply "$root" --stage "$stage" || exit 1
  sudo compsize -xb "${files[@]}" > "$root/$stage.txt" || exit 1
done
python3 -B bench/shifted.py --report "$root" > local-shifted.json
```

### Smaller build outputs

[Raw measurements](small-files.json) · [Reproduction script](pack_links.py) · [Size, scope and alias tests](../tests/pack_small.py) · [Donor rechecks](../tests/pack_rebuild.py)

**320.33 → 30.95 MiB, or 90.3% less stored file data.** We ran the full sequence again on four fresh Cargo debug builds. These are cumulative measurements on one set of outputs. Don't combine them with the separate segment benchmark above. At each step one `compsize -xb` call covered all four `target/` directories, counting shared data once.

| After each step | Stored bytes | MiB |
| --- | ---: | ---: |
| Build, edit and rebuild | 335,887,379 | 320.33 |
| Compress and share whole files | 78,650,387 | 75.01 |
| Include hard-link pairs | 54,795,283 | 52.26 |
| Share compressed segments | 37,620,755 | 35.88 |
| Include smaller outputs | **32,455,699** | **30.95** |

The last step saved **5,165,056 bytes** (13.7% of what remained). Its estimate was 5,029,888 bytes. The default scan found nothing left to compress. Adding `--small-files` found 332 files, including nine that could reuse another output. Preview and apply agreed. The next preview found zero. The harness rechecked all 1,132 output names, file contents, identities, link counts, modes, modification and change times, Git indexes, source status and executable output.

**Tradeoff:** the additional preview took 194 ms and applying it took 2.66 seconds on this host. Each candidate has to be opened and checked even if it won't compress. The default minimum stays at 128 KiB. `--small-files` lowers it to 4,097 bytes for `compact --zstd` and `space --include-ignored --zstd`. Files occupying a single 4 KiB sector can't give back a whole sector. The flag doesn't affect pooling or `--segments`.

For the chart, we used [e2a139b](https://github.com/hffmnnj/bloodtrees/tree/e2a139bdbdeff770ab0633a40e35add17d0d1e9e) through the segment pass and a build of the small-file change for the final pass. Both binary digests are in the raw data. To reproduce with a current binary, continue from the [segment benchmark](#share-compressed-segments), retaining `root`, `targets` and the earlier measurements:

```bash
python3 -B bench/pack_links.py ./bloodtrees --small-files --apply "$root" || exit 1
sudo compsize -xb "${targets[@]}" > "$root/combined-small.txt"
python3 -B bench/pack_links.py --small-files --report "$root" > local-small.json
```

### Compression preview cost

[48 samples](pack-scan.json) · [Harness](pack_scan.py)

For a fresh tree, Bloodtrees now loads `libzstd.so.1` once instead of opening and closing it per file. Each row compares eight new processes per version, alternating order on the same private files. The version pair is the same as in the rolling test. These are preview times only, not checkout or compression times.

| Inputs, each 128 KiB | Median, previous → new | Median peak RSS, previous → new |
| --- | ---: | ---: |
| 1,024 distinct compressible outputs | 91.8 → **49.4 ms** | 6,214 → **5,136 KiB** |
| 1,024 files with 32 unique contents | 211.1 → **156.4 ms** | 6,088 → **5,262 KiB** |
| 256 incompressible files | 36.3 → **23.3 ms** | 5,970 → **5,454 KiB** |

Each compressible file repeats a deterministic 4 KiB block. Both versions reported identical candidates, estimates and reuse counts, including 992 duplicates in the second case and no planned remaps in the third. Each preview wrote zero output blocks. The test compares file content, identity, timestamps and the extent union before and after. RSS is the maximum for a single process, not the sum across a process tree.

```sh
python3 -B bench/pack_scan.py ./bloodtrees --baseline /path/to/previous/btree --parent /path/on/btrfs > local-scan.json
```

### Previewing many small outputs

[96 measurements](survey.json) · [Harness](survey.py) · [Batch boundaries, compressed donors and actual remaps](../tests/pack_rebuild.py)

Four linked worktrees, 2,048 ignored files each. Each cell compares [e99f2ed](https://github.com/hffmnnj/bloodtrees/tree/e99f2ed1c5dbe9c65610e613a55b30c0e591ad09) with the new scanner. `compact` previews compression alone. `space` also compares block sharing, checks tracked files and includes dependencies, build outputs, local hard-link pairs and static web assets. Both include small files.

| 8,192 files | Reused | `compact` ms | `space` ms | `compact` peak KiB | `space` peak KiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Every fourth output varies by checkout | 4,608 | 371 → **248** | 672 → **541** | 9,450 → 8,968 | 10,800 → 10,750 |
| 16 distinct contents | 8,176 | 523 → **317** | 813 → **602** | 8,910 → 9,064 | 9,816 → 9,760 |
| Every size different | 0 | 169 → **156** | 258 → **165** | 14,014 → 9,310 | 17,396 → 11,528 |
| Already shared dependencies | 0 | 137 → **129** | 226 → **216** | 6,226 → 6,256 | 7,592 → 7,594 |

The two versions produced byte-identical JSON in all eight comparisons. All 96 previews wrote zero output blocks. Each median covers six fresh processes per tool, alternating order, with no cache flushes. Peak RSS is for the largest single process. File identities, hashes, timestamps, Git status, registrations, index bytes and extent unions matched before and after.

The third input spans 8,192–16,383 bytes. All other files are 12 KiB. Each repeats a deterministic 1 KiB block. The dependency control starts with three reflink copies of each original, so all 96 MiB of apparent data already occupy 24 MiB and neither command proposes compression.

The scanner reads metadata in groups, defers reads of unmatched sizes in the pool and drops a compression donor after its final possible use. Previews compare duplicates with up to four workers. This costs CPU on repeated files: for 16 distinct contents, `compact` CPU time rose from 801 to 989 ms while elapsed time fell 39.5%. With unique sizes, `space` used 37.3% less CPU. Applying a plan still rechecks Git membership and the files before remapping.

```sh
python3 -B bench/survey.py ./bloodtrees --parent /path/on/btrfs \
  --baseline /path/to/e99f2ed/bloodtrees > local-survey.json
```

## Unchanged builds and cleanup

[36 no-op commands and 36 cleanups](manifest.json) · [Harness](manifest.py) · [Previous build](https://github.com/hffmnnj/bloodtrees/tree/d454f1c71c39f12a8e3e9d388c2217d20faf5e2b) · [Guarded build](https://github.com/hffmnnj/bloodtrees/tree/f0653a73335e34ed86886207c1b8960b4f43d488)

Each pair of columns shows the previous build → the guarded build. These are medians from six runs per tool on Linux Btrfs. The first tool alternates each round.

| Managed files | No-op ms | No-op peak KiB | No-op output blocks | Cleanup ms |
| ---: | ---: | ---: | ---: | ---: |
| 64 | 34 → 6 | 4,066 → 4,038 | 256 → 0 | 37 → 17 |
| 4,096 | 51 → 44 | 7,764 → 7,288 | 1,176 → 0 | 193 → 663 |
| 16,384 | 180 → 164 | 22,292 → 19,540 | 3,960 → 0 | 794 → 2,852 |

The previous CLI generates eight-byte files under nested directories in a fresh repository for each run. We add one unmanaged file, then time `btree run -- /usr/bin/true`. This measures bookkeeping, not a compiler. The new build kept the same manifest inode, timestamps and bytes in all 18 runs. The previous build replaced the manifest every time. A 16,384-file manifest here was 1,835,009 bytes.

We count Linux `wait4` output blocks and maximum single-process RSS, not physical device writes or total memory across processes. Even an unchanged build still scans the directory before and after the command. Outside the timer we check the file stamps, contents, manifest and cleanup preview. We then time only `btree clean --apply` and verify the unmanaged file survived.

**Cleanup cost more on the larger fixtures.** The new POSIX path checks each entry through directory descriptors, watches for writes, moves the file without clobbering an occupied name, then rechecks the file and parent before removal. [Linux handoff tests](../tests/cleanup.py) replace files and directories between those steps, interrupt cleanup and exercise a retry. Run `python3 -B tests/cleanup.py ./bloodtrees` on Linux with a C compiler. The [journey tests](../tests/journey.py) also exercise build locks, hard links and changes to the manifest.

## Create → inspect → edit → restore → remove

[Latest measurements](lifecycle.json) · [Harness](race.py) · [GIF](../art/lifecycle.gif) · [Animation source](../art/race.d)

The README now replays [e89582a](https://github.com/hffmnnj/bloodtrees/tree/e89582aa25a1362ac3f7101744870b47443e497a), Linux binary `a1c690a157f4…`. The [earlier GIF](../art/race.gif), [standalone race file](race.json), four-way storage matrix in [space.json](space.json), paired storage test and scattered edits test used [283b548](https://github.com/hffmnnj/bloodtrees/tree/283b548d0194a5acc7f67ba0d35f9718a34f3618). The separate [pool fixture](pool.json) retains its original build hash.

The [streaming build](https://github.com/hffmnnj/bloodtrees/tree/1334019d95056da3e046658ad8d701b2d9c51dc6/bench) won six comparisons and 39 of 60 rounds. [Two earlier passes](https://github.com/hffmnnj/bloodtrees/tree/f05736f43569100060c4667da182828755393c2e/bench) recorded seven wins apiece. These runs share a host, not identical background load. Do not interpret a change in leaderboard totals as a controlled speedup between releases.

All three tools create a full, detached, registered worktree at the same HEAD. The six rounds use every permutation of execution order. Git, git twig and btree each run six cycles. The commands are:

| Tool | Create | Retire clean checkout |
| --- | --- | --- |
| Git | `git worktree add --detach PATH HEAD` | `git worktree remove PATH` |
| git twig | `git twig new --detach PATH HEAD` | `git twig remove PATH` |
| btree | `btree add PATH HEAD --linked` | `btree wt remove PATH` |

A diagnostic with `TWIG_TRACE=1` in the isolated fixture confirmed native Linux reflink mode, 97 verified clones and zero Git-written paths. Avoid `-q` on `git twig new`: that option selects its stock Git fallback.

The reported total sums creation, first `git status --porcelain`, the same 16 in-place edits, restoring those bytes and removing the clean checkout. The first status includes filling Git's stat cache when needed. Edit and restore are buffered writes, not durability measurements. Validation is outside the timers: it checks hashes, source isolation, registry ownership and cleanliness before removal and verifies the directory and registration are gone. Git always performs removal; no force flags. Times in the replay concatenate the measured phases in order, omitting the validation gaps. Compare the totals, not sums of column medians.

## Ten lifecycle comparisons

[All 180 cycles and 16 storage checks](lifecycle.json) · [Animated replay](../art/lifecycle.gif) · [Reproduction commands](#reproduce-the-measurements)

Each row totals six complete cycles per tool in milliseconds. The last column counts rounds in which btree finished ahead of both other tools. Stock Git ran in every row. We tested git twig and four-worker Git in separate races, each with its own fresh source.

| Profile | Stock Git | git twig | Git, 4 workers | btree | Rounds won |
| --- | ---: | ---: | ---: | ---: | ---: |
| Large | 3,069 | 3,675 | | **1,762** | 6/6 |
| Small | 714 | 1,228 | | **590** | 6/6 |
| Medium | 445 | 866 | | **372** | 6/6 |
| Mixed | 1,094 | 1,746 | | **855** | 6/6 |
| Large, tuned | 2,997 | | **2,056** | 2,757 | 3/6 |
| Small, tuned | 720 | | **588** | 591 | 1/6 |
| Medium, tuned | 469 | | 381 | **359** | 4/6 |
| Mixed, tuned | 1,066 | | 953 | **904** | 3/6 |
| Medium, btree forced to copy | 446 | 879 | | **404** | 5/6 |
| Medium, tmpfs | 393 | 571 | | **370** | 6/6 |

**8 of 10 totals, 46 of 60 rounds.** Each tool in the 64 MiB race created and retired six real checkouts and edited and restored 96 files. The 180 timed checkouts across all ten races account for **2,880 edits and restores**. Removal ran only after checking every file and the Git registration. The harness confirmed that each path and registration disappeared.

**Why publish both large-file times?** The first btree creation took 50 ms in the race with git twig and 817 ms in the tuned race. The latter retained all six starts, including that outlier. A [separate trace](#where-did-the-554-ms-creation-spike-come-from) showed that reflinking freshly written data can block on writeback, but these timings alone don't establish the cause of this spike. On small files, tuned Git finished 3.284 ms ahead over all six cycles.

We reran [the four-way storage test](#why-test-tuned-git-on-every-profile) outside the clock. All 16 observations matched the earlier measurements: after the 16 edits on the large fixture, btree and git twig each used **64 KiB** of exclusive non-inline working data versus **64 MiB** for both Git configurations. For the small fixture this counter reports zero because the data fits in Btrfs metadata. The timing wins there are not storage wins.

## Two complete runs

![Time saved versus the fastest rival. The grouped build won eight comparisons. The pipelined build won seven.](../art/repeat.svg)

The [previous run](confirmation.json) used [bc3932a](https://github.com/hffmnnj/bloodtrees/tree/bc3932a05382941d6ff50655cf5f3483e577b7d0), binary `b86a2aed99ba…`. We repeated all ten comparisons and four storage profiles with early private cloning on the same host, using the same fixture commits, tools, execution orders and edit plans. The GIF replays the latest large-file race against Git and git twig.

| Six cycles, milliseconds | Grouped btree | Best rival then | Pipelined btree | Best rival now |
| --- | ---: | ---: | ---: | ---: |
| [Large](race.json) | **1,833** | 3,311 | **2,397** | 3,299 |
| [Small](small.json) | **588** | 679 | **572** | 709 |
| [Medium](medium.json) | **392** | 439 | **390** | 438 |
| [Mixed](mixed.json) | **948** | 1,066 | **1,069** | 1,270 |
| [Tuned, large](parallel.json) | **2,439** | 2,760 | 3,552 | **2,145** |
| [Tuned, small](parallel-small.json) | **578** | 587 | 576 | **575** |
| [Tuned, medium](parallel-medium.json) | 464 | **365** | 583 | **411** |
| [Tuned, mixed](parallel-mixed.json) | 1,104 | **1,083** | **1,201** | 1,280 |
| [Forced copy](medium-copy.json) | **408** | 439 | **433** | 460 |
| [tmpfs](tmpfs.json) | **372** | 385 | **348** | 392 |

btree won **8 of 10 totals with grouped lookups and 7 of 10 with pipelining**, taking 44 and 41 of 60 individual rounds respectively. The pipelined build won 31 of 36 rounds against stock Git and git twig, and 10 of 24 in the tuned tests. All 16 storage observations matched, before and after edits.

In the tuned tests of `283b548`, the first btree add took **1,287 ms on large files, 155 ms on medium and 122 ms on mixed**. On small files it won four rounds but lost the total by 1.36 ms. All samples count. Only the two Btrfs medium races without forced copies qualified for early cloning. The large fixture used the ordinary streaming path.

## Finding the bottleneck

### Checking out Bloodtrees itself

[54 checkouts](project.json) · [Harness](stream.py) · [Attribute and edit tests](../tests/lf.py)

Bloodtrees sets LF line endings for source files in `.gitattributes`. Even with those rules, the files on disk can often share every block. But Git still has to check that cleaning a file would give back the committed bytes.

In a trace of the 205-path checkout, `git diff` spent about 18 ms comparing files and another 19 ms refreshing the index. Simply disabling that refresh made Git reject a clean checkout. The new path uses `git status` without optional writes, plus a separate check that the index matches the commit. A complete, bounded selection can split the working-file check across Git processes.

| Revision | Previous ready | btree ready | Git ready | Peak KiB, previous → btree | Private KiB, Git → btree |
| --- | ---: | ---: | ---: | ---: | ---: |
| `ab0e091` · 205 paths | 95.82 ms | 66.76 ms | **43.72 ms** | 10,234 → 6,214 | 4,912 → 0 |
| `7045a61` · 199 paths | 112.61 ms | 76.37 ms | **42.05 ms** | 12,470 → 6,180 | 4,836 → 348 |
| `65df88c` · 186 paths | 114.17 ms | 76.99 ms | **41.49 ms** | 16,868 → 6,368 | 4,576 → 532 |

Ready is creation plus first status, median of six fresh processes per tool in all six orders. Four-worker Git won all three medians. Peak is the largest process during creation, including Git children, not their sum. Both btree builds had the same exclusive non-inline working-file data in every run. We verified all working-file hashes against Git checkouts of the requested revisions, checked detached HEADs, registrations and distinct inodes, and rechecked the source. The fixture uses a local transport clone at `ab0e091` and passes full commit IDs. No private repositories or live worktrees are needed.

The fast path requires a bounded, complete attribute listing. On Linux Btrfs it accepts `text`, `-text`, `text=auto`, `eol=lf` and the `linguist-generated` and `linguist-vendored` labels with automatic conversion off. It compares the rules again after publication and after Git verification. Filters, custom encodings, CRLF conversion and unknown attributes stay on the general path. In the separate LF test, 72 files each gained a 4 KiB header. Checking out the old version added **0 B** to the measured extent union, down from **2,359,296 B**. A same-length edit with its timestamp restored, a failing Git check and late attribute changes all prevented a success record.

```sh
# Run in a clone with full history. Build 1d087c4 separately as the baseline.
python3 -B bench/stream.py ./bloodtrees --parent /path/on/btrfs \
  --baseline "$prior/bloodtrees" --project --retire > local-project.json
```

### Keeping verified files when the source is dirty

[144 samples](linked.json) · [Benchmark](linked.py) · [Early hashing and failure tests](../tests/pipeline.py) · [Boundary and repair tests](../tests/wide.py)

One local edit used to send an entire early batch back through checkout. Now `btree` keeps the copies Git verified and repairs only the mismatches. With a 4 KiB edit in a 32 KiB file, median time through the first `git status` fell from **114.44 to 34.07 ms**. The checkout needed 4 KiB of exclusive file data in both versions. Four-worker Git was nearly as fast at 34.59 ms and needed 4 MiB.

| Source | Paths | Previous, ms | btree, ms | Git, ms | Private KiB, btree / Git |
| --- | ---: | ---: | ---: | ---: | ---: |
| Clean | 161 | 33.823 | 32.665 | 36.358 | 0 / 4,096 |
| One dirty 32 KiB file | 161 | 114.438 | 34.072 | 34.589 | 4 / 4,096 |
| One dirty 1 MiB file | 165 | 89.276 | 65.117 | 60.880 | 4 / 8,192 |
| Deep directories | 545 | 77.674 | 51.172 | 45.692 | 0 / 4,096 |
| Deep, new branch | 545 | 87.475 | 51.874 | 53.133 | 0 / 4,096 |
| Mostly inline | 545 | 65.102 | 60.564 | 46.386 | 0 / 4,096 |
| Many 4 KiB files | 1,569 | 181.956 | 125.455 | 81.038 | 0 / 6,144 |
| 64 MiB | 97 | 318.634 | 373.305 | 319.395 | 0 / 65,536 |

The new build beat [the previous one](https://github.com/hffmnnj/bloodtrees/tree/e2a139bdbdeff770ab0633a40e35add17d0d1e9e) on seven of eight medians. **Git won five.** The larger files were slower this time. Bloodtrees took 282–391 ms on that fixture. A 408 ms inline run also stays in the data. These are six samples per tool on a busy host, not a claim that a narrow lead will hold elsewhere.

Each fixture uses the same settled source for all six orders of the three commands. Git uses four checkout workers and a parallel threshold of 16. The clock includes creation and the first status. The script then checks tracked paths, hashes, inode isolation, Git registration, branch and source edits. It times Git removal separately. `cycle_ms` is the sum of timed phases, excluding checks and measurement. `maxrss_kib` is the largest single process during creation, not the sum. For the dirty 32 KiB case the median fell from 6,120 to 5,866 KiB. CPU time across processes fell from 218 ms to 81 ms; Git used 39 ms.

The storage column measures exclusive Btrfs working-file data in the first round, outside the timer. Both Bloodtrees builds used the same amount. It excludes Git administration, filesystem metadata and inline data. A zero does **not** mean a free checkout.

```bash
# Use a separate build of e2a139b as the baseline. Linux Btrfs, Git, btrfs-progs and a C compiler.
python3 -B bench/linked.py ./bloodtrees --baseline /path/to/previous-btree \
  --parent /path/on/btrfs > local-linked.json
```

At the time of this measurement the early path took linked `HEAD` checkouts with or without `--branch`. It required a 4–80 KiB primary index, 64–768 regular files, 1–128 MiB of data and a 64 KiB path budget. [Smaller checkouts now qualify too](#small-linked-checkouts).

Git still lists the pinned tree independently. All paths, modes and object IDs must agree before a prediction is usable. If the tree is stale or needs conversion, Bloodtrees discards its private candidates and falls back. A dirty file either gets a verified patch from a Git blob or gets written from the new index. A branch switch fails even if the new branch points at the right commit. This is not a transaction: a late change can leave a checkout for inspection.

### Small linked checkouts

[252 checkouts](launch.json) · [Benchmark](linked.py) · [Revision and fallback tests](../tests/launch.py) · [Previous build](https://github.com/hffmnnj/bloodtrees/tree/1b6e975e40d31e8baa19a455cfbc26ffb2b1b97d)

`btree add --linked` can hash private copies while Git registers the checkout. That used to start at 64 files and only when asking for `HEAD`. Now eight files can qualify, even when you name the commit by its ID, tag or branch. We tried seven layouts twice, once with `HEAD` and once with the full ID of that same commit.

**Median milliseconds through first `git status`** on Linux Btrfs. Each cell covers six fresh processes, one per ordering of the three tools. Git used four workers with a parallel threshold of 16, so the eight-file fixtures were below that threshold.

| Files × KiB | `HEAD` before | `HEAD` now | `HEAD` Git | ID before | ID now | ID Git |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 8 × 4 | 16.02 | 13.71 | **10.74** | 18.87 | 13.98 | **10.03** |
| 32 × 8 | 18.75 | 15.79 | **14.21** | 19.23 | 15.43 | **13.79** |
| 8 × 512 | 34.98 | **28.61** | 39.27 | 61.83 | 55.52 | **40.37** |
| 16 × 256 | 34.63 | **29.82** | 30.70 | 35.07 | 35.08 | **31.34** |
| 32 × 128 | 34.68 | **29.54** | 32.10 | 35.82 | **29.80** | 31.77 |
| 64 × 64 | 30.26 | 30.23 | **29.78** | 35.27 | 29.88 | **28.72** |
| 32 × 512 | 82.42 | **76.86** | 82.63 | 83.25 | **77.64** | 83.28 |

The new build finished creation sooner than the previous build in all 14 cases, reached first status sooner in 13 and finished the cycle including Git removal sooner in all 14. **Git won eight ready-time comparisons and nine full cycles.** Bloodtrees used more creation CPU time than both alternatives in every case. On 8 × 512 KiB by ID, four of six new-build creations took 38–46 ms and two took 13–14 ms. Both Bloodtrees versions slowed down in that run. Six samples on a busy host can't isolate the effect of spelling a revision differently.

Both Bloodtrees builds used **0 B of exclusive working-file data** in all 14 cases. Git used 32 KiB to 16 MiB. We measured the first checkout per tool with `btrfs filesystem du`, outside the timer. The numbers exclude Git files and filesystem metadata. Before every removal, the script checks file hashes and link counts, both Git states, the revision and registry. It checks the registry again after removal.

The primary index size (512 bytes through 80 KiB) only decides whether to try a prediction. The limits are 8–768 regular files, 32 KiB–128 MiB total and 64 KiB of path arguments. For batches under 1 MiB or with at least 256 files, more than a quarter of the files below 2 KiB rules out prediction. An explicit revision also requires a matching current commit and Git support for `--no-lazy-fetch`. A missing `HEAD` or failed probe does not block a valid requested commit. Git still lists that pinned commit separately before publication.

```sh
python3 -B bench/linked.py ./bloodtrees --baseline /path/to/1b6e975/bloodtrees \
  --parent /path/on/btrfs --launch > local-launch.json
```

### Packed repositories

[54 checkouts](packed.json) · [Benchmark](linked.py) · [Publication checks](../tests/wide.py)

Two Git commands can map a large portion of a pack just to look up object headers and read subtrees. Constraining `ls-tree -l` alone left the 1,024-directory case at about 31 MiB of peak RSS. The final build gives both `ls-tree -l` and `read-tree` 1 MiB pack windows with a 2 MiB mapping budget on Btrfs. These are command-local Git settings, not a cap on process memory. Bloodtrees also starts read-ahead on smaller clones and publishes scattered files in parallel, without replacing existing names.

| Layout | Peak RSS, previous → btree | Git peak RSS | Ready, previous → btree | Git ready | Private file data, Git → btree |
| --- | ---: | ---: | ---: | ---: | ---: |
| 48 folders × 64 assets | 29,788 → **7,218 KiB** | 11,408 KiB | 329 → 311 ms | 197 ms | 24 MiB → 0 B |
| 1,024 folders × 2 assets | 31,516 → **8,390 KiB** | 31,522 KiB | 491 → 400 ms | 266 ms | 24 MiB → 0 B |
| 64 folders × 64 mixed files | 14,748 → **7,316 KiB** | 11,344 KiB | 257 → 225 ms | 175 ms | 10 MiB → 0 B |

The median peak for the largest process during creation fell **50.4–75.8%** versus [7045a61](https://github.com/hffmnnj/bloodtrees/tree/7045a61e43e56615b4a30d016bc56bc6b709f029). Git with four workers was faster to first status on all three. Creation alone regressed from 191 to 198 ms on the first layout, even though the median through first status improved. The table compares complete builds, not isolated effects of each change.

The generator packs each repository through `git clone --no-local`. Assets are 8 KiB each in the first layout and 12 KiB in the second. The third repeats eight sizes from 300 to 9,322 bytes. Every fixture also has 33 tiny files. Each tool ran six times in all six orders. Private data uses `btrfs filesystem du` on the first verified checkout per tool and excludes inline data, Git and metadata. Both Bloodtrees versions had zero exclusive non-inline bytes. **0 B does not mean a free checkout**: Git still writes inline files. Each sample records the first status, CPU time, output blocks and normal removal separately.

```sh
python3 -B bench/linked.py ./bloodtrees --parent /path/on/btrfs \
  --baseline "$prior/bloodtrees" --packed > local-packed.json
```

### Starting private clones during registration

The medium fixture was small enough that waiting for Git to finish setup cost nearly as much time as copying and verifying the files. We tried reading the list of paths alongside `rev-parse` and starting private clones while Git registers the checkout. [Trace2 samples](pipeline.json) show the first hash worker started before registration finished on **18 of 18** pipelined adds and **none of 18** with grouped lookups alone. The diagnostics in this section use the first integrated build (`ee5000fffae7…`), before the registration failure fixes.

| Medium, traced medians | First hash started | Creation | Through first status | CPU during creation |
| --- | ---: | ---: | ---: | ---: |
| Grouped lookups | 12.53 ms | 26.27 ms | 44.29 ms | 88.57 ms |
| Pipelined | 5.80 ms | 21.64 ms | 39.27 ms | 97.57 ms |
| Git, four workers | N/A | 19.57 ms | 37.13 ms | 41.89 ms |

The new build saved about 5 ms through first status at the cost of 9 ms more CPU across processes. The winner changed with load. In another rotation, the pipelined build took 18.13 ms to create a checkout versus 18.91 ms for tuned Git. Omitting the pinned blob sizes from the second listing took 19.25 ms, so we kept them.

We then ran both binaries without tracing on the same source, rotating all six orders twice per condition. For the first condition we flushed the source once before the whole test. For the second we rewrote the same bytes of every file at least 4 KiB long before **each** creation. No changes to the source are part of the timed command. Each row includes 36 full lifecycles, 12 per tool. [All samples](paired.json).

| Median creation | Grouped | Pipelined | Git, four workers |
| --- | ---: | ---: | ---: |
| Medium, settled | 20.63 ms | **16.59 ms** | 17.71 ms |
| Medium, just rewritten | 124.07 ms | 100.82 ms | **18.41 ms** |
| Mixed, settled | 30.82 ms | **30.31 ms** | 33.89 ms |
| Mixed, just rewritten | 34.88 ms | 33.85 ms | **33.65 ms** |

On settled medium files the pipelined build won 10 of 12 full cycles against the previous build and 7 against tuned Git. On rewritten medium files it won 8 against the previous build and **none** against tuned Git. The mixed fixture bypasses early cloning. We also tried asking Linux to begin writeback with `sync_file_range` before cloning. On rewritten medium files the experiment took 68.43 ms versus 60.38 ms without it in the same rotation. We rejected that change. Neither build forces a flush.

The [trace file](pipeline.json) has three separate 54-add diagnostics: `prototype`, `releases` and `listingStudy`. Each rotates three executables through every order three times. `prototypeRaces` contains three additional untraced, six-round medium races. That experimental build beat tuned Git in all three (1,024 vs 1,134 ms combined), but supported only clean, regular files. It is **not** the binary in the leaderboard.

The [first integrated build](pipeline-trial.json) won only 5 of 10 comparisons and 41 of 60 rounds. In the tuned races its first large, medium and mixed checkouts took 567, 240 and 297 ms respectively. We retained all those samples. The next revision handled attributes introduced during registration, a failed directory move across mount boundaries and a cleanup error during a rejected registration.

That version was limited to detached `HEAD` on Linux Btrfs, an index size of 4–24 KiB and 64–255 regular files totaling 1–16 MiB. The current limits and dirty-source behavior are described below. Failed conversions or interrupted creation can leave a private stage for inspection.

Run `TMPDIR=/path/on/btrfs python3 tests/pipeline.py ./bloodtrees` on Linux with Git, `timeout` and multiple cores. The [test](../tests/pipeline.py) makes registration wait for a hash worker, forces a registration failure and checks external CRLF attributes. It also supplies an obsolete file list whose hashes **all match** the dirty source and checks that only the requested revision reaches the destination.

### Grouped metadata and hash workers

[Diagnostic samples](metadata.json) cover two separate experiments. Neither contributes to the race above. First we timed individual phases inside the CLI and counted Git starts using Trace2. The figures below are medians of 12 adds per build and fixture.

| Source planning | File and ancestor stats | Parent opens¹ | Planning time | Publication time | Git processes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Medium, previous | 321 | 0 | 0.708 ms | 0.313 ms | 15 |
| Medium, grouped | 161 | 2 | 0.272 ms | 0.294 ms | 15 |
| Mixed, previous | 24 | 0 | 0.063 ms | 0.091 ms | 23 |
| Mixed, grouped | 8 | 1 | 0.048 ms | 0.122 ms | 19 |

¹ The grouped path also opens the root once per batch. Linux `openat2` lets adjacent files reuse a parent descriptor. The sizes only guide scheduling. The clone operation reopens the path and Git hashes the resulting private file. Both builds checked all 161 medium candidates before and after hashing. Moving two verified directories and one file into place cost only about 0.3 ms, so we kept the collision checks.

On mixed files, six Git writers were still busy after the eight `hash-object` workers finished. We capped the separate hashing step at four workers when a large batch of small files goes to Git at the same time. This does not limit the streaming path.

Next, we removed the internal timers and rotated both release binaries and four-worker Git through every order three times on each fixture. These **162 traced adds** included the first status and checks for contents and registration. The deeper tree uses 512 × 8 KiB under eight `data/NN/vendor/library/data/src/assets/raw` directories, plus the usual 33 tiny files.

| Median creation | Previous btree | Grouped btree | Git, four workers | btree CPU, previous → grouped |
| --- | ---: | ---: | ---: | ---: |
| Medium | 24.00 ms | 23.49 ms | **19.68 ms** | 87.1 → 86.6 ms |
| Mixed | 37.51 ms | **34.78 ms** | 35.79 ms | 162.3 → 155.4 ms |
| Deep | 79.52 ms | 69.86 ms | **29.77 ms** | 180.4 → 171.9 ms |

Through first status, the grouped build and four-worker Git were effectively tied on mixed files (77.69 vs 77.78 ms). The deep fixture benefited more from grouping but still took over twice as long to create as with tuned Git.

In `instrumented`, `profile` and `after` are the previous and grouped diagnostic builds. The first nine columns count operations. Remaining columns are milliseconds, including overlapping worker spans. In `rotated`, `cpu` adds user and system CPU for the creation command and children. `writers` counts btree's `checkout-index` processes or tuned Git's `checkout--worker` processes, not both.

### Where did the 554 ms creation spike come from?

The [original result](https://github.com/hffmnnj/bloodtrees/blob/2c23ad9c7e1e78a9e76aa3760a422a2f740ab49a/bench/confirmation.json) has phase times, not a syscall trace. It shows a 554.4 ms add in round one of the tuned 64 MiB comparison. To investigate, we alternated 48 fresh checked-out trees per tool on one source with Git Trace2 enabled. [Recorded diagnostics](latency.json) are separate from the leaderboard.

| 64 MiB add | Median | 95th percentile¹ | Slowest |
| --- | ---: | ---: | ---: |
| [Previous btree](https://github.com/hffmnnj/bloodtrees/tree/f05736f43569100060c4667da182828755393c2e) | 74 ms | 221 ms | 1,025 ms |
| Git, four workers | 108 ms | 124 ms | 238 ms |

¹ Nearest rank. In the slowest btree operation, setup took 14.7 ms. The first Git hash process started **958 ms after setup**. Hashing spanned 48.5 ms, followed by 4.0 ms of checks and publication. Other slow samples looked different: excluding that first checkout, the 15 adds over 100 ms had a median hash span of 149 ms, vs 46 ms on the 32 faster ones. Host-wide I/O pressure was higher in those samples. It cannot tell us which process caused the load.

We then timed open, `FICLONE`, read-ahead and close around each individual file in a diagnostic build. We rewrote the same bytes into the 64 source files before every add and alternated between immediate checkout and calling `fsync` on each source file first. Ten pairs showed a material difference:

| Source state | Median add | Slowest add | Slowest single FICLONE |
| --- | ---: | ---: | ---: |
| Just written | 111.2 ms | 736.9 ms | 409.8 ms |
| Flushed before add | 64.7 ms | 81.6 ms | 0.8 ms |

This reproduced a Btrfs stall inside the clone operation. It does **not** prove the cause of the historical sample. The control moved work outside the timer: the flush itself cost a median 165 ms. btree does not force this flush. In a separate eight-pair test with newly written sources under heavier I/O pressure, median creation fell from 973 to 629 ms with streaming, but one streamed checkout still took 1,296 ms.

### Earlier work: streaming verification

Each verification worker now starts one `git hash-object --no-filters --stdin-paths` process **before** cloning. It sends the name of each private copy after checking its type, link count and mode. Git can read the first copy while the worker clones the next. The worker rejects a failed process, malformed object IDs and missing or extra replies. The main thread still rechecks the file stamps and compares every returned ID with the pinned tree before publishing a clone.

We budget about 768 KiB per streaming hash worker and 192 paths per `checkout-index` worker, capped at eight. Both the small and medium fixtures launch six workers instead of eight. We rotated the old and streaming builds and four-worker Git through all six orders twice per workload, verifying every tree. These are **medians from tracing**, not the untraced race.

| Creation | Old btree | Streaming btree | Git, four workers | btree CPU time, old → new |
| --- | ---: | ---: | ---: | ---: |
| Large | 89.1 ms | 88.2 ms | 108.8 ms | 358 → 345 ms |
| Small | 39.6 ms | 32.7 ms | 30.8 ms | 116 → 100 ms |
| Medium | 34.4 ms | 33.2 ms | 20.3 ms | 92 → 88 ms |
| Mixed | 35.6 ms | 40.7 ms | 42.2 ms | 174 → 165 ms |

On medium files the median first hash start moved from 19.6 to 14.8 ms. Mixed-file creation got slower in this test despite using less CPU. Git status is timed separately; the CPU column sums the creation command and its descendants.

In [latency.json](latency.json), times are milliseconds. `repeated` uses zero-based rounds and alternates which command starts first. `setup` ends at the last of admin, config, index initialization and attribute preflight. `clone0` and `cloneLast` measure from setup to the first and last hash starts on the old build. `hashSpan` runs from first hash start to last exit. `io_full`, `memory_full`, `deviceWrite` and `deviceQueue` are deltas from Linux PSI and device counters, not per-process totals. `controlled` records the per-add maximum syscall lengths and wall time across all clones. `changed_source` repeats the immediate case on both builds. `comparison` records all 144 traced adds, including worker counts and hash offsets from launch. Missing events are null.

### Earlier work: balancing the workers

We traced 72 detached adds, rotating [9999c61](https://github.com/hffmnnj/bloodtrees/tree/9999c617bd0ae035e3bc4648a71208ff2524b7e1), the balanced build and four-worker Git through all six orders on each fixture. These are **median creation times**, not full lifecycle results. [Recorded samples](guarded.json) include the first status, child CPU time for creation, and Git Trace2 event offsets from launch. Tracing adds overhead.

| Detached add | Previous btree | New btree | Git, four workers |
| --- | ---: | ---: | ---: |
| Large | 78.97 ms | **66.84 ms** | 108.34 ms |
| Small | 30.42 ms | 30.49 ms | **29.80 ms** |
| Medium | 26.26 ms | 26.18 ms | **19.05 ms** |
| Mixed | 35.00 ms | **34.71 ms** | 37.85 ms |

On large files, the last Git hashing process finished at 62.34 ms instead of 74.80 ms. This reduced elapsed time but used more CPU: 363 vs 324 ms across processes. On medium files the first status was nearly identical for btree and four-worker Git (17.42 vs 17.44 ms). Creation still cost btree about 7 ms more.

For new branches we alternated the builds on the medium fixture, 12 adds each. The median start of Git registration moved from 11.50 to 6.44 ms and the entire add fell from 39.71 to 34.30 ms. The test checked the requested branch, commit, all file hashes, registry and clean status before each removal.

On Linux, a linked checkout can ask Git about attributes in the pinned commit while Git builds the index. Only a successful, empty result for the entire list lets btree skip the per-batch queries. It checks again before reporting success because local attributes can change during checkout. Older Git versions and long lists use the index instead.

The large fixture exposed a scheduling problem. The previous splitter aimed for one eighth of the bytes per worker. Those 33 tiny files pushed the target just above 8 MiB. Seven workers got nine large files each, leaving the eighth with just one. The new splitter assigns each clone to the least loaded worker, charging at least 8 KiB per file for the cost of opening it. Each worker now gets eight large files in the [regression test](../checkout_tests.blood).

This path requires no transforms, at least 64 candidates and at least 1 MiB of source data. Up to eight workers clone and hash their own files. Each hash stays paired with its candidate, including when a clone fails or a renamed file comes from another path. All workers must finish before the batch can publish any clones. A new file in the private staging directory, a changed candidate or a failing hash worker stops publication.

Use a separate diagnostic run for Git tracing. The harness strips inherited `GIT_*` variables, so run the individual commands in a disposable source checkout. Use fresh paths and put the trace file outside the checkout.

```sh
export GIT_TRACE2_EVENT=/absolute/path/to/trace.jsonl
btree add ../trace-linked HEAD --linked
git -C ../trace-linked status --porcelain
git -c checkout.workers=4 -c checkout.thresholdForParallelism=16 worktree add --detach ../trace-parallel HEAD
git -C ../trace-parallel status --porcelain
unset GIT_TRACE2_EVENT
```

Look at `start` and `exit` events for `read-tree`, `ls-tree`, `check-attr`, `hash-object` and `diff`. On Linux, verified files with a common parent can move into place as one directory. Detached checkouts can compare the index with HEAD while workers prepare the files. If either changes during that window, the comparison runs again after the workers finish.

`checkout--worker` events confirm that tuned Git actually went parallel. For large lists of small files, look for simultaneous `checkout-index` processes instead. Each handles a contiguous range of paths, after btree creates the parents the workers would otherwise race to create. Batches that may need a filter go through a single Git command so the filter never has to coordinate between workers.

For removal, trace `btree wt remove PATH` only after verifying the identity and cleanliness of the disposable checkout. Look inside `worktree remove` for the `status` child and its `index` refresh. Git may reread recently modified files to detect edits within the filesystem timestamp window. The benchmark does not backdate the source or delay retirement to wait out that window.

### Optimizations we rejected

We also tried changing the compiler settings and the distribution of small files. These [216 traced adds](trials.json) are separate diagnostics, not additional rounds in the leaderboard.

- On the small fixture, median time through first status was 46.89 ms with the standard build, 47.37 ms with thin LTO and 48.26 ms with full LTO. Both LTO variants used `--opt 3`. Each build ran 12 times.
- Moving worker boundaries to nearby directory edges slowed median small-file creation from 30.07 to 31.17 ms and mixed creation from 34.78 to 37.23 ms (12 runs per build per fixture).
- Inferring a short tree from index size and retrying the listing if wrong saved just 0.29 ms through first status on the medium fixture. Handing inline files to Git earlier saved 0.65 ms but increased CPU time from 91.46 to 100.69 ms (18 runs each). Neither closed the gap to four-worker Git.
- Two further experiments sent path lists to Git over standard input instead of arguments (18 runs per variant and profile). On small files, median time through first status was 47.07 ms for the streaming build, 47.80 ms with `checkout-index --stdin` and 45.96 ms with `check-attr --stdin`. On mixed files both variants lost: 75.40, 77.66 and 76.60 ms respectively.
- Starting private clones alongside index setup in an isolated prototype reduced median medium-file creation from 25.19 to 22.65 ms. Four-worker Git still took 19.76 ms. Large-file creation regressed from 100.02 to 117.30 ms. The test rotated three tools through all six orders twice per profile.

Preserving an old modification time made Git recheck fewer files at removal. On this host it also made Git report a clean checkout after a same-size edit that restored the previous timestamp. We discarded both that change and an experimental index cache. The [regression test](../tests/journey.py) checks for edits before and after the first status. Only Git writes the index.

The [discarded prototype's results](rejected-mtime.json) include all ten races and the paired storage run. It won eight totals, but lost the large and mixed races against tuned Git, including a 1.25 s creation outlier. Those timings are separate from the current results.

The [first pipelined build](pre-recheck.json) won 7 of 10 totals and 47 of 60 rounds. A fault-injection test then made it report success after an attribute changed or an unexpected file appeared in staging. Both cases now have regression tests. The current results include the extra checks; the intermediate timings are kept separately.

## Dogfooding and artwork

Run the CLI against a fresh clone of the current commit with `python3 tests/dogfood.py ./bloodtrees /path/to/blood`. The test creates eight checkouts concurrently from a dirty source, checks independent edits to the same file, builds a new CLI inside a worktree, executes it, and checks cleanup against its preview. It retains the test clone and edits for inspection.

This caught an intermittent failure when Git read another registration's still-empty `commondir`. Linked adds and conversions now take an advisory lock on `bloodtrees-register` in the common Git directory. Conversions use a separate `bloodtrees-stage` lock in the source Git admin directory because `write-tree` can take `index.lock` even when the staged files haven't changed.

The empty coordination files stay in place. A busy caller waits up to 15 seconds. Branch syntax checks can run alongside revision lookup. A linked add holds the registry lock through branch availability checks and Git registration. With `--only --compact-index` it also sets the initial cone patterns under that lock because Git may enable `extensions.worktreeConfig` in the common config. On success or rejection, the lock is released without waiting for a concurrent tree listing. [Registration tests](../tests/journey.py) make the listing acquire the same lock in both cases and confirm that `read-tree` runs outside it. [Conversion tests](../tests/convert.py) mix simultaneous adds and conversions from the same staged source.

Run `ldc2 -i -Iart -run art/press/main.d` from the repository root to rebuild the [current README artwork](../art/press/). Install LDC, librsvg and ImageMagick. The D program typesets the wide and narrow covers over two committed illustrations and draws both sizes of the four plates and the footer. The [lettering](../art/press/glyphs.json) is included as outlines under the [SIL Open Font License](../art/press/OFL.txt).

Run `ldc2 -i -Iart -run art/press/scan.d` for [One folder in leaf](#sparse-inventories). The renderer reads [sparse_million.json](sparse_million.json), checks the median against the raw samples, and draws one leaf or seed per index entry.

Run `ldc2 -i -Iart -run art/press/packages.d` for [Same trees. Shorter shadows.](#compress-installed-dependencies) The length of each shadow is proportional to the stored bytes for that group of four installs in [dependencies.json](dependencies.json).

The [animated plate](../art/press/race-wide.svg) reads [race.json](race.json). One second on the axis is one second of playback. Each tree appears when the checkout's first status finishes. The total appears after the sixth removal. For a replay with running edit and removal **counts**, use the [counter GIF](../art/race.gif). The older cover, GIF and individual benchmark charts below still have their own renderers. The older cover and GIF use Instrument Serif Regular and Liberation Sans at render time.

- `ldc2 -run art/draw.d` draws the cover lettering, block diagram and storage plates. The tree sections use one outline scaled by the square root of each byte count in [pool.json](pool.json). The grid checks the four Git and four linked measurements in [linux-btrfs.json](linux-btrfs.json).
- `bash art/cover.sh` uses fontconfig, librsvg and ImageMagick to lay the lettering over the [original maple illustration](../art/grove.webp).
- `bash art/replay.sh --current` renders the large race from [lifecycle.json](lifecycle.json) to `art/lifecycle.gif` with LDC, librsvg and FFmpeg. Omit `--current` for the earlier [race.json](race.json) and `art/race.gif`. Each frame advances 100 ms until the last measured removal, then holds the final result. Each segment fills over the measured time for one cycle. The edited count advances when the whole batch finishes. The script prints the location of the individual SVG frames.
- `ldc2 -run art/pages.d` checks the five-way storage results and draws the [scattered edits chart](../art/pages.svg).
- `ldc2 -run art/stream.d` checks the six runs for each btree and Git bar and draws the [large-file comparison](../art/stream.svg).
- `ldc2 -run art/layout.d` checks all 18 insertion samples and draws the [shifted suffix](../art/layout.svg). The upper diagram exaggerates the insertion for clarity; the bars are to scale.
- `ldc2 -run art/builds.d` checks four rounds for each Cargo setting and draws [build directory sizes](../art/builds.svg) using a separate baseline for each project.
- `ldc2 -run art/field.d` draws the [field test](../art/field.svg) and [tuned Git comparison](../art/parallel.svg) from the eight Btrfs races.
- `ldc2 -run art/packing.d` draws the [before and after](../art/packing.svg) from the four existing Cargo build directories.
- `ldc2 -run art/peers.d` compares the [combined size](../art/peers.svg) of four builds in each of four runs.
- `ldc2 -run art/rolling.d` draws the [files reused between runs](../art/rolling.svg), checking that both observations agree on each checkout's counts.
- `ldc2 -run art/repeat.d` draws the [two-run comparison](../art/repeat.svg). Its bars show (fastest rival time − btree time) / fastest rival time.
