![bloodtrees](art/hero.svg)

**Git worktrees that share disk blocks, not edits.** Open a second branch in your editor, run a build, or give an agent its own repository. The files are ordinary files. No daemon, mount, or editor plugin.

```sh
btree add ../review --linked --branch review    # a registered Git worktree
btree add ../experiment --branch main           # independent, even on the same branch
btree wt list                                   # visible to Git and your IDE
```

`btree` is short for `bloodtrees`. Both names accept every command.

[Install](#install) · [Benchmarks](#the-race) · [Estimate savings](#estimate-savings) · [Pool worktrees](#pool-existing-worktrees) · [Switch from Git](#switch-from-git) · [Convert](#convert-a-checkout) · [Builds](#builds) · [Platforms](#platforms)

## The race

**Six worktrees created, 96 files edited and restored, six clean worktrees removed in 2.40 seconds.** On a 64 MiB Linux Btrfs fixture, the full cycle with `btree add --linked` took **27.3% less time than stock Git**. Four-worker Git won a [separate race](#ten-comparisons-twice) on the same fixture.

![Replay of six measured checkout cycles: btree 2.40 seconds, Git 3.30 seconds, git twig 5.85 seconds.](art/race.gif)

| Tool | Create | Ready¹ | Remove | All six cycles |
| --- | ---: | ---: | ---: | ---: |
| **btree** | **69 ms** | **283 ms** | 79 ms | **2.40 s** |
| Git | 260 ms | 472 ms | **66 ms** | 3.30 s |
| git twig | 543 ms | 758 ms | 76 ms | 5.85 s |

¹ Ready includes creation **and the first `git status`**. Stage columns are medians. Totals include the edits and restores. Each tool ran on the same revision, in all six possible orders. Git handled every removal. No slow samples were dropped.

[Replay timings](bench/race.json) · [Earlier run](bench/confirmation.json) · [How to reproduce](bench/README.md) · [Race script](bench/race.py)

### Ten comparisons, twice

![Time saved versus the fastest rival. The previous build won eight comparisons. The pipelined build won seven.](art/repeat.svg)

The [measured build](https://github.com/hffmnnj/bloodtrees/tree/283b548d0194a5acc7f67ba0d35f9718a34f3618) won **7 of 10 comparisons** and **41 of 60 rounds**. It won all six races against stock Git and git twig, including [forced copies](bench/medium-copy.json) and [tmpfs](bench/tmpfs.json). In the four races below, **four-worker Git won on large, small and medium files**. `btree` won on mixed files.

The [previous run](bench/confirmation.json) had 8 wins and 44 rounds. This time one large checkout took 1.29 seconds. On small files, just 1.36 ms separated the best two totals. A [side-by-side experiment](bench/README.md#starting-private-clones-during-registration) found starting clones earlier cut median creation from 20.63 to 16.59 ms on settled medium files. Freshly written files were much slower.

| Six cycles on Btrfs | btree | Tuned Git | Stock Git |
| --- | ---: | ---: | ---: |
| [64 × 1 MiB](bench/parallel.json) | 3.552 s | **2.145 s** | 3.279 s |
| [1,024 × 500 B](bench/parallel-small.json) | 576 ms | **575 ms** | 699 ms |
| [128 × 32 KiB](bench/parallel-medium.json) | 583 ms | **411 ms** | 486 ms |
| [Small + 8 × 1 MiB](bench/parallel-mixed.json) | **1,201 ms** | 1,637 ms | 1,280 ms |

[Full results and outliers](bench/README.md#two-complete-runs) · [Where the time went](bench/README.md#finding-the-bottleneck)

**Tested on itself.** Eight concurrent worktrees built from one dirty checkout kept nine different edits to the same file isolated. The [dogfood test](tests/dogfood.py) rebuilt and ran `btree` inside one of them. A separate stress run registered **80 worktrees in groups of 16**, mixing adds and conversions. Another checked **5,250 file hashes and link counts** across SHA-1 and SHA-256 repositories.

## Disk use

![Btrfs exclusive working-file extents after 16 four-KiB edits: 64 KiB for btree versus 64 MiB for Git, a ratio of 1 to 1,024.](art/rings.svg)

The [latest](bench/space.json) and [earlier](bench/confirmation.json) four-way storage runs agreed on every measurement. On the 64 MiB fixture, `btree` and git twig each used **64 KiB** of exclusive file data after 16 edits. Both Git configurations used **64 MiB**.

| Command | At creation | After edits | Median creation² |
| --- | ---: | ---: | ---: |
| `btree add PATH --linked` | 0 B | 64 KiB | 142 ms |
| `btree add PATH` | 0 B | 64 KiB | 155 ms |
| `btree wt add --detach PATH` | 0 B | 64 KiB | 980 ms |
| `git worktree add --detach PATH` | 64 MiB | 64 MiB | 259 ms |

² Separate four-round storage run, timed to command exit. The table measures exclusive **working-file extents**. Git files added another 8 KiB per checkout. Btrfs metadata and inline data aren't counted. **0 B does not mean a free checkout.** Editors that replace whole files may allocate more.

- **Compared with the [previous build](https://github.com/hffmnnj/bloodtrees/commit/bc3932a05382941d6ff50655cf5f3483e577b7d0):** storage stayed the same. In this paired test median linked creation went from 161.1 to 142.1 ms and independent creation from 185.3 to 155.2 ms.
- **Why is `wt add` slower?** It runs the full Git checkout, then compares and shares matching blocks. Use `add --linked` to share them from the start.
- **Renames:** 16 MiB moved to new paths, **0 B** of exclusive file data in both clone-first modes.
- **Different revisions:** two files differed by 260 KiB. Git allocated 2 MiB; both clone-first modes used **260 KiB**. In a [separate test with 64 scattered edits](bench/README.md#scattered-edits), the older version of a 16 MiB file used **256 KiB** with btree versus 16 MiB with Git and git twig.
- **Existing worktrees:** compacting a dirty Git checkout reduced its 64 MiB to **64 KiB** without replacing an inode or changing Git status.

[Storage samples](bench/linux-btrfs.json) · [Measurement details](bench/README.md) · [Benchmark script](bench/run.py)

## Estimate savings

On Linux Btrfs, run `btree space` from a primary or linked checkout. It compares the private blocks in your registered worktrees. It never applies changes.

```sh
btree space                              # tracked files
btree space --include-ignored            # also node_modules, target and build
btree space --repo ~/src/api --repo ~/src/web --under /var/tmp --json
```

`--under` filters **where the worktrees live**, not which files to check inside them. Repeat it to include multiple locations. Bloodtrees asks each repository for its worktrees rather than searching a shared temporary directory.

The estimate counts matching private allocations, not guaranteed free space. If a registration is stale or a comparison fails, the report flags the partial result and exits nonzero. [How the report works](bench/README.md#estimate-savings)

<details>
<summary>Make a chart without sharing your paths</summary>

This [two-worktree test](tests/space.py) predicted **11 MiB**. After compaction, the measured file extents shrank by exactly 11 MiB.

![Test fixture with 6 MiB of matching tracked blocks, 3 MiB of dependencies and 2 MiB of build outputs.](art/space.svg)

From the Bloodtrees source directory, use [LDC](https://github.com/ldc-developers/ldc) to draw your own report. The [renderer](art/space.d) only includes aggregate counts, never names or paths.

```sh
btree space --repo ~/src/api --include-ignored --json | ldc2 -run art/space.d > space.svg
```

</details>

## Pool existing worktrees

Two branches can share files that no longer exist on `main`. On Linux Btrfs, run this from the **primary checkout** to compare only the worktrees you name:

```sh
btree compact --pool ../review ../feature ../experiment          # read-only estimate
btree compact --pool ../review ../feature ../experiment --apply  # share matching blocks
```

| One primary and three worktrees | Unique file data |
| --- | ---: |
| Ordinary Git checkouts | 59.25 MiB |
| After comparing each with the primary | 35.25 MiB |
| After pooling the three worktrees | **17.08 MiB** |

Pooling saved another **51.6%** after primary-only compaction. The preview predicted 19,054,592 bytes. The measured reduction matched it exactly, including two files with private edits. [Reproduce this test](bench/README.md#pool-existing-worktrees) · [Raw measurements](bench/pool.json)

The primary is read-only. Earlier worktrees in the list can supply blocks to later ones. Git object IDs help find renamed files, but the kernel compares the actual bytes before sharing. Files keep their own inodes and edits. A preview estimates matching private blocks, **not guaranteed free space**. Snapshots and partially referenced extents can retain storage.

**Dependencies and builds are opt-in.** The default only checks tracked files. Each of these previews covers a separate set of ignored, untracked files:

```sh
btree compact --pool ../review ../feature --dependencies   # node_modules
btree compact --pool ../review ../feature --artifacts      # target
btree compact --pool ../review ../feature --artifacts=build  # build
```

The dependency pass finds renamed files across installs. Three test installations took **12 MiB before and 4 MiB + 4 KiB after**. The extra block held a local patch.

The `target` pass also compares Rust incremental caches that grew between builds. Six test graphs went from **13.50 MiB to 7.51 MiB**. The `build` pass finds duplicates in directories such as `app/build/classes`, even after a rename. Neither pass deletes files or treats another checkout's build as valid.

Pause builds and installs before adding `--apply`. Ignored-file modes start at 2 KiB. Nested paths count once: `node_modules` takes priority over `target`, then `build`. All modes skip symlinks, hard links, inline data, compressed destination mappings and blocks already shared. If a file becomes unavailable, earlier matches may already have been shared.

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

Clone-first `add` starts detached unless you pass `--branch`. It uses Git's no-checkout plumbing rather than the normal post-checkout hook sequence. Choose a new directory outside the source, with an existing parent.

```sh
btree add ../fix HEAD~2 --branch fix
btree add ../api --linked --only api --only shared
btree add ../portable --copy
```

`--only` selects Git sparse cones, including root files. `--copy` disables working-file cloning. In an independent checkout, `origin` points to the local source. Bring a branch back with `git fetch ../fix fix` and inspect `git log HEAD..FETCH_HEAD`.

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

```sh
btree run -- cargo build
btree status
btree compact --build --against ../other --apply   # Linux, retain both builds
btree clean                                        # preview
btree clean --apply                                # remove recorded outputs
```

`run` directs Cargo targets, Go's build cache, Python bytecode and `BLOODTREES_OUT` into the checkout's own Git admin directory. Tools that ignore those settings keep their usual paths. Build compaction compares bytes, never reuses one branch’s cached result as valid for another, and counts Cargo's internal hard links once.

In a Cargo smoke test on Btrfs, a debug executable with two names went from **4,489,216 exclusive bytes to 8,192**. Its SHA-256 stayed the same. Cleaning that checkout left the other executable runnable.

Cleanup checks identity, size and timestamps against a manifest. It leaves unrelated files, changed outputs, symlinks, empty `.lock` files and directories alone. Locks keep managed builds and cleanup apart. Don't keep valuable files there: Git can retire the whole admin directory with the worktree.

## Platforms

| System | Clone-first sharing | In-place compaction |
| --- | --- | --- |
| Linux | Btrfs, reflink-enabled XFS and other `FICLONE` volumes | `FIDEDUPERANGE` |
| macOS | APFS via `fclonefileat` | No |
| Windows | ReFS whole clusters, with a private tail | No |

Use the same volume. Typical ext4 and NTFS setups or cross-volume checkouts may need copies. Sparse cones still save space. Native Linux was tested; the Windows executable ran under Wine and the macOS arm64 binary was cross-linked. **Native APFS and ReFS savings remain unverified.** Use trusted repositories and UTF-8 paths for custom operations.

<details>
<summary>How sharing works</summary>

![Editing one shared block gives file A a private copy. File B keeps the original.](art/sharing.svg)

A missing path triggers a lookup by Git object ID. The source index is a hint, not proof. Git checks attributes first, so files that need conversion never enter the cloning pool. On Linux, up to eight workers stream private filenames to Git for verification. Git can hash the first copy while the same worker clones the next file.

On Linux, `btree` looks up neighboring source files through one open directory instead of walking the same path for each file. When it opens a file for cloning, it checks the path again without following symlinks on kernels with `openat2`. It rechecks each private copy after Git hashes it, then publishes verified siblings with one directory rename when possible. It never replaces a destination name. Directories with default ACLs or inherited group settings use Git's own checkout.

On Btrfs, some detached `HEAD` checkouts can start cloning while Git registers the worktree. The copies stay private. If the first listing disagrees with the pinned commit, a filter applies, or the source has local edits, `btree` falls back to the regular checkout path. [How this is tested](tests/pipeline.py)

New files get fresh timestamps. Backdating them can make a same-size edit invisible to Git if an editor restores the prior modification time. Git still owns the index and checks for those edits before removal.

Btrfs can store small files directly in metadata. For full trees of at least 256 paths, `btree` uses target blob sizes to send files below 2 KiB to Git. This is a heuristic, not a measurement of the volume's inline limit. On Linux, batches without attributes can run in up to eight parallel Git checkout processes.

On Linux Btrfs, when a same-size file differs, btree can patch a private clone with the changed 4 KiB blocks from Git. The file stays unnamed until those writes finish. Git verifies its full blob ID before publication. This path covers untransformed files from 256 KiB through 16 MiB. Other files can still share blocks after Git checks them out.

Live compaction never patches your files. It compares up to eight tracked files at a time, groups matching blocks into runs, and asks the kernel to verify them again before sharing them in place.

</details>

[Blood source](checkout.blood) · [Early cloning](pipeline.blood) · [Native adapter](native/clone.c) · [Self-hosting test](tests/dogfood.py) · [Illustrations](art/draw.d) · [Field test](art/field.d) · [Replay](art/race.d)
