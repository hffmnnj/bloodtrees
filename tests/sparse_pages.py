#!/usr/bin/env python3
"""Linux Btrfs sparse patching: size only rejected selected files, even from a sibling."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from rotated import BLOCK, ENV, commit, payload, require, run, snapshot
from pool import unique

PROBE = """#!/usr/bin/env python3
import json, os, subprocess, sys
from pathlib import Path
args = sys.argv[1:]
real = os.environ["NATIVE"]
if "ls-tree" not in args:
    os.execv(real, [real, *args])
with open(os.environ["TRACE"], "a") as f:
    print(json.dumps(args), file=f)
p = subprocess.run([real, *args], capture_output=True, check=True)
mode = os.environ["MODE"]
data = p.stdout
if mode == "late":
    info = subprocess.check_output([real, "rev-parse", "--path-format=absolute", "--git-common-dir"], text=True).strip()
    (Path(info) / "info/attributes").write_text("api/nested/entry text eol=crlf\\n")
elif mode == "short":
    data = data[:-1]
elif mode == "duplicate":
    data += data
elif mode == "wrong":
    data = data.replace(b"100644 blob ", b"100755 blob ", 1)
elif mode == "size":
    data = data.replace(b"32768\\t", b"bogus\\t", 1)
sys.stdout.buffer.write(data)
if mode == "exit":
    sys.exit(17)
"""


def exercise(root, binary):
    src = root / "source"
    run(root, "git", "init", "-q", "--object-format=sha256", "-b", "main", src)
    names = ["api/[chunk]", "api/a\tline\nbreak", "api/nested/entry"]
    files = {name: payload(name, 8 * BLOCK) for name in [*names, "api/c", "ui/start"]}
    files.update({f"omit/{n:04d}": payload(n, 128) for n in range(1024)})
    rev = commit(src, files, "sparse", set())
    caller = root / "caller"
    run(src, binary, "add", caller, "--linked", "--only", "ui", "--compact-index")
    require(not (caller / "api").exists(), "caller not sparse")
    prefix = payload("insert", BLOCK)
    for name in names:
        (src / name).write_bytes(prefix + files[name])
    paths = [src / p for p in names]
    original = unique(paths)
    require(original == len(names) * 9 * BLOCK, "unexpected starting extent union")
    source = snapshot(src, paths)
    narrow = snapshot(caller, [caller / "ui/start"])
    shim = root / "git"
    shim.write_text(PROBE)
    shim.chmod(0o700)
    for mode, base in (("linked", src), ("sibling", caller), ("full-index", src),
                       ("short", src), ("duplicate", src), ("wrong", src), ("size", src), ("exit", src), ("late", src)):
        dest, log = root / mode, root / f"calls-{mode}"
        env = dict(ENV, PATH=f"{root}:{ENV['PATH']}", TRACE=str(log), MODE=mode, NATIVE=shutil.which("git"))
        cmd = [binary, "add", dest, "--linked", "--only", "api"]
        if mode != "full-index":
            cmd.append("--compact-index")
        p = subprocess.run(cmd, cwd=base, env=env, text=True, capture_output=True, timeout=60)
        require(snapshot(src, paths) == source and snapshot(caller, [caller / "ui/start"]) == narrow, mode)
        require(log.is_file(), f"no scoped size lookup: {p}")
        rows = [json.loads(line) for line in log.read_text().splitlines()]
        require(len(rows) == 1 and "--literal-pathspecs" in rows[0] and
                rows[0][-5:] == [rev, "--", *sorted(names)], rows)
        admin = Path(run(dest, "git", "rev-parse", "--absolute-git-dir"))
        require(not (dest / "ui").exists() and not (dest / "omit").exists(), mode)
        if mode not in ("linked", "sibling", "full-index"):
            require(p.returncode and not (admin / "bloodtrees/created").exists() and
                    not (dest / "api").exists(), p)
            if mode == "late":
                require("attributes changed" in p.stderr, p)
            continue
        require(not p.returncode and "98304 matching bytes" in p.stdout, p)
        require(run(dest, "git", "rev-parse", "HEAD") == rev and not run(dest, "git", "status", "--porcelain"), p)
        require(all((dest / n).read_bytes() == files[n] for n in [*names, "api/c"]), "wrong bytes")
        require(unique([*paths, *(dest / n for n in names)]) == original, "shifted data was written privately")
        if mode != "full-index":
            records = run(dest, "git", "ls-files", "-stz", "--sparse").split("\0")
            require(sorted(row.split("\t", 1)[1] for row in records if row.startswith("S 040000 ")) ==
                    ["omit/", "ui/"], "excluded directories expanded")
    print("ok: sparse private repairs, literal path selection, sibling donors, malformed Git rows and late attributes")


if __name__ == "__main__":
    scratch = Path(tempfile.mkdtemp(prefix="bloodtrees-sparse-pages-")).resolve()
    print("Retained fixture:", scratch)
    ENV.update(GIT_OPTIONAL_LOCKS="0", XDG_CONFIG_HOME=str(scratch / "xdg"))
    require(run(scratch, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to Btrfs")
    exercise(scratch, Path(sys.argv[1]).resolve(strict=True))
