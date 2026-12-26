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

**Six worktrees created, 96 files edited and restored, six clean worktrees removed.** On a 64 MiB Linux Btrfs fixture, `btree add --linked` finished first in all six rounds. It took **29% less time than Git** and **41% less than git twig** overall.

![Replay of six measured checkout cycles: btree 2.34 seconds, Git 3.28 seconds, git twig 3.96 seconds.](art/race.gif)

| Tool | Create | Ready¹ | Remove | All six cycles |
| --- | ---: | ---: | ---: | ---: |
| **btree** | **86 ms** | **304 ms** | 79 ms | **2.34 s** |
| Git | 267 ms | 483 ms | **67 ms** | 3.28 s |
| git twig | 340 ms | 555 ms | 80 ms | 3.96 s |

¹ Ready includes creation **and the first `git status`**. Stage columns are medians. Totals include the edits and restores. Git had the quickest median removal. Each tool ran on the same 64 MiB revision, in all six possible orders. These are measured results on one host, not a universal ranking.

[Every timing](bench/race.json) · [How to reproduce](bench/README.md) · [Race script](bench/race.py)

### What happens with smaller files?

![Six-cycle results on Btrfs. btree finished first on the large, small and mixed fixtures. Git finished first on medium files.](art/field.svg)

`btree` took **696 ms** for the [small-file race](bench/small.json), versus Git's 795 ms. On the [mixed tree](bench/mixed.json), it cloned all eight 1 MiB files and let Git write the tiny ones. The total was close: **1.087 s vs 1.110 s**, with three round wins apiece.

**Where Git won:** On [128 × 32 KiB files](bench/medium.json), sharing and verifying the files took 515 ms across six cycles versus Git's 461 ms. If you prefer speed to sharing, `btree add PATH --linked --copy` took [458 ms vs Git's 479 ms](bench/medium-copy.json) in a separate run. On [tmpfs](bench/tmpfs.json), which rejected reflinks, Git and btree were within 3 ms across all six cycles.

**Tuned Git is a strong alternative.** With [four checkout workers and a lower parallelism threshold](bench/parallel.json), Git won a separate 64 MiB race in 2.31 s against btree's 2.74 s and stock Git's 3.68 s. The tuned checkout writes independent copies.

**Tested on itself.** Eight concurrent worktrees built from one dirty checkout kept nine different edits to the same file isolated. The [dogfood test](tests/dogfood.py) rebuilt and ran `btree` inside one of them. A separate multi-batch stress run checked **5,250 file hashes and link counts** across SHA-1 and SHA-256 Git repositories.

## Disk use

![Btrfs exclusive working-file extents after 16 four-KiB edits: 64 KiB for btree versus 64 MiB for Git, a ratio of 1 to 1,024.](art/rings.svg)

| Command | At creation | After edits | Median creation² |
| --- | ---: | ---: | ---: |
| `btree add PATH --linked` | 0 B | 64 KiB | 97 ms |
| `btree add PATH` | 0 B | 64 KiB | 108 ms |
| `btree wt add --detach PATH` | 0 B | 64 KiB | 340 ms |
| `git worktree add --detach PATH` | 64 MiB | 64 MiB | 269 ms |

² Separate four-round storage run, timed to command exit. The table measures exclusive **working-file extents**. Git files added another 8 KiB per checkout. Btrfs metadata and inline data aren't counted. **0 B does not mean a free checkout.** Editors that replace whole files may allocate more.

- **Compared with the [previous build](https://github.com/hffmnnj/bloodtrees/commit/1eaa4df21bce141516513c0ceca57df6f3d0c3ba):** median linked creation fell from 132 to 97 ms. Independent creation fell from 147 to 108 ms.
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

A missing path triggers a lookup by Git object ID. The source index is a hint, not proof. Up to four workers make private clones and up to eight Git processes verify them against the requested blobs before publication. Git fills its stat cache on first use for untransformed checkouts.

Btrfs can store small files directly in metadata. For full trees of at least 256 paths, `btree` uses the target blob sizes to send files below 2 KiB to Git's parallel checkout instead of cloning them individually. This is a heuristic, not a measurement of the volume's inline limit. Git also handles fallback copies and checkout transforms.

On Linux, the kernel can compare and share matching regions down to 4 KiB even when files differ. It checks large ranges first and bounds the number of comparisons. Live compaction compares up to eight tracked files at a time without replacing them.

</details>

[Blood source](checkout.blood) · [Native adapter](native/clone.c) · [Self-hosting test](tests/dogfood.py) · [Illustrations](art/draw.d) · [Field test](art/field.d) · [Replay](art/race.d)
