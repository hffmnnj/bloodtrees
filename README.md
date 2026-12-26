![bloodtrees](art/hero.svg)

**Make a second checkout without storing a second copy of every file.**

Work in two branches side by side, or open the same branch twice. Each directory has real files, its own Git index and independent branch tips.

```sh
# From a local Git repository
bloodtrees add ../review --branch review
cd ../review
git status
```

Edit, build and commit as usual. Nothing is mounted, and there’s no daemon or `git worktree` registration. **The starting point is a commit**, not your uncommitted changes.

[Install](#install) · [Usage](#usage) · [Disk benchmark](#disk-benchmark) · [How it works](#how-it-works)

## Install

Build with [Anomaly Blood 0.0.23](https://github.com/anomalyco/blood/releases/tag/v0.0.23) and its [host toolchain](https://github.com/anomalyco/blood/tree/v0.0.23#get-started). The resulting CLI needs Git 2.37+ on `PATH`, not the Blood compiler.

From the repository root:

```sh
blood build -o ./bloodtrees
./bloodtrees --help
```

On Windows use `blood build -o .\bloodtrees.exe` in a Developer PowerShell with Clang and `lld-link`. Put the executable on your `PATH`.

| Platform | Working-file sharing |
| --- | --- |
| Linux | `FICLONE` on Btrfs, reflink-enabled XFS and compatible filesystems |
| macOS | `fclonefileat` on APFS |
| Windows | ReFS block cloning for whole clusters, with a private tail |

Use the **same volume** for both directories. When sharing isn’t available, including on typical ext4 or NTFS volumes, Git writes ordinary files. `--only` still saves space on those filesystems. Across volumes Git may also need to copy its object database. Blood’s Windows toolchain is experimental.

## Usage

```sh
bloodtrees add ../inspect                       # detached at HEAD
bloodtrees add ../fix HEAD~2 --branch fix       # start at another revision
bloodtrees add ../api --only api --only shared  # Git sparse cones, plus root files
bloodtrees add ../portable --copy               # skip working-file cloning
```

Choose a new directory outside the source, with an existing parent. The new repository’s `origin` is the local source. To bring a commit back, run `git fetch ../fix fix` in the source and inspect `git log HEAD..FETCH_HEAD`. Save or publish the commits before retiring the directory. There’s no registry to prune.

### Keep builds out of the working tree

```sh
cd ../fix
bloodtrees run -- cargo build
bloodtrees status
bloodtrees clean          # preview
bloodtrees clean --apply  # discard recorded build files
```

`run` points Cargo’s target directory, Go’s build cache and Python bytecode at `.git/bloodtrees/build`. Other tools can use `BLOODTREES_OUT`. It forwards arguments, standard streams and the child’s exit code. It isn’t a sandbox: tools that ignore those settings still write to their usual locations.

Cleanup checks file identity, size and timestamps against a manifest that moves with the checkout. It leaves unrelated files, subsequently modified outputs, symlinks and empty directories alone. A per-checkout lock keeps `run` and `clean` from colliding.

## Disk benchmark

**64 KiB of private working-file data after 64 KiB of edits**, compared with 64 MiB for a linked Git worktree on the same Btrfs volume.

| Four paired runs · Linux x86-64 | `git worktree add --detach` | `bloodtrees add` |
| --- | ---: | ---: |
| Exclusive working-file extents at creation | 64 MiB | 0 B |
| After 16 in-place writes of 4 KiB | 64 MiB | 64 KiB |
| Exclusive Git file extents | 8 KiB | 8 KiB |
| Median time to create | 279 ms | 716 ms |

The tradeoff here was slower creation. Bloodtrees verifies cloned bytes against Git before using them. **0 B does not mean a free checkout**: Btrfs can store small files inline, and these measurements exclude filesystem metadata.

<details>
<summary>Method and reproduction</summary>

[Raw samples](bench/linux-btrfs.json) · [Benchmark source](bench/run.py)

The fixture has 64 seeded, incompressible 1 MiB files, 33 small tracked files and ignored build output. Four rounds alternate command order on a warm, shared Linux host. Timing covers command launch through exit, excluding the harness’s verification and disk measurements. Run times varied with system load; storage results were identical across rounds. The harness checks the revision, clean status, contents, isolation and absence of hardlinked working files.

`btrfs filesystem du --raw -s` measures each file’s exclusive extents after flushing. Git state includes the linked worktree’s external admin directory but excludes object files hardlinked to the source. The results describe this fixture, not every filesystem or editing pattern. An editor that replaces a file can allocate an entire new file.

```sh
# Linux, Python 3.11+, Git, btrfs-progs. Retains the fixture for inspection.
python3 bench/run.py ./bloodtrees --parent /path/on/btrfs
```

</details>

## How it works

![A write to one shared block gives file A a private copy. File B keeps the original.](art/sharing.svg)

1. **Share history.** A local, no-checkout Git clone can hardlink immutable Git objects. Refs, configuration and index are separate. Bloodtrees never hardlinks editable working files.
2. **Share file data.** Bloodtrees asks the OS to clone regular files, then checks the cloned bytes against the selected commit’s blob IDs. Git fills gaps, including changed files, symlinks and checkout filters.
3. **Split on write.** The filesystem allocates private storage as the two files diverge. `status` shows the initial clone count and current reclaimable build output, not an estimate of physical savings.

Use trusted local repositories with UTF-8 paths. Repositories borrowing objects through Git alternates are refused. Submodules are not initialized. Avoid concurrent source maintenance during creation, and inspect any unfinished destination after a failure. As with any local clone, don’t edit hardlinked Git objects directly.

---

[Blood source](checkout.blood) · [OS adapter](native/clone.c) · [Native checks](.github/workflows/native.yml) · [Artwork in D](art/draw.d)
