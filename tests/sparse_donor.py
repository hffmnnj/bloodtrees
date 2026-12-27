#!/usr/bin/env python3
"""A sparse linked caller can borrow verified tracked files from the primary."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from pool import unique
from run import ENV, digest, exclusive, payload, require, run, seed


SIZE = 32768
WRAPPER = """#!/bin/sh
set -eu
if [ "$PWD" = "$PRIMARY" ]; then
  case " $* " in
    *" ls-files "*)
      echo "$*" >> "$MARK"
      "$REAL_GIT" "$@"
      case "$MODE" in
        refused) exit 73 ;;
        late) printf 'edited' | dd of=data/api/late.bin conv=notrunc status=none ;;
      esac
      exit 0 ;;
  esac
fi
exec "$REAL_GIT" "$@"
"""


def state(tree):
    admin = Path(run(tree, "git", "rev-parse", "--absolute-git-dir"))
    return (digest((admin / "index").read_bytes()), run(tree, "git", "status", "--porcelain"),
            run(tree, "git", "rev-parse", "HEAD"), run(tree, "git", "ls-files", "-svz", "--sparse"))


def races(binary, root):
    root.mkdir()
    ENV.update(GIT_DEFAULT_HASH="sha1", XDG_CONFIG_HOME=str(root / "xdg"), GIT_OPTIONAL_LOCKS="0")
    primary = seed(root, [("data/api/b", "api", SIZE), ("data/ui/a", "ui", SIZE),
                          *[(f"data/api/v{i:02}", i, SIZE) for i in range(64)]])
    caller = root / "ui"
    run(primary, binary, "add", caller, "--linked", "--only", "data/ui", "--compact-index")
    assert not (caller / "data/api").exists()
    shim = root / "git"
    shim.write_text("""#!/bin/sh
set -eu
if [ "$PWD" = "$DEST" ]; then
  case " $* " in
    *" check-attr "*)
      if [ -f "$FIRST" ] && [ "$MODE" = attributes ]; then
        printf 'data/api/b filter=test\\n' > "$ATTR"
        touch "$MARK"
      fi
      touch "$FIRST" ;;
    *" diff --cached "*)
      if [ "$MODE" = index ]; then
        "$REAL_GIT" update-index --skip-worktree data/api/b
        touch "$MARK"
      fi ;;
    *" status --porcelain"*)
      case "$MODE" in
        editor|clone|repair)
          if [ -f data/api/b ]; then printf 'mine' > data/api/b; touch "$MARK"; fi ;;
        late-attrs)
          "$REAL_GIT" "$@"
          printf 'data/api/b filter=test\\n' > "$ATTR"
          touch "$MARK"
          exit 0 ;;
      esac ;;
  esac
