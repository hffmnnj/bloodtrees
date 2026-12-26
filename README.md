![bloodtrees](art/hero.svg)

**More checkouts, fewer copies.** Work on real files without a mount, daemon, or editor plugin. Keep Git’s worktree behavior or give each checkout its own branches and index.

```sh
bloodtrees worktree add -b review ../review   # same command as git worktree
bloodtrees add ../experiment --linked         # share blocks from the start
bloodtrees add ../sandbox --branch test       # independent repository
```

[Install](#install) · [Switch from Git](#switch-from-git) · [Convert](#convert-a-checkout) · [Builds](#builds) · [Benchmarks](#disk-benchmark)

## Install

Download the matching archive from a successful [native build](https://github.com/hffmnnj/bloodtrees/actions/workflows/native.yml) and extract the executable. Or build from the repository root with [Anomaly Blood 0.0.23](https://github.com/anomalyco/blood/releases/tag/v0.0.23) and its [host toolchain](https://github.com/anomalyco/blood/tree/v0.0.23#get-started).

```sh
blood build -o ./bloodtrees
./bloodtrees --help
```

On Windows use `blood build -o .\bloodtrees.exe` in a Developer PowerShell with Clang and `lld-link`. Put the executable on your `PATH`. At runtime you need Git 2.37+ but not the Blood compiler.

## Switch from Git

**Replace just the word `git`** in a worktree command. Flags, branch rules, locks, hooks, output, and exit codes come from your installed Git. A linked checkout remains visible to every Git client.

```sh
bloodtrees worktree list --porcelain -z
bloodtrees worktree add --detach ../inspect HEAD~2
bloodtrees worktree lock --reason "review in progress" ../inspect
bloodtrees worktree unlock ../inspect
bloodtrees worktree move ../inspect ../audit
```

`wt` is shorthand for `worktree`. For existing scripts, `bloodtrees git` accepts Git’s full argument list, including `-C` and `-c`. Set `BLOODTREES_MODE=worktree` for a process that needs `bloodtrees` itself to mean `git worktree`.

<details>
<summary>Keep typing git worktree</summary>

With both executables on `PATH`, these session-only shortcuts leave the real Git installation untouched. No executable named `git` needs to be replaced.

```sh
# Bash or Zsh
alias git='bloodtrees git'
# Undo: unalias git
```

```powershell
# PowerShell
function git { & bloodtrees git @args }
# Undo: Remove-Item Function:git
```

</details>

### Pick the storage strategy

| Command | Git ownership | When blocks are shared |
| --- | --- | --- |
| `bloodtrees worktree add …` | Git worktree | After native checkout, on supported Linux filesystems |
| `bloodtrees add PATH --linked` | Git worktree | During creation, without writing a full checkout first |
| `bloodtrees add PATH` | Independent Git repository | During creation, with separate local refs |

Use `worktree` for exact Git behavior. The two clone-first modes start detached at `HEAD` unless you pass a revision or `--branch NAME`. They use Git’s no-checkout plumbing, not the normal post-checkout hook sequence. Only independent repositories can freely reuse the same branch name at different tips.

```sh
bloodtrees add ../fix HEAD~2 --branch fix
bloodtrees add ../api --linked --only api --only shared
bloodtrees add ../portable --copy
```

`--only` uses Git sparse cones, including root files. `--copy` skips working-file cloning. Choose a new directory with an existing parent outside the source. For an independent checkout, `origin` is the local source. Bring work back with `git fetch ../fix fix` and inspect `git log HEAD..FETCH_HEAD`.

## Convert a checkout

Run these **inside the checkout you want to convert**. Preview first. `--apply` creates a new directory and leaves the original available for comparison.

```sh
# Linked → independent
bloodtrees convert --to standalone ../solo
bloodtrees convert --to standalone ../solo --apply

# Independent → registered with an existing Git repository
cd ../solo
bloodtrees convert --to worktree ../linked --repo ../project --branch imported --apply
```

Conversion carries the current commit, staged snapshot, unstaged edits, deletions, symlinks, and nonignored untracked files. A branch already checked out or pointing elsewhere won’t be moved: use a fresh `--branch` or `--detach`.

`--include-ignored` also copies ignored files, which can include secrets and build caches. It carries `.git/info/exclude` into an independent repository. For a linked checkout it checks the primary’s rules without changing them. If the ignored paths differ, conversion stops before copying working files.

This transfers the checkout, not local configuration, hooks, stashes or reflogs. Avoid editing during conversion. Sparse or conflicted indexes, active Git operations, submodules, intent-to-add and borrowed object stores are refused. An interrupted operation can leave a partial destination or registration; inspect it and `git worktree list` before retrying.

### Already have a large worktree?

On Linux, run this in an existing linked worktree. No migration required.

```sh
bloodtrees compact            # preview against the main checkout
bloodtrees compact --apply    # keep the same files and Git state
```

`--against PATH` selects another checkout. The kernel compares bytes before sharing them. When a range differs, bloodtrees subdivides it to find unchanged regions down to 4 KiB, with a bounded number of attempts. This works even in dirty files. Reported matching bytes include blocks already shared.

## Builds

```sh
bloodtrees run -- cargo build
bloodtrees status
bloodtrees compact --build --against ../other --apply  # Linux, both builds retained
bloodtrees clean                                       # preview
bloodtrees clean --apply                               # discard recorded outputs
```

`run` sets Cargo’s target directory, Go’s build cache, Python’s bytecode prefix and `BLOODTREES_OUT` under Git’s **per-checkout** admin directory. Tools that ignore these settings still write to their usual locations. Build compaction compares matching paths, never treating one checkout’s cached result as valid in another.

Cleanup checks identity, size and timestamps against a manifest. It leaves unrelated files, subsequently modified outputs, symlinks and empty directories alone. Locks prevent concurrent managed cleanup and builds. Keep valuable files outside build storage: Git can remove the entire admin directory when a linked worktree is retired.

## Disk benchmark

**64 KiB of exclusive working-file data after 64 KiB of edits**, versus 64 MiB for Git on the same Btrfs volume.

| Command | At creation | After edits | Median creation |
| --- | ---: | ---: | ---: |
| `git worktree add --detach` | 64 MiB | 64 MiB | 312 ms |
| `bloodtrees worktree add --detach` | 0 B | 64 KiB | 800 ms |
| `bloodtrees add --linked` | 0 B | 64 KiB | 1,337 ms |
| `bloodtrees add` | 0 B | 64 KiB | 1,325 ms |

Git was faster. All three bloodtrees modes used less private storage. Running `compact --apply` on Git’s already edited checkout also reduced it to 64 KiB, with no changes to file contents, inodes or Git status.

**What if the branches differ?** We changed the first 256 KiB of one file and a single 4 KiB block in another, then checked out the previous revision. Git allocated 2 MiB for those two files. Both clone-first modes used **260 KiB**, the size of the changes.

<details>
<summary>Measurement details and reproduction</summary>

[Raw samples](bench/linux-btrfs.json) · [Benchmark source](bench/run.py)

Four rounds rotated command order on a warm, shared Linux x86-64 host. Each checkout had 64 seeded, incompressible 1 MiB files and 33 small files. Each round overwrote 4 KiB in place in 16 files. Timing covers launch through exit, including automatic compaction but excluding the harness’s checks. Git file extents added 8 KiB to every result, excluding immutable objects hardlinked to the source.

`btrfs filesystem du --raw -s` measures exclusive extents after flushing. **0 B does not mean a free checkout**: metadata and inline file data aren’t represented. Peak allocation can be higher, especially for native Git checkout followed by compaction. Editors that replace a whole file can allocate a whole new file.

```sh
# Linux, Python 3.11+, Git and btrfs-progs. Retains the fixture for inspection.
python3 bench/run.py ./bloodtrees --parent /path/on/btrfs
```

</details>

## How sharing works

![Editing one shared block gives file A a private copy. File B keeps the original.](art/sharing.svg)

Clone-first creation verifies candidate files against the selected Git blobs. Git fills missing files and handles checkout transforms. On Linux, if a clone differs from the requested blob, Git writes the correct version first, then the kernel shares matching ranges. The filesystem separates subsequent writes. Editable files are never hardlinked.

| Target | Clone-first support | Live compaction |
| --- | --- | --- |
| Linux | Btrfs, reflink-enabled XFS and other `FICLONE` volumes | `FIDEDUPERANGE` |
| macOS | APFS via `fclonefileat` | No |
| Windows | ReFS block cloning for whole clusters, plus a private tail | No |

Use the same volume for both directories. Across volumes or on typical ext4 and NTFS systems, ordinary file copies may be necessary. `--only` still saves space. Blood’s Windows toolchain is experimental. Use trusted repositories and UTF-8 paths for clone-first operations and conversion.

[Blood source](checkout.blood) · [OS adapter](native/clone.c) · [Native tests](.github/workflows/native.yml) · [Artwork in D](art/draw.d)
