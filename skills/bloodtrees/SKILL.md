---
name: bloodtrees
description: Creates isolated Git worktrees with Bloodtrees (btree), estimates storage, and handles worktree conversion or retirement. Use for new parallel checkouts, worktree collisions, or explicit Bloodtrees tasks. Not for ordinary in-place edits, commits, PRs, or explicit git twig requests.
---

# Bloodtrees

Use `btree` (`bloodtrees`) to isolate **new work**. Keep an existing
checkout in place. Creating a worktree does not authorize compacting,
converting, moving, pruning or removing anything.

## Start a linked checkout

1. In the trusted source repo, inspect `git status --short --branch` and
   `btree wt list --porcelain`. Check for an existing branch or checkout
   before choosing a fresh name. Follow the host's worktree location policy.
2. Choose a missing destination outside the source, with an existing parent.
   Prefer the same clone-capable volume. Pin the requested base. For example:

   ```sh
   base=$(git rev-parse --verify 'HEAD^{commit}') &&
     btree add "$dest" "$base" --linked --branch "$branch"
   ```

   Set `dest` and `branch` first. Omit `--branch` for a detached review.
   For an explicitly scoped checkout, repeat `--only DIR` for each sparse
   cone. Git also includes root files. Don't silently narrow a full checkout.
3. Verify `git -C "$dest" rev-parse HEAD` against the pinned commit,
   `git -C "$dest" status --short --branch`, and the new entry in
   `btree wt list --porcelain`. Work inside the new path. Uncommitted
   changes and ignored outputs aren't carried over.

Keep one writer per checkout. Linked checkouts share refs and objects,
not edits. Don't overlap native Git registration with clone-first adds.
On failure, inspect the destination, refs and registry before any retry.
Never retry into an existing path or erase an unfamiliar staging directory.

## Choose deliberately

- `btree wt add -b "$branch" "$dest" "$base"` runs Git's native checkout
  when hooks, branch rules or exact Git arguments matter. On Linux it can
  compact the new tree afterward. Preserve includes, filters and hooks.
- `btree add "$dest" "$base"` **without `--linked`** creates an independent
  repository with its own refs and local origin. Use it only when requested.
- `btree run -- PROGRAM ...` isolates supported build outputs. Inspect
  `btree status` and preview `btree clean` before considering cleanup.
- `btree space --include-ignored --json` estimates matching private blocks
  across registered worktrees on Linux Btrfs. Check exit status and
  `complete`. Repeat `--repo PATH` for projects or `--under DIR` to filter
  checkout locations. Paths are private. Estimates aren't free-space gains.
- For requested conversions, preview `btree convert --to standalone NEW`
  or `btree convert --to worktree NEW --repo PRIMARY --detach`. Preserve
  the original and verify HEAD, index and working state. Don't copy ignored
  material or add `--apply` without separate authorization.

## Finish safely

Inspect the exact entry, branch, unpublished commits, and
`git -C "$dest" status --porcelain --ignored` before asking to retire it.
With approval, run `btree wt remove "$dest"` from a different checkout
and recheck `btree wt list`. Don't force removal or delete directories
manually. Ask before changing locks, moving, repairing or pruning;
preview stale registrations with `btree wt prune --dry-run --verbose`.