fi
exec "$REAL_GIT" "$@"
""")
    shim.chmod(0o755)
    for mode in ("index", "editor", "clone", "repair", "late-attrs", "attributes"):
        if mode == "repair":
            (primary / "data/api/v14").write_bytes(payload("dirty", SIZE))
        if mode == "late-attrs":
            (primary / "data/api/v14").write_bytes(payload(14, SIZE))
        if mode == "attributes":
            (primary / ".git/info/attributes").write_text("")
        before = [state(t) for t in (caller, primary)]
        dest = root / mode
        fired = root / f"{mode}.fired"
        env = dict(ENV, MODE=mode, DEST=str(dest), MARK=str(fired), REAL_GIT=shutil.which("git"),
                   FIRST=str(root / f"{mode}.first"), ATTR=str(primary / ".git/info/attributes"),
                   PATH=f"{root}:{ENV['PATH']}")
        extra = ["--copy"] if mode == "editor" else []
        cmd = [binary, "add", dest, "--only", "data/api", "--linked", "--compact-index", *extra]
        result = subprocess.run(cmd, env=env, cwd=caller, capture_output=True, text=True, timeout=60)
        require(fired.exists() and result.returncode, result)
        admin = Path(run(dest, "git", "rev-parse", "--absolute-git-dir"))
        require(not (admin / "bloodtrees/created").exists(), "recorded a changed checkout")
        if mode in ("editor", "clone", "repair"):
            require((dest / "data/api/b").read_bytes() == b"mine", "overwrote a concurrent edit")
        elif mode == "late-attrs":
            require("attributes changed" in result.stderr and (dest / "data/api/b").exists(), result)
        else:
            require(not (dest / "data/api/b").exists(), f"published after {mode} change")
        require([state(t) for t in (caller, primary)] == before, "race changed existing checkouts")


def test(binary, parent, fmt):
    root = parent / fmt
    root.mkdir()
    ENV.update(GIT_DEFAULT_HASH=fmt, XDG_CONFIG_HOME=str(root / "xdg"), GIT_OPTIONAL_LOCKS="0")
    names = ["clean", "dirty", "late", "staged", "hidden", "untracked", "redirected/outside", "assumed"]
    files = {f"data/api/{name}.bin": payload(name, SIZE) for name in names}
    files["data/ui/app.bin"] = payload("app", SIZE)
    files["data/lib/shared.bin"] = payload("shared", SIZE)
    src = seed(root, [])
    for name, data in files.items():
        (src / name).parent.mkdir(parents=True, exist_ok=True)
        (src / name).write_bytes(data)
    lines = b"plain\ntext\n" * 4096
    (src / "data/api/lines").write_bytes(lines)
    run(src, "git", "add", "data")
    run(src, "git", "-c", "user.name=Test", "-c", "user.email=btree@example.invalid", "commit", "-qm", "data")
    head = run(src, "git", "rev-parse", "HEAD")
    require(run(src, "git", "rev-parse", "--show-object-format") == fmt, "object format")
    caller = root / "narrow"
    run(src, binary, "add", caller, "--linked", "--only", "data/ui", "--compact-index")
    require(not (caller / "data/api").exists() and not (caller / "data/lib").exists(), "source not sparse")
    (caller / "data/ui/app.bin").write_bytes(b"local edit")
    (src / ".git/info/attributes").write_text("data/api/lines text eol=crlf\n")
    api = src / "data/api"
    (api / "dirty.bin").write_bytes(payload("dirty-edit", SIZE))
    (api / "staged.bin").write_bytes(payload("staged-edit", SIZE))
    run(src, "git", "add", "--", "data/api/staged.bin")
    (api / "staged.bin").write_bytes(files["data/api/staged.bin"])
    run(src, "git", "rm", "-q", "--cached", "--", "data/api/untracked.bin")
    run(src, "git", "update-index", "--skip-worktree", "data/api/hidden.bin")
    run(src, "git", "update-index", "--assume-unchanged", "data/api/assumed.bin")
    (api / "redirected").rename(root / "external")
    (api / "redirected").symlink_to(root / "external", target_is_directory=True)
    for name in files:
        with (src / name).open("rb") as f:
            os.fsync(f.fileno())
    shim = root / "git"
    shim.write_text(WRAPPER)
    shim.chmod(0o755)
    source = state(caller)
    base = state(src)
    original = {p: digest((src / p).read_bytes()) for p in files}
    for mode, flags in (("copy", ["--copy"]), ("ordinary", []), ("compact", ["--compact-index"]),
                        ("refused", ["--compact-index"]), ("late", ["--compact-index"])):
        dest = root / mode
        marker = root / f"{mode}.calls"
        env = dict(ENV, PRIMARY=str(src), MODE=mode, MARK=str(marker), REAL_GIT=shutil.which("git"),
                   PATH=f"{root}:{ENV['PATH']}")
        cmd = [binary, "add", dest, "--only", "data/api", "--linked", "--only", "data/lib", *flags]
        result = subprocess.run(cmd, env=env, cwd=caller, capture_output=True, text=True, timeout=60)
        require(result.returncode == 0, result)
        borrowed = set() if mode in ("copy", "refused") else {"data/api/clean.bin", "data/lib/shared.bin"}
        if mode in ("ordinary", "compact"):
            borrowed.add("data/api/late.bin")
        if mode == "copy":
            require(not marker.exists(), "--copy consulted primary")
        else:
            commands = marker.read_text().splitlines()
            require(len(commands) == 1 and "--literal-pathspecs" in commands[0] and
                    commands[0].endswith("-- data/api data/lib"), commands)
        if borrowed:
            require(f"{len(borrowed)} from the primary checkout" in result.stdout, result)
        else:
            require("from the primary" not in result.stdout, result)
        if mode == "late":
            require(f"{SIZE - 4096} matching bytes in differing files" in result.stdout, result)
        require(not (dest / "data/ui").exists() and not (dest / "data/api/redirected").is_symlink(), "scope")
        require((dest / "data/api/lines").read_bytes() == lines.replace(b"\n", b"\r\n"), "lost transform")
        require(not run(dest, "git", "status", "--porcelain") and run(dest, "git", "rev-parse", "HEAD") == head,
                "wrong checkout")
        for name, data in files.items():
            if name.startswith("data/ui/"):
                continue
            f = dest / name
            require(f.read_bytes() == data and f.stat().st_nlink == 1 and not f.samefile(src / name), name)
            if name in borrowed:
                require(unique([f, src / name]) == SIZE, f"not shared: {name}")
            elif mode == "late" and name == "data/api/late.bin":
                require(unique([f, src / name]) == SIZE + 4096, "copied more than the changed block")
            else:
                require(exclusive([f]) == SIZE, f"unexpected donor: {name}")
        (dest / "data/api/clean.bin").write_bytes(b"destination edit")
        if mode == "late":
            late = "data/api/late.bin"
            original[late] = digest(b"edited" + files[late][6:])
        else:
            require(state(src) == base, "changed primary Git state")
        require(all(digest((src / p).read_bytes()) == h for p, h in original.items()), "primary bytes changed")
        require(state(caller) == source and (caller / "data/ui/app.bin").read_bytes() == b"local edit",
                "changed caller")
        require(not (caller / "data/api").exists(), "caller expanded")


if __name__ == "__main__":
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-sparse-donor-")).resolve()
    print("Retained fixture:", scratch)
    require(run(scratch, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to Btrfs")
    races(Path(sys.argv[1]).resolve(strict=True), scratch / "races")
    for algorithm in ("sha1", "sha256"):
        test(Path(sys.argv[1]).resolve(strict=True), scratch, algorithm)
    print("ok: scoped primary borrowing, exclusions, copy, dirty/staged data, Git refusal, filters, late edits")
