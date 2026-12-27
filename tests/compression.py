#!/usr/bin/env python3
"""Exercise compressed output ownership on Btrfs and refusal on a second filesystem."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from run import ENV, digest, require, run, seed

PROP = "btrfs.compression"
PROBE = """
import json, os, sys
from pathlib import Path
out = Path(os.environ["BLOODTREES_OUT"])
if sys.argv[2] == "write":
    (out / "artifact").write_bytes(b"A" * 16384)
    (out / "nested").mkdir(exist_ok=True)
    (out / "nested/cache").write_bytes(b"B" * 4096)
print(json.dumps([str(out), os.environ["CARGO_TARGET_DIR"], os.environ["CARGO_INCREMENTAL"],
                  os.environ["CARGO_PROFILE_DEV_DEBUG"], os.environ["CARGO_PROFILE_RELEASE_DEBUG"],
                  sys.argv[3:]]))
sys.exit(int(sys.argv[1]))
"""
SWAP = """
from pathlib import Path
import os
out = Path(os.environ["BLOODTREES_OUT"])
out.rename(out.with_name("saved"))
out.mkdir()
(out / "mine").write_bytes(b"do not delete")
"""


def prop(path):
    return os.getxattr(path, PROP) if PROP in os.listxattr(path) else None


def snapshot(state):
    rows = []
    for path in [state, *sorted(state.rglob("*"))]:
        st = path.lstat()
        rows.append((path, st.st_ino, st.st_mtime_ns, st.st_mode, os.readlink(path) if path.is_symlink()
                     else (prop(path), digest(path.read_bytes()) if path.is_file() else None)))
    return rows


def state(tree):
    return Path(run(tree, "git", "rev-parse", "--absolute-git-dir")) / "bloodtrees"


def test(binary, root):
    require(run(root, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to uncompressed Btrfs")
    require(prop(root) is None, "choose a parent without a compression property")
    src = seed(root, [])
    marker = root / "unexpected child"
    sentinel = ["--", sys.executable, "-c", "import sys; open(sys.argv[1],'xb').close()", marker]
    ENV.update(CARGO_INCREMENTAL="1", CARGO_PROFILE_DEV_DEBUG="2", CARGO_PROFILE_RELEASE_DEBUG="1",
               BLOODTREES_OUT=str(root / "ambient"), XDG_CONFIG_HOME=str(root / "xdg"))

    def fresh(name, linked=False):
        tree = root / name
        run(src, binary, "add", tree, *(["--linked"] if linked else []))
        return tree

    def invoke(tree, *args):
        return subprocess.run([binary, "run", *args], cwd=tree, env=ENV, capture_output=True,
                              text=True, timeout=30)

    def refuse(tree, args):
        result = invoke(tree, *args)
        require(result.returncode > 0 and not marker.exists(), f"accepted {args}: {result}")

    def probe(tree, *flags, code=0, write=False):
        out = state(tree) / "build"
        tail = ["--zstd", "two words", "--lean-cargo", "--"]
        result = invoke(tree, *flags, "--", sys.executable, "-B", "-c", PROBE, str(code),
                        "write" if write else "noop", *tail)
        require(result.returncode == code, f"{flags} exited {result.returncode}: {result.stderr}")
        inc, debug = ("0", "0") if "--lean-cargo" in flags else ("1", "2")
        require(json.loads(result.stdout) == [str(out), str(out / "cargo"), inc, debug, "1", tail],
                f"wrong environment or argument order: {result.stdout}")
        return out

    def status(tree, zstd, totals="2 files, 20480 logical bytes"):
        text = run(tree, binary, "status")
        require(("Build compression: zstd" in text) == zstd and totals in text, text)

    z, lean = "--zstd", "--lean-cargo"
    plain = fresh("plain sibling", linked=True)
    for bad in ([z], [z, lean], [z, "--"], [lean, z, "--"], [z, *sentinel[1:]], sentinel[1:]):
        refuse(plain, bad)
    for flags in ([z, z], [lean, lean], [z, lean, z], [lean, z, lean], ["--bad"], [z, "--bad"], [lean, "--bad"]):
        refuse(plain, [*flags, *sentinel])
    require(not (state(plain) / "build").exists(), "invalid options created output")
    sibling = probe(plain, lean, code=17, write=True)
    baseline = snapshot(state(plain))
    for flags in ([z], [lean, z]):
        refuse(plain, [*flags, *sentinel])
        require(snapshot(state(plain)) == baseline, "changed uncompressed build")
    probe(plain, code=17)
    status(plain, False)

    native = root / "native"
    run(src, "git", "worktree", "add", "-q", "--detach", native)
    independent, linked = fresh("independent"), fresh("linked", linked=True)
    for tree in (independent, linked, native):
        admin = state(tree)
        require(not (admin / "build").exists(), "expected fresh build")
        out = probe(tree, *([z, lean] if tree == independent else [z]), write=True, code=7)
        probe(tree, lean, z)
        probe(tree, code=3)
        require(all(prop(p) == b"zstd" for p in [out, *out.rglob("*")]), "missing inheritance")
        require(all(prop(p) is None for p in (admin, admin.parent, tree, src, src / ".git",
                                              src / ".git/worktrees", sibling, root)), "leaked policy")
        status(tree, True)
    status(plain, False)

    manual = fresh("pre-labelled")
    out = probe(manual)
    os.setxattr(out, PROP, b"zstd")
    state(manual).parent.chmod(0o2700)
    probe(manual, z, write=True)
    status(manual, True)
    # Older kernels normalize or reject the level suffix.
    try:
        os.setxattr(out, PROP, b"zstd:3")
    except OSError as err:
        print("Cannot set explicit zstd level:", err)
    else:
        level = prop(out)
        probe(manual, z)
        require(prop(out) == level, "changed preexisting compression level")
    for location in ("admin", "state"):
        for rule in (["group", "acl"] if shutil.which("setfacl") else ["group"]):
            gated = fresh(f"{location}-{rule}")
            folder = state(gated).parent if location == "admin" else state(gated)
            if rule == "group":
                folder.chmod(0o2700)
            else:
                run(gated, "setfacl", "-d", "-m", "u:1234:r-x,o::---", folder)
            refuse(gated, [z, *sentinel])
            require(not list(state(gated).glob("build*")), "left an unsafe build directory")

    redirected = fresh("redirected")
    out = probe(redirected, write=True)
    out.rename(out.with_name("other"))
    out.symlink_to("other")
    before = snapshot(out.parent)
    refuse(redirected, [z, *sentinel])
    require(snapshot(out.parent) == before, "changed symlink or target")

    manifest = state(native) / "outputs.json"
    before = manifest.read_bytes()
    result = invoke(native, z, "--", sys.executable, "-c", SWAP)
    require(result.returncode > 0 and "directory changed" in result.stderr, str(result))
    require(manifest.read_bytes() == before and "0 files" in run(native, binary, "clean"), "adopted new root")
    require((state(native) / "build/mine").read_bytes() == b"do not delete", "changed replacement")

    out = state(independent) / "build"
    keep = {"nested/cache": b"changed", "untracked": b"mine", "nested/worker.lock": b""}
    for name, contents in keep.items():
        (out / name).write_bytes(contents)
    require("1 files, 16384 logical bytes" in run(independent, binary, "clean"), "wrong preview")
    run(independent, binary, "clean", "--apply")
    require(not (out / "artifact").exists() and prop(out) == b"zstd", "clean lost policy or kept output")
    require(all((out / k).read_bytes() == v for k, v in keep.items()), "removed protected file")
    status(independent, True, "0 files, 0 logical bytes")

    other = next(Path(d) for d in ("/dev/shm", "/tmp") if os.access(d, os.W_OK)
                 and run(d, "stat", "-f", "-c", "%T", ".") != "btrfs")
    temp = Path(tempfile.mkdtemp(prefix="bloodtrees-unsupported-", dir=other)).resolve()
    print("Retained non-Btrfs fixture:", temp)
    tree = temp / "unsupported"
    run(seed(temp, []), binary, "add", tree)
    before = snapshot(state(tree))
    for flags in ([z], [lean, z]):
        refuse(tree, [*flags, *sentinel])
        require(snapshot(state(tree)) == before, "modified unsupported volume")
    probe(tree, code=5)


if __name__ == "__main__":
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-compression-")).resolve()
    print("Retained fixture:", scratch)
    test(Path(sys.argv[1]).resolve(strict=True), scratch)
    print("ok: zstd inheritance, both flag orders, refusals, replacements, status and clean")
