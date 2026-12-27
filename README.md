<picture>
  <source media="(max-width: 600px)" srcset="art/press/cover-tall.webp">
  <img src="art/press/cover-wide.webp" alt="Bloodtrees: Git worktrees that share disk blocks, not edits. Separate red maple trees stand above ground and share one root system below. One tree has a single gold cluster: one private edit.">
</picture>

<p align="center"><strong>Give every branch its own directory without paying for every copy.</strong><br>
Bloodtrees creates ordinary Git checkouts that share unchanged disk blocks on supported filesystems.<br>
Edit one, build in another, and let your agents work in parallel. No daemon or mount.</p>

<p align="center">
<a href="https://github.com/hffmnnj/bloodtrees/releases/latest"><strong>Download Bloodtrees</strong></a> ·
<a href="#install">Install with a package manager</a> ·
<a href="art/lifecycle.gif">Watch the race</a> ·
<a href="LICENSE">MIT</a>
</p>

**We cut 25.06 GiB of file data from 58 existing worktrees.** Fifty-three had local changes. Every checkout stayed in place. We checked 637,817 file contents along the way. [Read the field report](bench/field.md)

| Linux Btrfs workload | Before | With Bloodtrees |
| --- | ---: | ---: |
| [Check out and build Bloodtrees itself](bench/field.md#building-bloodtrees-itself) | 7.13 MiB added by Git | **1.22 MiB** |
| [Four Cargo builds](#compress-existing-builds) | 320.33 MiB | **30.95 MiB** |
| [Four TypeScript installs](#when-dependencies-outweigh-the-source) | 93.40 MiB | **5.06 MiB** |

These are separate measurements of file data with compression and sharing enabled. Try a new worktree from any trusted Git repository:

```sh
btree add ../fix --linked --branch fix
git -C ../fix status
```

Already have worktrees on Linux Btrfs? Run `btree space` to preview savings without changing files. For an independent repository with its own refs, use `btree add ../experiment`.

<p align="center">
<a href="#install">Install</a> ·
<a href="#the-race">The race</a> ·
<a href="#disk-use">Disk use</a> ·
<a href="#switch-from-git">Switch from Git</a> ·
<a href="#convert-a-checkout">Convert</a> ·
<a href="#estimate-savings">Estimate</a> ·
<a href="#pool-existing-worktrees">Pool</a> ·
<a href="#builds">Builds</a> ·
<a href="#platforms">Platforms</a>
</p>

`btree` is short for `bloodtrees`. Both names accept every command. It is written in [Anomaly Blood](https://github.com/anomalyco/blood).

## The race

<picture>
  <source media="(max-width: 600px)" srcset="art/press/race-tall.svg">
  <img src="art/press/race-wide.svg" alt="Plate I. Create, edit, restore and remove, six cycles per tool on one time axis, replayed at real speed. A small maple appears as each checkout becomes ready. btree finishes in 1.76 seconds, Git in 3.07 and git twig in 3.67.">
</picture>

**Six worktrees created, 96 files edited and restored, six clean worktrees removed in 1.76 seconds.** On a 64 MiB Linux Btrfs fixture, the full cycle with `btree add --linked` took **42.6% less time than stock Git** and **52.0% less than git twig**.

| Tool | 6 cycles | Create<br>ms | Ready<br>ms | Remove<br>ms |
| --- | ---: | ---: | ---: | ---: |
| **btree** | **1.76 s** | **46** | **259** | **24** |
| Git | 3.07 s | 260 | 470 | 41 |
| git twig | 3.67 s | 326 | 537 | 52 |

Ready includes creation **and the first `git status`**. Stage columns are medians. The plate replays the measured phases back to back, restores included, without the validation gaps. Git handled every removal. We ran all six orders and kept every sample. With reduced motion turned on, you see the finished chart.

**Bloodtrees won 8 of 10 comparisons and 46 of 60 rounds.** In this synthetic suite the [measured build](https://github.com/hffmnnj/bloodtrees/tree/e89582aa25a1362ac3f7101744870b47443e497a) beat stock Git in all ten comparisons and git twig in all six they ran together. Four-worker Git won two of four, by 700 ms on large files and 3.3 ms on small files. Stock Git was also quicker on [our own source tree](bench/field.md#building-bloodtrees-itself).

[GIF with live counts](art/lifecycle.gif) · [Raw timings](bench/lifecycle.json) · [All ten races and outliers](bench/README.md#ten-lifecycle-comparisons) · [Where the time went](bench/README.md#finding-the-bottleneck) · [Reproduce](bench/README.md)

<details>
<summary>Switching revisions: speed, memory and disk use</summary>

**Starting from a commit ID.** For 32 files of 128 KiB each, `btree` reached first status in **29.80 ms**, down from 35.82 ms. Four-worker Git took 31.77 ms. Bloodtrees needed no private working-file blocks, versus Git's 4 MiB. Git won eight of the 14 timing comparisons, including the smallest checkouts. [All 252 checkouts](bench/README.md#small-linked-checkouts)

**Bloodtrees’ own history.** On [three real revisions](bench/README.md#checking-out-bloodtrees-itself), time through first status fell **30–33%** and peak single-process memory fell **39–62%** from the previous build. The most distant revision needed 532 KiB of private file data instead of Git’s 4,576 KiB. Four-worker Git was faster on all three.

**Same names, different files.** After 32 assets traded places, `btree` found all [32 MiB under new names](bench/README.md#when-filenames-get-reused). The older checkout needed **0 B of private file data** and was ready in 159 ms, compared with 167 ms for four-worker Git. Git was faster on the other three cases. When one asset was missing, only its 1 MiB needed new blocks.

**New directory, new content.** We moved 64 files and changed one 4 KiB block in each. The older revision needed **256 KiB instead of 4 MiB**. That saved disk at the cost of time: 62 ms to first status versus 32 ms for four-worker Git. [All 108 checkouts](bench/README.md#moving-a-directory-and-editing-its-files)

**Packed repositories.** On [3,105 paths](bench/README.md#packed-repositories), the largest process used **7,218 KiB instead of 29,788 KiB** during creation. For [two copies of a new 16 MiB file](bench/README.md#large-copies-in-packed-repositories), peak memory fell **80.5%**, from 37,898 to 7,394 KiB. With an edited source, the two copies needed just 4 KiB of new file data. Git finished sooner.

**One local edit.** A new linked checkout of 161 files took **34 ms instead of 114 ms** through first status, using **4 KiB** of private file data. Tuned Git took 35 ms and used 4 MiB. Git was faster on five of eight workloads. [All 144 checkouts](bench/README.md#keeping-verified-files-when-the-source-is-dirty)

**80 changed files, one packed repository.** Reusing Git readers cut creation time from 74 to 55 ms. Through first status, Git was faster: 104 vs 124 ms. Bloodtrees used **2,880 vs 20,800 KiB** of private file data, and its largest process peaked at **11.6 vs 41.6 MiB** during creation. [Loose and packed repositories](bench/README.md#reusing-git-readers)

In an earlier run with 12 of 32 files changed, `btree` was ready in **166 ms with 432 KiB of private file data**. Git took 240 ms and used 32,896 KiB. Git won five of the eight ready-time comparisons, including all three single-file revision changes. [Samples and method](bench/README.md#streaming-large-files)

</details>

**Tested on itself.** Eight concurrent worktrees built from one dirty checkout kept nine edits to the same file isolated. The [dogfood test](tests/dogfood.py) rebuilt and ran `btree` inside one of them. A separate stress run registered **80 worktrees in groups of 16**, mixing adds and conversions. Another checked **5,250 file hashes and link counts** across SHA-1 and SHA-256 repositories.

## Disk use

<picture>
  <source media="(max-width: 600px)" srcset="art/press/blocks-tall.svg">
  <img src="art/press/blocks-wide.svg" alt="Plate II. One square is 256 KiB. Unique file data in a primary checkout and three worktrees: 59.25 MiB with Git worktrees, 35.25 MiB compared with the primary, 17.08 MiB pooled together.">
</picture>

**59.25 MiB → 17.08 MiB** of unique file data across a primary checkout and three worktrees. In this [Linux Btrfs test](bench/pool.json), comparing each checkout with the primary saved 24 MiB. Letting branches share with one another saved another 18.17 MiB.

That’s **71.2% less file data**, counting the original files too. The measurement counts the union of file extents, not the size of the repository or the change in free disk space. [Reproduce the test](bench/README.md#pool-existing-worktrees)

**Builds can outweigh the source.** Four Cargo debug builds went from **320.33 to 30.95 MiB** on disk, with debug information and incremental caches intact. [How to compress and share builds](#compress-existing-builds)

### What an edit costs

<picture>
  <source media="(max-width: 600px)" srcset="art/press/edit-tall.svg">
  <img src="art/press/edit-wide.svg" alt="Plate III. Two files share their blocks; editing one gives it a single new block. After 16 small edits in a 64 MiB checkout, Git held 64 MiB of private file data while git twig and btree each held 64 KiB.">
</picture>

Two files can point to the same blocks without being hard links. Edit the third block of the file in `review` and only that file gets new data. The one in `main` stays unchanged.

On a [64 MiB checkout](bench/space.json), we edited 16 files in place, 4 KiB each. **Git used the whole 64 MiB. `btree` and git twig each used 64 KiB.**

**What if the edit moves everything after it?** When switching revisions, Bloodtrees can share the rest of the file at a new offset. In a 4 MiB binary, **inserting 64 KiB cost 64 KiB of private file data. Removing 64 KiB cost zero.** A one-byte insertion broke alignment and needed 3,592 KiB. Git was faster on all three. [All 108 checkouts](bench/README.md#shifted-blocks-and-holes)

**Same size, different order.** When [neighboring 128 KiB sections traded places](bench/README.md#moving-sections-without-changing-file-size), Bloodtrees shared all 4 MiB instead of writing another copy. Finding the matches added 3.35 ms to the previous build’s median checkout time. Four-worker Git was faster.

<details>
<summary>Exact measurements, shifted blocks, renames and revisions</summary>

| Command | At creation | After edits | Median creation |
| --- | ---: | ---: | ---: |
| `btree add PATH --linked` | 0 B | 64 KiB | 142 ms |
| `btree add PATH` | 0 B | 64 KiB | 155 ms |
| `btree wt add --detach PATH` | 0 B | 64 KiB | 980 ms |
| `git worktree add --detach PATH` | 64 MiB | 64 MiB | 259 ms |

Separate [four-round storage run](bench/linux-btrfs.json), timed to command exit. Unlike Plate II, this counts **exclusive working-file extents in the new checkout**. Git files added another 8 KiB per checkout. Btrfs metadata and inline data aren't counted. **0 B does not mean a free checkout.** Editors that replace whole files may allocate more.

| Older revision, 4 MiB file | Git | Before shifted clones | `btree` now |
| --- | ---: | ---: | ---: |
| Insert 64 KiB | 4,164 KiB | 3,656 KiB | **64 KiB** |
| Remove 64 KiB | 4,100 KiB | 3,592 KiB | **0** |
| Insert one byte | 4,100 KiB | 3,592 KiB | 3,592 KiB |
| Replace all data | 4,100 KiB | 4,100 KiB | 4,100 KiB |

- `wt add` runs a full Git checkout, then shares matching blocks. `add --linked` shares from the start.
- **Renames:** 16 MiB moved to new paths, **0 B** of exclusive file data in both clone-first modes.
- **Move and edit:** What if every package has a file called `index.bin`? After moving the whole folder and editing one block in each of [64 packages](bench/README.md#when-every-package-uses-the-same-filename), the older checkout needed **256 KiB instead of 4 MiB**. Git was faster.
- **16 copies of a 1 MiB file.** Git stored 16 MiB. Starting from an empty directory, Bloodtrees stored [one copy](bench/README.md#repeated-files-on-a-new-branch). Starting with a moved file that differed by one block, it needed [**4 KiB of new file data across all 16 copies**](bench/README.md#one-repair-for-many-copies). You can edit each one independently.
- **Different revisions:** two files differed by 260 KiB. Git allocated 2 MiB; both clone-first modes used **260 KiB**. In a [separate test with 64 scattered edits](bench/README.md#scattered-edits), the older version of a 16 MiB file used **256 KiB** with btree versus 16 MiB with Git and git twig. Git was faster.
- **Files that grew or shrank:** streaming avoided writing a full 16 MiB file before sharing it. Linux counted **98% fewer output blocks** than the previous build. On a clean 32 MiB file, peak memory for the largest process fell from 36.1 to 5.8 MiB. [All 144 runs](bench/README.md#streaming-large-files)
- **Small files with new headers:** 128 files gained a 4 KiB header each. Checking out the old revision went from **4 MiB private to 0 B** and from **124 ms to 56 ms** through first status. Four-worker Git took 35 ms and wrote the full 4 MiB. [All 108 checkouts](bench/README.md#small-files-with-changed-blocks)
- **Existing worktrees:** compacting a dirty Git checkout reduced its 64 MiB to **64 KiB** without replacing an inode or changing Git status.

[Measurement details](bench/README.md) · [Benchmark script](bench/run.py)

</details>

### When dependencies outweigh the source

On Linux Btrfs, use `--zstd` when creating a checkout. New files inherit compression, even when a package manager or compiler writes directly into the tree.

```sh
btree add ../web --linked --zstd
```

In a [TypeScript build](bench/README.md#typescript-checkouts), the original source, a worktree, a private copy of TypeScript and the outputs after an edit used **29.65 MiB with Git, 28.11 MiB with `--linked` and 7.55 MiB with `--linked --zstd`**. The files matched byte for byte. A package manager that already shares dependencies can change that comparison.

**Already installed?** Four private copies of [TypeScript 6.0.3](bench/README.md#compress-installed-dependencies) used **93.40 MiB** in `node_modules` alone. Sharing identical blocks took that to **23.57 MiB**. Compressing first, then sharing what was left, took it to **5.06 MiB**. All four compilers still ran independently.

```sh
# From the primary checkout. Both commands preview only.
btree compact --zstd --dependencies --small-files ../review ../feature
btree compact --pool --dependencies ../review ../feature
```

Pause installers, editors and builds before adding `--apply`. Apply compression **first**, then preview pooling again. Compression skips already shared data. Neither pass follows symlinks or changes hard-linked package caches.

### Browser bundles and source maps

Four worktrees, each with a different local edit, produced **15.14 MiB** of browser bundles and source maps. Sharing matching blocks took that to **6 MiB**. Compressing and reusing identical files took it to **784 KiB**. [The Bun build](bench/README.md#browser-bundles-and-source-maps) checked all six entry points per checkout before and after.

```sh
# From the primary checkout, preview web outputs only
btree compact --zstd --web --small-files ../review ../feature
```

`--web` selects [static file types](bench/README.md#browser-bundles-and-source-maps) ignored by Git in `dist`, `.next`, `.svelte-kit`, `.nuxt`, `.output`, `.vite` and `.astro`. It skips tracked files, symlinks, hard links and anything inside `node_modules`, `target` or `build`. Stop writers and inspect the preview before adding `--apply`.

## Install

Requires **Git 2.37+**. Choose a [release archive](https://github.com/hffmnnj/bloodtrees/releases/latest) or a package manager. Both command names are included. For a manual install, verify the archive against [SHA256SUMS](https://github.com/hffmnnj/bloodtrees/releases/latest/download/SHA256SUMS) and extract both executables into a directory on your `PATH`.

| Download | Requirements | Tested on |
| --- | --- | --- |
| [Linux x64](https://github.com/hffmnnj/bloodtrees/releases/latest/download/bloodtrees-linux-x64.tar.gz) | glibc 2.34+, x86-64-v3 | Native Linux |
| [macOS arm64](https://github.com/hffmnnj/bloodtrees/releases/latest/download/bloodtrees-macos-arm64.tar.gz) | Apple Silicon, macOS 15+ | Cross-compiled only |
| [Windows x64](https://github.com/hffmnnj/bloodtrees/releases/latest/download/bloodtrees-windows-x64.zip) | x86-64-v3 | Wine with Git for Windows |

**Homebrew** · macOS or Linux

```sh
brew tap hffmnnj/bloodtrees https://github.com/hffmnnj/bloodtrees.git
brew install hffmnnj/bloodtrees/bloodtrees
```

**Scoop** · Windows PowerShell

```powershell
scoop bucket add bloodtrees https://github.com/hffmnnj/bloodtrees.git
scoop install bloodtrees/bloodtrees
```

**npm** · Node.js 18+

Download the [v0.1.0 npm tarball](https://github.com/hffmnnj/bloodtrees/releases/download/v0.1.0/bloodtrees-0.1.0.tgz) and run this in the download directory. Both commands and all three native builds are included. There’s no postinstall download.

```sh
npm install -g ./bloodtrees-0.1.0.tgz
```

If the [npm registry](https://www.npmjs.com/package/bloodtrees) lists `0.1.0`, you can also use `npm install -g bloodtrees@0.1.0`. The `0.0.0-stage` placeholder has no CLI.

Run `btree --version` to check the install. See [platforms](#platforms) for filesystem requirements.

<details>
<summary>Build from source · Linux or macOS</summary>

To build from source, install [Anomaly Blood 0.0.23](https://github.com/anomalyco/blood/releases/tag/v0.0.23) and its [host toolchain](https://github.com/anomalyco/blood/tree/v0.0.23#get-started). From the repository root on Linux or macOS:

```sh
blood build -o ./bloodtrees
mkdir -p "$HOME/.local/bin"
install -m 755 ./bloodtrees "$HOME/.local/bin/bloodtrees"
ln -s bloodtrees "$HOME/.local/bin/btree"
btree --help
```

Keep the symlink outside the source directory. Blood rejects symlinks when loading a package. Make sure `~/.local/bin` is on your `PATH`. On upgrades, replace only `bloodtrees`.

</details>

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

`btree worktree` and `btree wt` are a 1:1 wrapper over native Git worktrees: they forward the original arguments, streams and exit code to your installed Git. `btree git` accepts the full Git command line, including `-C` and `-c`. Set `BLOODTREES_MODE=worktree` to use `btree` itself in place of `git worktree`.

On Linux, `wt add` lets Git finish the checkout and hooks before sharing matching blocks. It needs room for the full checkout first. In [72 tests with numbered assets](bench/README.md#native-git-and-rotated-assets), rotating 32 MiB of files left **0 B of private file data**. Even [moving 128 packages and adding a header to each file](bench/README.md#moving-packages-after-a-native-git-checkout) left **0 B private** when checking out the older revision. Stock Git was faster. Choose `add --linked` to share from the start.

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
btree add ../api --linked --only api --only shared --compact-index
btree add ../portable --copy
```

`--only` selects Git sparse cones, including root files. Without it, a linked checkout honors the sparse selection Git inherits from the caller. `--copy` disables working-file cloning. In an independent checkout, `origin` points to the local source. Bring a branch back with `git fetch ../fix fix` and inspect `git log HEAD..FETCH_HEAD`.

**Working on the UI and need the API?** Run the `--linked --only` example above from your UI worktree. If the API files are missing there, Bloodtrees can share tracked files from the primary without expanding yours. On Btrfs, [48 MiB of API files needed 0 B of private file data](bench/README.md#switching-sparse-cones). Even with an extra 4 KiB header in each of 128 files in the primary, [the requested version shared all 4 MiB](bench/README.md#when-a-sparse-donor-has-local-edits). Tuned Git reached first status faster in both tests.

**Large repository?** `--compact-index` asks Git to compress repeated path prefixes with index v4. With `--only`, Git also represents excluded directories with one entry each. On a [65,569-path fixture](bench/README.md#compact-indexes), the same 257 files needed **44 KiB instead of 8,752 KiB** of private index data. Expand later with `git -C ../api sparse-checkout add docs`. Omit the flag if your tools require a full index or use `core.splitIndex` with sparse cones.

If you set `GIT_INDEX_VERSION`, unset it or choose `4` before using `--compact-index`. The flag doesn't change your default Git index version.

`add --zstd` sets a persistent Btrfs property on the **new checkout and its private Bloodtrees directory**. Cloned blocks stay shared. New files, including managed builds, inherit the policy. Btrfs decides what to compress. Files moved or linked in from elsewhere keep their original policy. No root access is needed. Use Linux Btrfs with anonymous file support and no inherited group or default ACL rules. Linked checkouts need private Git administration too. If `core.sharedRepository` enables group access, omit `--zstd`.

## Convert a checkout

Run inside the checkout to convert. Preview first. **The original stays in place.**

```sh
btree convert --to standalone ../solo
btree convert --to standalone ../solo --apply

cd ../solo
btree convert --to worktree ../linked --repo ../project --branch imported --compact-index --apply
```

Conversion carries the commit, staged snapshot, unstaged edits, deletions, symlinks and nonignored untracked files. It won't reset an occupied or divergent branch. Choose a fresh `--branch` or `--detach`.

**Keep the new index small.** In either direction, `--compact-index` asks Git to use v4 for the new checkout only. On [2,082 working paths](bench/README.md#converting-a-dirty-checkout), it cut private index data from **284 KiB to 152 KiB**. The measured 8 MiB of working files shared all their blocks with the source, with or without the flag.

<details>
<summary>Ignored files and conversion limits</summary>

`--include-ignored` can bring secrets and build caches with it. It copies `.git/info/exclude` into an independent repository, but never changes the primary's rules for a linked checkout. Different ignored paths stop conversion before copying working files.

Local configuration, hooks, stashes and reflogs aren't migrated. Pause edits during conversion. Bloodtrees compares the copied bytes and link targets, then rechecks file metadata, Git state and branch identity. These checks don't lock out editors. A failed or interrupted conversion may leave a partial destination or registration. Inspect it and `git worktree list` before retrying.

Sparse or conflicted source indexes, active Git operations, submodules, intent-to-add and borrowed object stores are refused. If `--repo` has its own sparse selection, conversion disables inherited rules only in the new worktree. This requires Git's worktree-specific configuration.

</details>

**Only one worktree?** On supported Linux filesystems, run `btree compact` in the linked checkout to [preview candidate pairs](bench/README.md#previewing-one-linked-checkout), then `btree compact --apply`. With different revisions it also looks for moved files in the primary checkout. `--against PATH` chooses a different directory and only compares matching names. Unlike [pool mode](#pool-existing-worktrees), this command can count bytes already shared.

## Estimate savings

On Linux Btrfs, run `btree space` from a primary or linked checkout. It compares the private blocks in your registered worktrees. It never applies changes.

If an index lists more than you have on disk, the scanner discards missing paths as Git lists them. With [131,072 tracked paths and 512 files present](bench/README.md#scanning-a-full-index), the median preview fell from **770 to 167 ms**. With all 4,096 files present in a smaller checkout, it fell from 268 to 249 ms.

```sh
btree space                                # tracked files
btree space --include-ignored              # plus node_modules, target, build
btree space --include-ignored --from-primary  # primary's ignored files too
btree space --include-ignored --zstd       # also compare compressing builds
btree space --include-ignored --zstd --dependencies  # compress installs too
btree space --include-ignored --zstd --web --small-files  # include browser bundles and maps
btree space --repo ~/src/api --repo ~/src/web --under /var/tmp --json
```

`--under` filters **where the worktrees live**, not which files to check inside them. Repeat it to include multiple locations. Bloodtrees asks each repository for its worktrees rather than searching a shared temporary directory.

**Sparse checkouts stay sparse.** On a [262,144-path project](bench/README.md#sparse-inventories) with 512 files selected per checkout, `btree space` took **51 ms instead of 2.08 seconds** and used **93.5% less peak memory** for the largest process. At 2,097,152 paths it finished in 77 ms. Both tests predicted 4 MiB of savings, exactly what the filesystem gave back in shared file data.

`--zstd` shows **two alternatives**. The first shares matching blocks. The second compresses builds and shares exact duplicates. By default both plans pool dependencies. Add `--dependencies` to estimate compressing them in the second plan instead. `--web` adds static web outputs to both plans. Compare the totals, don't add them. On four fresh [Cargo worktrees](bench/README.md#compare-two-storage-plans):

| Plan | Estimate |
| --- | ---: |
| Share matching blocks | 201.59 MiB |
| Share, and compress builds instead | 241.27 MiB |

These are estimates, not guaranteed free space. If a registration is stale or a comparison fails, the report flags the partial result and exits nonzero. [How the report works](bench/README.md#estimate-savings)

**Already shared?** On a [repeat scan of 6,144 build outputs](bench/README.md#repeat-scans), `btree space --include-ignored` took **116 ms instead of 233 ms**. When 192 files in the last checkout got a private block again, Bloodtrees read those 192 files there instead of all 1,536.

**Thousands of small outputs?** Across [four checkouts with 8,192 different file sizes](bench/README.md#previewing-many-small-outputs), the combined preview fell from **258 to 165 ms** and used **34% less peak memory**. With just 16 distinct contents, checking duplicates in parallel saved time but used more CPU.

<details>
<summary>Make a chart without sharing your paths</summary>

This [two-worktree test](tests/space.py) predicted **11 MiB**. After compaction, the measured file extents shrank by exactly 11 MiB.

From the Bloodtrees source directory, use [LDC](https://github.com/ldc-developers/ldc) to draw your own report. The [renderer](art/space.d) only includes aggregate counts, never names or paths.

```sh
btree space --repo ~/src/api --include-ignored --json | ldc2 -run art/space.d > space.svg
btree space --repo ~/src/api --include-ignored --zstd --json | ldc2 -run art/space.d > plans.svg
btree space --include-ignored --zstd --web --dependencies --small-files --json | ldc2 -run art/space.d > web.svg
```

</details>

## Pool existing worktrees

Two branches can share files that no longer exist on `main`. On Linux Btrfs, run this from the **primary checkout** to compare only the worktrees you name:

```sh
btree compact --pool ../review ../feature ../experiment          # estimate
btree compact --pool ../review ../feature ../experiment --apply  # share
```

In the [three-worktree test](#disk-use), the preview predicted 19,054,592 matching bytes after primary-only compaction. The measured reduction matched it exactly, including two files with private edits.

**At larger scale:** we pooled 423 retained benchmark worktrees in 40 separate repositories. The sum of their measured file extents fell from **6.58 GiB to 1.90 GiB**. All 40 previews matched the reductions, and 70,601 tracked file entries passed the before-and-after checks. [Data and limits](bench/README.md#423-worktrees)

The primary is read-only. Earlier worktrees in the list can supply blocks to later ones. If a branch adds the same file under multiple names, [even one worktree can share those copies](bench/README.md#sharing-new-files-after-git-checks-them-out). Git object IDs help find candidates, but the kernel compares the actual bytes before sharing. Files keep their own inodes and edits. A preview estimates matching private blocks, **not guaranteed free space**. Snapshots and partially referenced extents can retain storage.

**Dependencies and builds are opt-in.** The default only checks tracked files. Each of these previews covers a separate set of ignored, untracked files:

```sh
btree compact --pool ../review ../feature --dependencies   # node_modules
btree compact --pool ../review ../feature --artifacts      # target
btree compact --pool ../review ../feature --artifacts=build  # build
btree compact --pool ../review ../feature --web            # static web outputs
```

The dependency pass finds renamed files across installs. Three test installations took **12 MiB before and 4 MiB + 4 KiB after**. The extra block held a local patch.

The `target` pass compares Rust incremental caches that grew between builds and finds [nearly equal Cargo libraries](bench/README.md#pool-existing-worktrees) with different build fingerprints. Six test graphs went from **13.50 MiB to 7.51 MiB**. The `build` pass finds duplicates in directories such as `app/build/classes`, even after a rename. Neither pass deletes files or treats another checkout's build as valid.

**Only one extra worktree?** Add `--from-primary` to any ignored-file pass. For example, `btree compact --pool ../review --dependencies --from-primary` checks the primary's installed dependencies for read-only matches. Without the flag, ignored files are compared only within the named worktrees. Tracked files already use the primary.

Pause builds and installs before adding `--apply`. Ignored-file pooling starts at 2 KiB. Nested paths count once: `node_modules` takes priority over `target`, then `build`, then web outputs. Pooling skips symlinks, hard links, inline data, compressed destination mappings and blocks already shared. If a file becomes unavailable, earlier matches may already have been shared.

## Builds

<picture>
  <source media="(max-width: 600px)" srcset="art/press/builds-tall.svg">
  <img src="art/press/builds-wide.svg" alt="Plate IV. Four Cargo builds: 320.33 MiB after rebuilding, 75.01 MiB after compressing and sharing whole files, 52.26 MiB including hard-link pairs, 35.88 MiB after sharing compressed segments, 30.95 MiB after including smaller files. Total reduction: 90.3%. On a separate scale, one Rust project with serde: 80.08 MiB plain, 24.45 MiB with --zstd, 12.67 MiB with --zstd --lean-cargo.">
</picture>

### Compress new builds

**Keep debug info and incremental builds.** On Linux Btrfs, start with `--zstd` to compress new build outputs. In a [Rust project with 11 dependencies](bench/README.md#compressed-builds), that took the build directory from **80.08 MiB to 24.45 MiB** after a source edit. The median rebuild took 184 ms instead of 170 ms. Adding `--lean-cargo` took the same project to 12.67 MiB, and a crate without dependencies to 0.25 MiB.

```sh
btree run --zstd -- cargo build       # first build in this checkout
btree run -- cargo test               # still compressed
btree status                          # see the policy and logical bytes
```

`run --zstd` sets a persistent property on **this checkout's new build directory only**. It needs no root access. It won't convert an existing plain directory, change the mount or rewrite old files. Cleanup leaves the directory and its policy in place. If you used `add --zstd`, an ordinary `run` already inherits compression.

**Short-lived Rust checkout?** `btree run --lean-cargo -- cargo build` skips incremental caches and dev debug info on any platform. You can combine both flags on Btrfs. Lean builds can make repeated edits slower. Changing Cargo settings doesn't remove existing outputs.

**Already up to date?** If a command leaves the recorded outputs unchanged, Bloodtrees skips rewriting their manifest. With 16,384 outputs, that saved a [1.75 MiB write](bench/README.md#unchanged-builds-and-cleanup) on every no-op run. The extra checks at removal made large cleanups slower.

### Compress existing builds

**90.3% less file data across four Cargo builds.** We edited and rebuilt the same Rust project in four worktrees. Compressing and sharing whole files took the four `target/` directories from **320.33 to 75.01 MiB**. Including hard-link pairs, matching sections of different files and compressing smaller outputs brought them down to **30.95 MiB**. All 1,132 paths kept their contents, inodes, permissions and modification times. All four binaries still ran. [Measurements and replay](bench/README.md#smaller-build-outputs)

```sh
# From the primary checkout, with builds stopped
btree compact --zstd ../review ../feature           # read-only estimate
btree compact --zstd ../review ../feature --apply   # compress outputs
```

**Already packed one build?** Include it with the new one, in either order. In [four separate passes](bench/README.md#one-build-at-a-time), each later worktree reused **18 of 29** outputs, ending **34.5% smaller** than the previous version managed. Only the named linked worktrees participate. Ignored `target/` outputs match other `target/` outputs, and `build/` matches `build/`. The primary checkout never supplies compressed files.

With three older builds, the [new preview](bench/README.md#previewing-the-next-build) took **58 ms instead of 132 ms**. It read 66% fewer bytes and found the same matches. Those timings are for the scan, not the build or the write.

**Cargo left two names for the same file?** An executable and its entry in a build subdirectory can be hard links. The default skips both. To include [complete pairs](bench/README.md#cargo-hard-link-pairs):

```sh
btree space --include-ignored --zstd --link-pairs
btree compact --zstd ../review --link-pairs
btree compact --zstd ../review --link-pairs --apply
```

Only pairs with **both names ignored in the same checkout and build scope** qualify. Bloodtrees counts the file once and keeps both names. An edit through either name still changes both, just as before. A tracked name, a link outside the checkout or a third name disqualifies the pair. Ordinary block pooling never includes hard links.

**Different binaries can still have identical sections.** Once the builds are compressed, `--segments` looks for complete 128 KiB regions at the same offset. Btrfs checks the bytes before sharing. No recompilation, new copy or decompression step is needed to run the result.

```sh
btree compact --segments ../review ../feature --link-pairs
btree compact --segments ../review ../feature --link-pairs --apply
```

Omit `--link-pairs` to skip hard links. The preview reports **logical matches**, not space freed. In a [separate run](bench/README.md#share-compressed-segments), 55.38 MiB of matching content saved 15.94 MiB on disk because the data was already compressed.

**Did the data move?** Try `btree compact --segments --shifted ../review ../feature`. It also finds sections that moved by a multiple of 128 KiB. Four [test archives](bench/README.md#shifted-archive-sections) with an extra entry in each version went from **10.52 to 3.02 MiB** after compression and same-offset sharing. Smaller shifts don't qualify.

**Many small outputs?** Add `--small-files` to `--zstd` to include files over 4 KiB instead of starting at 128 KiB. You can do this on the first pass or later. On the four builds above, 332 more files saved **4.93 MiB**. The extra scan and per-file writes can cost more time than they're worth. Preview first and keep writers stopped while applying.

```sh
btree space --include-ignored --zstd --small-files
btree compact --zstd ../review ../feature --small-files --link-pairs
btree compact --zstd ../review ../feature --small-files --link-pairs --apply
```

<details>
<summary>What changes on disk?</summary>

Bloodtrees compresses an unnamed copy-on-write clone, not the original. If an identical compressed output is available, Bloodtrees checks the entire file and Btrfs compares each range again before sharing. Directory settings stay unchanged. Use `add --zstd` or `run --zstd` for future writes.

Both passes require Linux Btrfs with 4 KiB blocks and `openat2`. Files must be owned and writable by the caller and between 128 KiB and 1 GiB by default. Only `--zstd --small-files` lowers the minimum to 4,097 bytes. Both skip symlinks, `.lock` and `.part.bin` files. Build passes exclude `node_modules`; [`--zstd --dependencies`](#when-dependencies-outweigh-the-source) selects it instead. `--link-pairs` and `--segments` require `statx` mount IDs and apply only to builds.

`--zstd` also needs unnamed temporary files and `libzstd.so.1`. Only fully allocated, private, uncompressed files can change in this pass. Existing files with at least half their data compressed can supply blocks, even when already shared.

`--segments` shares only private, already-compressed regions. It skips holes, incomplete units and uncompressed data. Regions already shared can supply blocks but are never targets. It can read a large amount of build data. Use it selectively, after compression. Its matches aren't included in `btree space`.

`--apply` rechecks the worktree registrations and Git's ignored-file lists. Compression stages one file at a time and checks for more than twice that file's size in available space before making a clone. If the kernel only compresses part of the clone, Bloodtrees checks for progress before continuing. On interruption, completed ranges stay compressed or shared. Let pending writes settle before previewing again. Bloodtrees won't recompress files that are already shared or partly compressed.

Even a single checkout can benefit. In [four individual runs](bench/README.md#compress-existing-builds), the median `target/` went from 80.08 to 28.63 MiB. On [1,024 distinct outputs](bench/README.md#compression-preview-cost), the read-only preview took 49 ms instead of 92 ms.

</details>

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

A missing path triggers a lookup by Git object ID. For a different revision, Bloodtrees can also find a file under a new name when its old name is still occupied. The source index is a hint, not proof. Git checks attributes before any private copies become working files. On Linux, up to eight workers stream private filenames to Git for verification. Git can hash the first copy while the same worker clones the next file.

**Moved the directory and edited the files?** When the original path and object ID are both missing, `btree` looks for matching names, starting at the filename and working back through parent directories. Several paths can match if they all need the same Git blob. On Linux Btrfs, `btree` reconstructs that blob once in private, verifies it with Git, then clones and checks each additional copy. [Tests cover ambiguous names](tests/relocated.py) and [an editor changing the first copy](tests/patch_copies.py).

On Linux, `btree` looks up neighboring source files through one open directory instead of walking the same path for each file. It opens candidates without following symlinks, using `openat2` or walking the path one directory at a time on older kernels. It rechecks each private copy after Git hashes it, then publishes verified siblings with one directory rename when possible. It never replaces a destination name. Directories with default ACLs or inherited group settings use Git's own checkout.

On Btrfs, some linked checkouts of `HEAD` start cloning while Git registers the worktree, with or without `--branch`. A [commit ID, branch or tag](tests/launch.py) pointing to the current commit can take the same shortcut. If the first listing disagrees with the pinned commit or a filter applies, `btree` falls back to the regular checkout path. A local edit no longer invalidates the entire batch. Bloodtrees keeps verified copies and repairs the mismatches from Git. [How this is tested](tests/wide.py)

New files get fresh timestamps. Backdating them can make a same-size edit invisible to Git if an editor restores the prior modification time. Git still owns the index and checks for those edits before removal.

Btrfs can store small files directly in metadata. Outside early cloning, `btree` uses target blob sizes to send files below 2 KiB to Git on full trees of at least 256 paths. This is a heuristic, not a measurement of the volume's inline limit. On Linux, batches without attributes can run in up to eight parallel Git checkout processes.

On Linux Btrfs, `btree` can stream the requested Git blob in 32 KiB windows. It assembles an unnamed, sparse file from matching ranges and new writes. Whole blocks of zeroes need no allocation. When the length changes by a multiple of 4 KiB, it also checks for a shifted suffix. Git verifies the full blob ID before publication. [Both files need at least 4 KiB](bench/README.md#small-files-with-changed-blocks), one must be larger, and the requested blob cannot exceed 128 MiB. The checkout must also pass the attribute checks. Even a [locally edited, renamed file](tests/rotated.py) can supply the unchanged blocks. Other files can still share blocks after Git checks them out.

Live compaction never patches your files. It compares up to eight tracked files at a time, groups matching blocks into runs, and asks the kernel to verify them again before sharing them in place. `wt add` and single-checkout `compact` can also [follow a shifted suffix](tests/shifted_compact.py) after a 4 KiB insertion or deletion.

</details>

<picture>
  <source media="(max-width: 600px)" srcset="art/press/colophon-tall.svg">
  <img src="art/press/colophon-wide.svg" alt="Bloodtrees. Written in Anomaly Blood. Plates typeset and drawn in D.">
</picture>

<p align="center">
<a href="checkout.blood">Blood source</a> ·
<a href="delta.blood">Changed files</a> ·
<a href="pipeline.blood">Early cloning</a> ·
<a href="native/clone.c">Native adapter</a> ·
<a href="tests/dogfood.py">Self-hosting test</a> ·
<a href="art/press/main.d">Artwork source</a>
</p>

<details>
<summary>Reproduce the artwork</summary>

From the repository root, with [LDC](https://github.com/ldc-developers/ldc), librsvg and ImageMagick:

```sh
ldc2 -i -Iart -run art/press/main.d
```

The plates read the committed files in [`bench/`](bench/) and stop if the numbers disagree. Lettering is outlined from a committed [glyph atlas](art/press/glyphs.json), so no fonts need installing. To rebuild the atlas, run [`art/press/glyphs.py`](art/press/glyphs.py) with fontTools, Instrument Serif, Adwaita Sans and Adwaita Mono ([font licenses](art/press/OFL.txt)). The two unlettered grove illustrations were made with GPT Image and flattened onto a plain paper color; D prints the cover lettering over them.

</details>
