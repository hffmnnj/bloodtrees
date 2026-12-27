#!/usr/bin/env python3
"""Same-size edit at O_TMPFILE publication must refuse convert completion.

The shim edits the destination inside linkat, before convert stamps it,
so a stamp-based check captures the edited file as-is; for an untracked
file Git status is unchanged. Completion must refuse (no created marker)
and preserve the edit. Linux/Btrfs only (FICLONE + linkat publication)."""
from pathlib import Path
import shutil, subprocess, sys, tempfile

sys.dont_write_bytecode = True
import convert as c

SHIM = r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
typedef int (*linkat_fn)(int, const char *, int, const char *, int);
int linkat(int olddirfd, const char *oldpath, int newdirfd, const char *newpath, int flags) {
    static linkat_fn real;
    static int done;
    if (!real) real = (linkat_fn)dlsym(RTLD_NEXT, "linkat");
    int rc = real(olddirfd, oldpath, newdirfd, newpath, flags);
    const char *hook = getenv("BT_HOOK"), *repl = getenv("BT_REPL");
    if (rc == 0 && !done && hook && repl && newpath && !strcmp(newpath, hook)) {
        done = 1;
        int fd = openat(newdirfd, newpath, O_WRONLY | O_NOFOLLOW | O_CLOEXEC);
        if (fd >= 0) {
            const char *p = repl;
            ssize_t n;
            while (*p && (n = write(fd, p, strlen(p))) > 0) p += n;
            close(fd);
            const char *mark = getenv("BT_MARK");
            if (mark) { int m = open(mark, O_WRONLY | O_CREAT | O_CLOEXEC, 0600); if (m >= 0) close(m); }
        }
    }
    return rc;
}
"""

def main():
    if not sys.platform.startswith("linux"):
        print("skip: Linux only"); return
    c.BINARY = Path(sys.argv[1] if len(sys.argv) > 1 else "./bloodtrees").resolve(strict=True)
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-publish-")).resolve()
    print("Retained fixture:", root)
    fs = subprocess.run(["stat", "-f", "-c", "%T", str(root)], capture_output=True, text=True)
    assert fs.stdout.strip() == "btrfs", f"requires Btrfs TMPDIR, got {fs.stdout.strip()!r}"
    c.ENV["XDG_CONFIG_HOME"] = str(root / "isolated-config")
    _, linked = c.make_fixture(root)
    orig = (linked / "untracked.bin").read_bytes()
    repl = (b"RACED-EDIT" * (len(orig) // 10 + 1))[:len(orig)]
    assert len(repl) == len(orig) and repl != orig
    src, so, mark = root / "hook.c", root / "hook.so", root / "fired"
    src.write_text(SHIM)
    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    assert cc, "C compiler required to build the linkat shim"
    built = subprocess.run([cc, "-shared", "-fPIC", "-O2", "-o", str(so), str(src), "-ldl"],
                           capture_output=True, text=True)
    assert built.returncode == 0, built.stderr
    dest, before = root / "converted", c.state(linked)
    base = c.ENV.copy()
    try:
        c.ENV.update(LD_PRELOAD=str(so), BT_HOOK="untracked.bin",
                     BT_REPL=repl.decode("ascii"), BT_MARK=str(mark))
        result = c.bt(linked, "convert", "--to", "standalone", str(dest), "--apply")
    finally:
        c.ENV.clear(); c.ENV.update(base)
    assert mark.exists(), "linkat shim never fired; O_TMPFILE/linkat path not taken"
    c.check(result, False)
    assert "Verified HEAD" not in result.stdout, result.stdout
    assert (dest / "untracked.bin").read_bytes() == repl, "concurrent user edit not preserved"
    assert c.git(dest, "status", "--porcelain=v1", "--untracked-files=all", "--", "untracked.bin") == "?? untracked.bin"
    assert (linked / "untracked.bin").read_bytes() == orig, "source file changed"
    assert c.state(linked) == before, "source checkout changed"
    assert not (dest / ".git" / "bloodtrees" / "created").exists(), "created marker written"
    print("ok: edit at publication refused, preserved, and unmarked")

if __name__ == "__main__":
    main()
