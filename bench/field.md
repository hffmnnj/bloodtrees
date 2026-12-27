# What 58 worktrees cost us

We found **25.064 GiB of duplicate or compressible file data** in 58 working checkouts on one Linux Btrfs machine. We compacted them in place. All 58 kept their paths and Git registrations, including 53 with local changes.

| Where the savings came from | Measured reduction |
| --- | ---: |
| Tracked files | 6,914,293,760 B |
| Installed dependencies | 5,193,670,656 B |
| Build outputs | 14,804,353,024 B |
| **Total** | **26,912,317,440 B** |

Build outputs accounted for more than half the reduction. If you're already sharing source files, check what's inside your ignored directories.

```sh
# Run from a trusted repository. Both commands are read-only.
btree space
btree space --include-ignored --from-primary --zstd
```

The second command previews different storage policies. Don't add overlapping estimates together. [How to read a preview](../README.md#estimate-savings) · [Compact existing checkouts](../README.md#pool-existing-worktrees)

### How we counted

We checked 637,817 file contents by SHA-256 across the passes, along with file identities, modes, ownership, timestamps, Git status, HEAD, index and worktree registration. We left 16 other checkouts alone: nine reserved for active work or services and seven with unfinished Git operations.

* **Source and dependencies.** We measured previously private, uncompressed Btrfs ranges that the target groups no longer referenced. The difference agreed with the kernel's verified remap counts.
* **Builds.** We ran `compsize -xb` on the same set of files per project before and after, counting shared storage once per group. The measured total fell from 24,369,790,976 B to 9,565,437,952 B. We counted one interrupted pass's partial progress only once.

This is a field measurement of file data, not a change in `df`. Snapshots, metadata and later writes matter. The underlying repositories are private. To repeat the method on disposable data, see the [pool](README.md#pool-existing-worktrees) and [Cargo build](README.md#smaller-build-outputs) experiments.

## Building Bloodtrees itself

We also checked out [the same 237 files](https://github.com/hffmnnj/bloodtrees/tree/b155bd783d7e0699ff429400bbc260a207856c2e) four ways and built the CLI with `blood build -o ./bloodtrees` using Blood 0.0.23. All four executables were byte-identical. Every working file had its own inode.

| Detached checkout | Working files added | Executable on disk | Added together |
| --- | ---: | ---: | ---: |
| `git worktree add --detach` | 5,720,696 B | 1,757,184 B | 7,477,880 B |
| `git twig new --detach` | 23,160 B | 1,757,184 B | 1,780,344 B |
| `btree add --linked` | 23,160 B | 1,757,184 B | 1,780,344 B |
| `btree add --linked --zstd` | 23,160 B | 1,257,472 B | **1,280,632 B** |

**82.9% less additional file data** versus Git. We subtracted the original 5,720,696 B of tracked data from each `compsize -xb` measurement. Including the original checkout, the reduction was 47.0%. Neither figure counts Git state, all filesystem metadata or transient compiler data.

Stock Git won on time here. Six create, status, edit, restore and remove cycles took **544 ms with Git**, 583 ms with plain `btree add --linked` and 1,132 ms with git twig. In a separate run, four-worker Git took 450 ms versus 634 ms for `btree`. These cycles exclude compilation. The [64 MiB race](../README.md#the-race) uses a different workload.

The [raw measurements](self-build.json) identify the source-built binary. The portable release uses a different linker and libc target. To repeat the timing comparison, run this from a full clone with `git twig` installed and a Btrfs scratch directory outside the repo:

```sh
python3 bench/race.py "$(command -v btree)" --profile bloodtrees --parent "$scratch"
python3 bench/race.py "$(command -v btree)" --profile bloodtrees --parallel-git --parent "$scratch"
```
