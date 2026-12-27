![Bloodtrees · Git worktrees, copy on write](art/hero.webp)

**Git worktrees that share disk blocks, not edits.** Open another branch in your editor, run a build, or give an agent its own repository. You get ordinary files. No daemon, mount or editor plugin.

```sh
btree add ../review --linked --branch review    # a new branch in a Git worktree
btree add ../experiment --branch main           # independent, even on the same branch
btree wt list                                   # Git's list of registered worktrees
```

`btree` is short for `bloodtrees`. Both names accept every command.

[Install](#install) · [Estimate savings](#estimate-savings) · [Pool worktrees](#pool-existing-worktrees) · [Benchmarks](#the-race) · [Switch from Git](#switch-from-git) · [Convert](#convert-a-checkout) · [Builds](#builds) · [Platforms](#platforms)

## Disk use

**59.25 MiB → 17.08 MiB** of unique file data across a primary checkout and three worktrees. In this [Linux Btrfs test](bench/pool.json), comparing each checkout with the primary saved 24 MiB. Letting branches share with one another saved another 18.17 MiB.

![Area represents measured file data: 59.25 MiB with Git, 35.25 MiB after comparing with the primary, 17.08 MiB pooled.](art/rings.svg)

That’s **71.2% less file data**, counting the original files too. The measurement counts the union of file extents, not the size of the repository or the change in free disk space. [Reproduce the test](bench/README.md#pool-existing-worktrees)

### When dependencies outweigh the source

On Linux Btrfs, use `--zstd` when creating a checkout. New files inherit compression, even when a package manager or compiler writes directly into the tree.

```sh
btree add ../web --linked --zstd
```

In a [TypeScript build](bench/README.md#typescript-checkouts), the original source, a worktree, a private copy of TypeScript and the outputs after an edit used **29.65 MiB with Git, 28.11 MiB with `--linked` and 7.55 MiB with `--linked --zstd`**. The files matched byte for byte. A package manager that already shares dependencies can change that comparison.

### What an edit costs

Two files can point to the same blocks without being hard links. Edit the third block of A and only A gets the new data. B stays unchanged.

![File A points to a new cream block. File B still reads the old third block. The other three blocks stay shared.](art/sharing.svg)

On a [64 MiB checkout](bench/space.json), we edited 16 files in place, 4 KiB each. **Git used the whole grid. `btree` and git twig each used one square.**

![Exclusive working-file data after edits. Each square represents 64 KiB. Git used 1,024 squares and btree used one.](art/scale.svg)

**What if the edit moves everything after it?** When switching revisions, Bloodtrees can share the rest of the file at a new offset. In a 4 MiB binary, **inserting 64 KiB cost 64 KiB of private file data. Removing 64 KiB cost zero.** A one-byte insertion broke alignment and needed 3,592 KiB. Git was faster on all three. [All 108 checkouts](bench/README.md#shifted-blocks-and-holes)

<details>
<summary>Exact measurements, renamed files and different revisions</summary>

![A 64 KiB aligned insertion used 4,164 KiB with Git, 3,656 KiB before shifted clones and 64 KiB now.](art/layout.svg)

| Command | At creation | After edits | Median creation |
| --- | ---: | ---: | ---: |
| `btree add PATH --linked` | 0 B | 64 KiB | 142 ms |
| `btree add PATH` | 0 B | 64 KiB | 155 ms |
| `btree wt add --detach PATH` | 0 B | 64 KiB | 980 ms |
| `git worktree add --detach PATH` | 64 MiB | 64 MiB | 259 ms |

Separate [four-round storage run](bench/linux-btrfs.json), timed to command exit. Unlike the three-worktree comparison above, this counts **exclusive working-file extents in the new checkout**. Git files added another 8 KiB per checkout. Btrfs metadata and inline data aren't counted. **0 B does not mean a free checkout.** Editors that replace whole files may allocate more.

- `wt add` runs a full Git checkout, then shares matching blocks. `add --linked` shares from the start.
- **Renames:** 16 MiB moved to new paths, **0 B** of exclusive file data in both clone-first modes.
- **Different revisions:** two files differed by 260 KiB. Git allocated 2 MiB; both clone-first modes used **260 KiB**. In a [separate test with 64 scattered edits](bench/README.md#scattered-edits), the older version of a 16 MiB file used **256 KiB** with btree versus 16 MiB with Git and git twig. Git was faster.
- **Files that grew or shrank:** streaming avoided writing a full 16 MiB file before sharing it. Linux counted **98% fewer output blocks** than the previous build. On a clean 32 MiB file, peak memory for the largest process fell from 36.1 to 5.8 MiB. [All 144 runs](bench/README.md#streaming-large-files)
- **Existing worktrees:** compacting a dirty Git checkout reduced its 64 MiB to **64 KiB** without replacing an inode or changing Git status.

[Measurement details](bench/README.md) · [Benchmark script](bench/run.py)

</details>

## Estimate savings

On Linux Btrfs, run `btree space` from a primary or linked checkout. It compares the private blocks in your registered worktrees. It never applies changes.

```sh
btree space                              # tracked files
btree space --include-ignored            # also node_modules, target and build
btree space --include-ignored --from-primary  # use the primary's ignored files as donors too
btree space --include-ignored --zstd     # compare sharing alone with compressing builds
btree space --repo ~/src/api --repo ~/src/web --under /var/tmp --json
```

`--under` filters **where the worktrees live**, not which files to check inside them. Repeat it to include multiple locations. Bloodtrees asks each repository for its worktrees rather than searching a shared temporary directory.

`--zstd` shows **two alternatives**. Both share tracked files and dependencies. One shares matching build blocks; the other compresses build files and shares exact duplicates. Compare the totals, don't add them.

![Estimated savings on four Cargo worktrees: 201.59 MiB from sharing alone, or 241.27 MiB from sharing and compressing builds.](art/plans.svg)

These are estimates, not guaranteed free space. If a registration is stale or a comparison fails, the report flags the partial result and exits nonzero. [How the report works](bench/README.md#estimate-savings)

**Already shared?** On a [repeat scan of 6,144 build outputs](bench/README.md#repeat-scans), `btree space --include-ignored` took **116 ms instead of 233 ms**. When 192 files in the last checkout got a private block again, Bloodtrees read those 192 files there instead of all 1,536.

<details>
<summary>Make a chart without sharing your paths</summary>

This [two-worktree test](tests/space.py) predicted **11 MiB**. After compaction, the measured file extents shrank by exactly 11 MiB.

![Test fixture with 6 MiB of matching tracked blocks, 3 MiB of dependencies and 2 MiB of build outputs.](art/space.svg)

From the Bloodtrees source directory, use [LDC](https://github.com/ldc-developers/ldc) to draw your own report. The [renderer](art/space.d) only includes aggregate counts, never names or paths.

```sh
btree space --repo ~/src/api --include-ignored --json | ldc2 -run art/space.d > space.svg
btree space --repo ~/src/api --include-ignored --zstd --json | ldc2 -run art/space.d > plans.svg
```

</details>

## Pool existing worktrees

Two branches can share files that no longer exist on `main`. On Linux Btrfs, run this from the **primary checkout** to compare only the worktrees you name:

```sh
btree compact --pool ../review ../feature ../experiment          # read-only estimate
btree compact --pool ../review ../feature ../experiment --apply  # share matching blocks
```

In the [three-worktree test](#disk-use), the preview predicted 19,054,592 matching bytes after primary-only compaction. The measured reduction matched it exactly, including two files with private edits.

**At larger scale:** we pooled 423 retained benchmark worktrees in 40 separate repositories. The sum of their measured file extents fell from **6.58 GiB to 1.90 GiB**. All 40 previews matched the reductions, and 70,601 tracked file entries passed the before-and-after checks. [Data and limits](bench/README.md#423-worktrees)

The primary is read-only. Earlier worktrees in the list can supply blocks to later ones. Git object IDs help find renamed files, but the kernel compares the actual bytes before sharing. Files keep their own inodes and edits. A preview estimates matching private blocks, **not guaranteed free space**. Snapshots and partially referenced extents can retain storage.

**Dependencies and builds are opt-in.** The default only checks tracked files. Each of these previews covers a separate set of ignored, untracked files:

```sh
btree compact --pool ../review ../feature --dependencies   # node_modules
btree compact --pool ../review ../feature --artifacts      # target
btree compact --pool ../review ../feature --artifacts=build  # build
```

The dependency pass finds renamed files across installs. Three test installations took **12 MiB before and 4 MiB + 4 KiB after**. The extra block held a local patch.

The `target` pass compares Rust incremental caches that grew between builds and finds [nearly equal Cargo libraries](bench/README.md#pool-existing-worktrees) with different build fingerprints. Six test graphs went from **13.50 MiB to 7.51 MiB**. The `build` pass finds duplicates in directories such as `app/build/classes`, even after a rename. Neither pass deletes files or treats another checkout's build as valid.

**Only one extra worktree?** Add `--from-primary` to any ignored-file pass. For example, `btree compact --pool ../review --dependencies --from-primary` checks the primary's installed dependencies for read-only matches. Without the flag, ignored files are compared only within the named worktrees. Tracked files already use the primary.

Pause builds and installs before adding `--apply`. Ignored-file pooling starts at 2 KiB. Nested paths count once: `node_modules` takes priority over `target`, then `build`. Pooling skips symlinks, hard links, inline data, compressed destination mappings and blocks already shared. If a file becomes unavailable, earlier matches may already have been shared.

### Compress existing builds

Four worktrees built the same Rust project. They used **320.32 MiB** after an edit and rebuild. Compression alone took that to **114.51 MiB**. Sharing the compressed copies of 54 duplicates took it to **75.01 MiB**. All 1,132 files kept their contents, inodes, permissions and timestamps. [Measurements and replay](bench/README.md#share-compressed-builds)

![Disk usage on Linux Btrfs: compressing and sharing the four Cargo output directories reduced stored data by 76.6%.](art/peers.svg)

```sh
# From the primary checkout, with builds stopped
btree compact --zstd ../review ../feature           # read-only estimate
btree compact --zstd ../review ../feature --apply   # compress existing outputs
```

**Already packed one build?** Include it with the new one, in either order. In [four separate passes](bench/README.md#one-build-at-a-time), each later worktree reused **18 of 29** outputs. Only the named linked worktrees participate. Ignored `target/` outputs match other `target/` outputs, and `build/` matches `build/`. The primary checkout never supplies compressed files.

<details>
<summary>What changes on disk?</summary>

![Four separate runs: the first compressed all 29 files, then each later build reused 18 and compressed 11. Stored data fell 34.5% compared with the previous version.](art/rolling.svg)

Bloodtrees compresses an unnamed copy-on-write clone, not the original. If an identical compressed output is available, Bloodtrees checks the entire file and Btrfs compares each range again before sharing. Directory settings stay unchanged. Use `add --zstd` or `run --zstd` for future writes.

Requires Linux Btrfs with 4 KiB blocks, `openat2`, unnamed temporary files and `libzstd.so.1`. Files must be fully allocated, writable by their owner and between 128 KiB and 1 GiB. Only private, uncompressed files can change. Existing files with at least half their data compressed can supply blocks, even when already shared. Hard links, symlinks, `node_modules`, `.lock` and `.part.bin` files are excluded.

`--apply` rechecks the worktree registrations and Git's ignored-file lists. It stages one file at a time and checks for more than twice that file's size in available space before making a clone. If the kernel only compresses part of the clone, Bloodtrees checks for progress before continuing. On interruption, completed ranges stay compressed. Let pending writes settle before previewing again. Bloodtrees won't recompress files that are already shared or partly compressed.

Even a single checkout can benefit. In [four individual runs](bench/README.md#compress-existing-builds), the median `target/` went from 80.08 to 28.63 MiB. On [1,024 distinct outputs](bench/README.md#compression-preview-cost), the read-only preview took 49 ms instead of 92 ms.

</details>

## Install

Requires Git 2.37+. The [native workflow](.github/workflows/native.yml) packages `bloodtrees` and `btree` together. If using an archive, extract both names into the same directory on your `PATH`.

To build from source, install [Anomaly Blood 0.0.23](https://github.com/anomalyco/blood/releases/tag/v0.0.23) and its [host toolchain](https://github.com/anomalyco/blood/tree/v0.0.23#get-started). From the repository root on Linux or macOS:

```sh
blood build -o ./bloodtrees
mkdir -p "$HOME/.local/bin"
install -m 755 ./bloodtrees "$HOME/.local/bin/bloodtrees"
ln -s bloodtrees "$HOME/.local/bin/btree"
btree --help
```

Keep the symlink outside the source directory. Blood rejects symlinks when loading a package. Make sure `~/.local/bin` is on your `PATH`. On upgrades, replace only `bloodtrees`.

<details>
<summary>Windows · Developer PowerShell</summary>

With Clang and `lld-link` installed, build the executable and give it a second name without a second copy:

```powershell
blood build -o .\bloodtrees.exe
New-Item -ItemType HardLink -Path .\btree.exe -Target .\bloodtrees.exe
.\btree.exe --help
```

The link is for the CLI only. Editable checkout files are never hardlinked. A ZIP extraction may make two separate executable copies instead.

</details>

<details>
<summary>OpenCode · use Bloodtrees for new worktrees</summary>

The [bundled skill](skills/bloodtrees/SKILL.md) shows agents how to pin a base, create a linked checkout and verify it with Git. It leaves existing worktrees alone. With `btree` on your `PATH`, run this from the source directory:

```sh
root="${OPENCODE_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/opencode}/skills/bloodtrees"
mkdir -p "$root"
cp -n skills/bloodtrees/SKILL.md "$root/SKILL.md"
```

This won't overwrite a local skill or replace Git. To make it the default, add “Prefer `btree add --linked` and the `bloodtrees` skill for new isolated work” to your agent instructions.

</details>

## The race

**Six worktrees created, 96 files edited and restored, six clean worktrees removed in 2.40 seconds.** On a 64 MiB Linux Btrfs fixture, the full cycle with `btree add --linked` took **27.3% less time than stock Git**.

![Real-time replay at 10 fps. At 2.40 s, btree has completed six cycles, Git four and git twig one. Final times: 2.40, 3.30 and 5.85 seconds.](art/race.gif)

| Tool | Create | Ready | Remove | All six cycles |
| --- | ---: | ---: | ---: | ---: |
| **btree** | **69 ms** | **283 ms** | 79 ms | **2.40 s** |
| Git | 260 ms | 472 ms | **66 ms** | 3.30 s |
| git twig | 543 ms | 758 ms | 76 ms | 5.85 s |

Ready includes creation **and the first `git status`**. Stage columns are medians. Each bar segment is one cycle. The replay runs the measured phases back to back, including restores, without the validation gaps. Git handled every removal. We ran all six orders and kept every sample.

**Where Git won:** the [measured build](https://github.com/hffmnnj/bloodtrees/tree/283b548d0194a5acc7f67ba0d35f9718a34f3618) won all six races against stock Git and git twig. In four more races with Git tuned to four checkout workers, Git won on large, small and medium files. `btree` won on mixed files. That’s **7 of 10 comparisons** and **41 of 60 rounds**.

[Raw timings](bench/race.json) · [All ten races and outliers](bench/README.md#two-complete-runs) · [Where the time went](bench/README.md#finding-the-bottleneck) · [Reproduce](bench/README.md)

<details>
<summary>Switching revisions: speed, memory and disk use</summary>

**80 changed files, one packed repository.** Reusing Git readers cut creation time from 74 to 55 ms. Through first status, Git was faster: 104 vs 124 ms. Bloodtrees used **2,880 vs 20,800 KiB** of private file data, and its largest process peaked at **11.6 vs 41.6 MiB** during creation. [Loose and packed repositories](bench/README.md#reusing-git-readers)

In an earlier run with 12 of 32 files changed, `btree` was ready in **166 ms with 432 KiB of private file data**. Git took 240 ms and used 32,896 KiB. Git won five of the eight ready-time comparisons, including all three single-file revision changes.

![Time through first Git status and reduction in exclusive file extents across eight workloads](art/stream.svg)

[Samples and method](bench/README.md#streaming-large-files)

</details>

**Tested on itself.** Eight concurrent worktrees built from one dirty checkout kept nine edits to the same file isolated. The [dogfood test](tests/dogfood.py) rebuilt and ran `btree` inside one of them. A separate stress run registered **80 worktrees in groups of 16**, mixing adds and conversions. Another checked **5,250 file hashes and link counts** across SHA-1 and SHA-256 repositories.

## Switch from Git

| If you want… | Use | What owns the checkout |
| --- | --- | --- |
| Git’s flags, hooks and branch rules | `btree wt add -b fix ../fix` | Native Git, then optional Linux compaction |
| Shared refs with less copying up front | `btree add ../fix --linked` | Registered Git worktree |
| Independent branches and index | `btree add ../fix --branch fix` | Separate repository |

`btree worktree` and `btree wt` forward the original arguments, streams and exit code to your installed Git. `btree git` accepts the full Git command line, including `-C` and `-c`. Set `BLOODTREES_MODE=worktree` to use `btree` itself in place of `git worktree`.

**Running several agents?** `btree add --linked` and linked conversions coordinate registration across sibling checkouts. The file checkout work still runs in parallel. Native Git and `btree wt` don't participate in this lock. Avoid mixing the two registration paths at the same time.

<details>
<summary>Keep typing git worktree</summary>

These session-only shortcuts don't replace your Git installation.

```sh
# Bash or Zsh. Undo with: unalias git
alias git='btree git'
```

```powershell
# PowerShell. Undo with: Remove-Item Function:git
function git { & btree git @args }
```

</details>

Clone-first `add` starts detached unless you pass `--branch`. It uses Git's no-checkout plumbing rather than the normal post-checkout hook sequence. Choose a new directory outside the source, with an existing parent. If creation fails, for example because attributes changed during checkout, inspect the unfinished directory and `git worktree list` before retrying. Some files may already be in place.

```sh
btree add ../fix HEAD~2 --branch fix
btree add ../api --linked --only api --only shared
btree add ../portable --copy
```

`--only` selects Git sparse cones, including root files. `--copy` disables working-file cloning. In an independent checkout, `origin` points to the local source. Bring a branch back with `git fetch ../fix fix` and inspect `git log HEAD..FETCH_HEAD`.

`add --zstd` sets a persistent Btrfs property on the **new checkout and its private Bloodtrees directory**. Cloned blocks stay shared. New files, including managed builds, inherit the policy. Btrfs decides what to compress. Files moved or linked in from elsewhere keep their original policy. No root access is needed. Use Linux Btrfs with anonymous file support and no inherited group or default ACL rules. Linked checkouts need private Git administration too. If `core.sharedRepository` enables group access, omit `--zstd`.

## Convert a checkout

Run inside the checkout to convert. Preview first. **The original stays in place.**

```sh
btree convert --to standalone ../solo
btree convert --to standalone ../solo --apply

cd ../solo
btree convert --to worktree ../linked --repo ../project --branch imported --apply
```

Conversion carries the commit, staged snapshot, unstaged edits, deletions, symlinks and nonignored untracked files. It won't reset an occupied or divergent branch. Choose a fresh `--branch` or `--detach`.

<details>
<summary>Ignored files and conversion limits</summary>

`--include-ignored` can bring secrets and build caches with it. It copies `.git/info/exclude` into an independent repository, but never changes the primary's rules for a linked checkout. Different ignored paths stop conversion before copying working files.

Local configuration, hooks, stashes and reflogs aren't migrated. Pause edits during conversion. Sparse or conflicted indexes, active Git operations, submodules, intent-to-add and borrowed object stores are refused. Interrupting conversion may leave a partial destination or registration. Inspect it and `git worktree list` before retrying.

</details>

**Only one worktree?** On supported Linux filesystems, run `btree compact` in the linked checkout to preview, then `btree compact --apply`. Use `--against PATH` to choose another source. Unlike [pool mode](#pool-existing-worktrees), this command reports candidate pairs and can count bytes already shared.

## Builds

**Keep debug info and incremental builds.** On Linux Btrfs, start with `--zstd` to compress new build outputs. In a [Rust project with 11 dependencies](bench/README.md#compressed-builds), that took the build directory from **80.08 MiB to 24.45 MiB** after a source edit. The median rebuild took 184 ms instead of 170 ms.

```sh
btree run --zstd -- cargo build       # first build in this checkout
btree run -- cargo test               # still compressed
btree status                          # see the policy and logical bytes
```

![Disk usage after a Rust edit: compression retains incremental builds. Both flags together use 0.25 MiB for the local crate and 12.67 MiB with dependencies.](art/builds.svg)

`run --zstd` sets a persistent property on **this checkout's new build directory only**. It needs no root access. It won't convert an existing plain directory, change the mount or rewrite old files. Cleanup leaves the directory and its policy in place. If you used `add --zstd`, an ordinary `run` already inherits compression.

**Short-lived Rust checkout?** `btree run --lean-cargo -- cargo build` skips incremental caches and dev debug info on any platform. You can combine both flags on Btrfs. Lean builds can make repeated edits slower. Changing Cargo settings doesn't remove existing outputs.

**Already up to date?** If a command leaves the recorded outputs unchanged, Bloodtrees skips rewriting their manifest. With 16,384 outputs, that saved a [1.75 MiB write](bench/README.md#unchanged-builds-and-cleanup) on every no-op run. The extra checks at removal made large cleanups slower.

<details>
<summary>How build storage and cleanup work</summary>

```sh
btree run -- cargo build
btree status
btree compact --build --against ../other           # Linux, preview sharing
btree clean                                        # preview
btree clean --apply                                # remove recorded outputs
```

`run` directs Cargo targets, Go's build cache, Python bytecode and `BLOODTREES_OUT` into the checkout's own Git admin directory. Tools that ignore those settings keep their usual paths. `--lean-cargo` sets `CARGO_INCREMENTAL=0` and `CARGO_PROFILE_DEV_DEBUG=0` only for the command and its children.

Creating a compressed directory requires Linux Btrfs, `openat2` and private storage without inherited group or default ACL rules. If `--zstd` fails, the child doesn't start. Use plain `run` for other filesystems.

Build compaction compares bytes, never reuses one branch’s cached result as valid for another, and counts Cargo's internal hard links once. Add `--apply` to share matching data. `status` and `clean` count every managed name but include the logical file size only once, and only if cleanup would remove the last link. Logical bytes are not guaranteed disk savings.

In a Cargo smoke test on Btrfs, a debug executable with two names went from **4,489,216 exclusive bytes to 8,192**. Its SHA-256 stayed the same. Cleaning that checkout left the other executable runnable.

Cleanup checks identity, size and timestamps against a manifest. It leaves unrelated files, changed outputs, symlinks, empty `.lock` files and directories alone. Managed builds and cleanup take the same lock. **Stop other writers before cleanup.** If a file changes during removal, the command can stop after removing earlier files. Don't keep valuable files there: Git can retire the entire admin directory with the worktree.

On Linux and macOS, cleanup moves one file at a time into a private slot without replacing an existing name. It checks for writes and verifies the file and parent directory again. Linux needs inotify and `/proc/self/fd`. Windows checks each directory for junctions and deletes through the same open file handle it inspected.

**Interrupted cleanup?** Check `git rev-parse --absolute-git-dir`. Inside that directory, inspect `bloodtrees/clean-pending` and `bloodtrees/outputs.json`. If there's a pending file, move it somewhere safe without overwriting anything. Run `btree clean` to preview what's left.

</details>

## Platforms

| System | Clone-first sharing | In-place compaction |
| --- | --- | --- |
| Linux | Btrfs, reflink-enabled XFS and other `FICLONE` volumes | `FIDEDUPERANGE` |
| macOS | APFS via `fclonefileat` | No |
| Windows | ReFS whole clusters, with a private tail | No |

Use the same volume. Typical ext4 and NTFS setups or cross-volume checkouts may need copies. Sparse cones still save space. Native Linux was tested; the Windows executable ran under Wine and the macOS arm64 binary was cross-linked. **Native APFS and ReFS savings remain unverified.** Use trusted repositories and UTF-8 paths for custom operations.

<details>
<summary>How Bloodtrees verifies a checkout</summary>

A missing path triggers a lookup by Git object ID. The source index is a hint, not proof. Git checks attributes first, so files that need conversion never enter the cloning pool. On Linux, up to eight workers stream private filenames to Git for verification. Git can hash the first copy while the same worker clones the next file.

On Linux, `btree` looks up neighboring source files through one open directory instead of walking the same path for each file. When it opens a file for cloning, it checks the path again without following symlinks on kernels with `openat2`. It rechecks each private copy after Git hashes it, then publishes verified siblings with one directory rename when possible. It never replaces a destination name. Directories with default ACLs or inherited group settings use Git's own checkout.

On Btrfs, some detached `HEAD` checkouts can start cloning while Git registers the worktree. The copies stay private. If the first listing disagrees with the pinned commit, a filter applies, or the source has local edits, `btree` falls back to the regular checkout path. [How this is tested](tests/pipeline.py)

New files get fresh timestamps. Backdating them can make a same-size edit invisible to Git if an editor restores the prior modification time. Git still owns the index and checks for those edits before removal.

Btrfs can store small files directly in metadata. For full trees of at least 256 paths, `btree` uses target blob sizes to send files below 2 KiB to Git. This is a heuristic, not a measurement of the volume's inline limit. On Linux, batches without attributes can run in up to eight parallel Git checkout processes.

On Linux Btrfs, btree can stream the requested Git blob in 32 KiB windows. It assembles an unnamed, sparse file from matching ranges and new writes. Whole blocks of zeroes need no allocation. When the length changes by a multiple of 4 KiB, it also checks for a shifted suffix. Git verifies the full blob ID before publication. This needs a same-path source of at least 128 KiB, a target from 256 KiB through 128 MiB and a successful tree-wide check for absent attributes. Other files can still share blocks after Git checks them out.

Live compaction never patches your files. It compares up to eight tracked files at a time, groups matching blocks into runs, and asks the kernel to verify them again before sharing them in place.

</details>

[Blood source](checkout.blood) · [Changed files](delta.blood) · [Early cloning](pipeline.blood) · [Native adapter](native/clone.c) · [Self-hosting test](tests/dogfood.py) · [Illustrations](art/draw.d) · [Field test](art/field.d) · [Replay](art/race.d)
