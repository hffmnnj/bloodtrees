![bloodtrees](art/hero.svg)

**Git worktrees that share disk blocks, not edits.** Open a second branch in your editor, run a build, or give an agent its own repository. The files are ordinary files. No daemon, mount, or editor plugin.

```sh
btree add ../review --linked --branch review    # a registered Git worktree
btree add ../experiment --branch main           # independent, even on the same branch
btree wt list                                   # visible to Git and your IDE
```

`btree` is short for `bloodtrees`. Both names accept every command.

[Install](#install) · [Benchmarks](#the-race) · [Switch from Git](#switch-from-git) · [Convert](#convert-a-checkout) · [Builds](#builds) · [Platforms](#platforms)

## The race

**Six worktrees created, 96 files edited and restored, six clean worktrees removed.** On a 64 MiB Linux Btrfs fixture, `btree add --linked` finished first in all six rounds. It took **35% less time than Git** and **47% less than git twig** overall.

![Replay of six measured checkout cycles: btree 2.07 seconds, Git 3.17 seconds, git twig 3.92 seconds.](art/race.gif)

| Tool | Create | Ready¹ | Remove | All six cycles |
| --- | ---: | ---: | ---: | ---: |
| **btree** | **68 ms** | **281 ms** | 78 ms | **2.07 s** |
| Git | 265 ms | 476 ms | **67 ms** | 3.17 s |
| git twig | 341 ms | 554 ms | 79 ms | 3.92 s |

¹ Ready includes creation **and the first `git status`**. Stage columns are medians. Totals include the edits and restores. Git had the quickest median removal. Each tool ran on the same 64 MiB revision, in all six possible orders. These are measured results on one host, not a universal ranking.

[Every timing](bench/race.json) · [How to reproduce](bench/README.md) · [Race script](bench/race.py)

### Seven comparisons, 42 rounds

![Six-cycle Btrfs results. btree had the shortest total on large, small, medium and mixed files.](art/field.svg)

`btree` had the shortest total in **7 of 7 comparisons** and won **39 of 42 individual rounds** on this host. The [small-file race](bench/small.json) took 663 ms versus Git's 723 ms. On the [mixed tree](bench/mixed.json), `btree` cloned all eight 1 MiB files and let Git write the tiny ones.

| Workload | btree | Fastest rival | btree rounds won |
| --- | ---: | ---: | ---: |
| [128 × 32 KiB, Btrfs](bench/medium.json) | 460 ms | Git · 479 ms | 5/6 |
| [Same files, forced copies](bench/medium-copy.json) | 449 ms | Git · 484 ms | 6/6 |
| [Same files, tmpfs](bench/tmpfs.json) | 381 ms | Git · 423 ms | 6/6 |
| [64 MiB, four Git checkout workers](bench/parallel.json) | 2.367 s | Tuned Git · 2.433 s | 5/6 |

The tuned Git result was close: **2.7%** separated the six-cycle totals. Git won that comparison in the [previous run](https://github.com/hffmnnj/bloodtrees/blob/94a0ba1f66d0a2e9967dbe6c399a91ce35310e9d/bench/parallel.json). Neither `--copy` nor the tmpfs fallback shared working-file blocks.

**Tested on itself.** Eight concurrent worktrees built from one dirty checkout kept nine different edits to the same file isolated. The [dogfood test](tests/dogfood.py) rebuilt and ran `btree` inside one of them. A separate multi-batch stress run checked **5,250 file hashes and link counts** across SHA-1 and SHA-256 Git repositories.

## Disk use

![Btrfs exclusive working-file extents after 16 four-KiB edits: 64 KiB for btree versus 64 MiB for Git, a ratio of 1 to 1,024.](art/rings.svg)

| Command | At creation | After edits | Median creation² |
| --- | ---: | ---: | ---: |
| `btree add PATH --linked` | 0 B | 64 KiB | 87 ms |
| `btree add PATH` | 0 B | 64 KiB | 109 ms |
| `btree wt add --detach PATH` | 0 B | 64 KiB | 317 ms |
| `git worktree add --detach PATH` | 64 MiB | 64 MiB | 267 ms |

² Separate four-round storage run, timed to command exit. The table measures exclusive **working-file extents**. Git files added another 8 KiB per checkout. Btrfs metadata and inline data aren't counted. **0 B does not mean a free checkout.** Editors that replace whole files may allocate more.

- **Compared with the [previous build](https://github.com/hffmnnj/bloodtrees/commit/94a0ba1f66d0a2e9967dbe6c399a91ce35310e9d):** median linked creation fell from 96 to 87 ms. Independent creation fell from 118 to 109 ms.
- **Renames:** 16 MiB moved to new paths, **0 B** of exclusive file data in both clone-first modes.
- **Different revisions:** two files differed by 260 KiB. Git allocated 2 MiB; both clone-first modes used **260 KiB**.
- **Existing worktrees:** compacting a dirty Git checkout reduced its 64 MiB to **64 KiB** without replacing an inode or changing Git status.

[Storage samples](bench/linux-btrfs.json) · [Measurement details](bench/README.md) · [Benchmark script](bench/run.py)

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

## Switch from Git

| If you want… | Use | What owns the checkout |
| --- | --- | --- |
| Git’s flags, hooks and branch rules | `btree wt add -b fix ../fix` | Native Git, then optional Linux compaction |
| Shared refs with less copying up front | `btree add ../fix --linked` | Registered Git worktree |
| Independent branches and index | `btree add ../fix --branch fix` | Separate repository |

`btree worktree` and `btree wt` forward the original arguments, streams and exit code to your installed Git. `btree git` accepts the full Git command line, including `-C` and `-c`. Set `BLOODTREES_MODE=worktree` to use `btree` itself in place of `git worktree`.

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

**Already have a large worktree?** On supported Linux filesystems, run `btree compact` in the linked checkout to preview, then `btree compact --apply`. Use `--against PATH` to choose another source. Matching-byte counts include data already shared.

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

A missing path triggers a lookup by Git object ID. The source index is a hint, not proof. Up to four workers make private clones while Git checks checkout attributes. Up to eight Git processes verify the clones against the requested blobs. Git fills its stat cache on first use for untransformed checkouts.

On Linux, `btree` can publish a group of verified siblings with a single directory rename. It rechecks the private files after hashing, rejects unexpected entries and never replaces a destination name. If Git already created the directory for other files, `btree` publishes the verified files individually.

Btrfs can store small files directly in metadata. For full trees of at least 256 paths, `btree` uses the target blob sizes to send files below 2 KiB to Git's parallel checkout instead of cloning them individually. This is a heuristic, not a measurement of the volume's inline limit. Git also handles fallback copies and checkout transforms.

On Linux, the kernel can compare and share matching regions down to 4 KiB even when files differ. It checks large ranges first and bounds the number of comparisons. Live compaction compares up to eight tracked files at a time without replacing them.

</details>

[Blood source](checkout.blood) · [Native adapter](native/clone.c) · [Self-hosting test](tests/dogfood.py) · [Illustrations](art/draw.d) · [Field test](art/field.d) · [Replay](art/race.d)
