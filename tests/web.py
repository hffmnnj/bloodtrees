#!/usr/bin/env python3
"""Verify opt-in static web assets, scope separation and preview arithmetic on Linux Btrfs."""
import os
from pathlib import Path
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pack import ENV, MIN, extent_check, packed, proc, put, repo, require, run, snapshot
from pack_peers import require_shared
from pack_rebuild import counts, late_add
from space_zstd import compact_preview, must_json

FOLDERS = ["dist", ".svelte-kit", ".next", ".nuxt", ".vite", ".astro", ".output"]


def fixture(root):
    root.mkdir()
    src, a, b, skip = [root / key for key in ("primary", "a", "b", "skip")]
    repo(src, ["dist/tracked.js"])
    put(src, ".git/info/exclude", "".join(k + "/\n" for k in [*FOLDERS, "target", "build", "web"]).encode())
    for tree in (a, b, skip):
        run(src, "git", "worktree", "add", "-q", "--detach", tree)
    return src, a, b, skip


def verify(root, binary):
    src, a, b, skip = fixture(root)
    data = packed("web", MIN)
    pair = [put(a, "dist/chunk.js", data), put(b, "app/.svelte-kit/output/client/part.js", data)]
    for t in (src, skip):
        put(t, "dist/chunk.js", data)
    assets = [put(a, f"site/{d}/path/file.{ext}", (ext.encode() + b"-" * 16)[:16] * 512)
              for d, ext in zip(FOLDERS, ("css", "map", "mjs", "json", "d.ts", "svg", "html"))]
    extra = [put(a, n, data) for n in ("dist/node_modules/dep.js", "node_modules/p/dist/chunk.js",
                                       "target/dist/chunk.js", ".next/build/chunk.js")]
    for n in ("dist/work.lock", "dist/work.part.bin", "dist/log.sqlite", "dist/out.js.tmp", "dist/dir.js/file",
              "web/normal.js", "src/tiny.js", ".dist/file.js", "www/distribute/main.js"):
        put(a, n, data)
    put(a, ".vite/inline.js", b"." * 4096)
    put(a, "dist/staged.js", data)
    run(a, "git", "add", "-f", "--", "dist/staged.js")
    link = put(a, "dist/linked.js", data)
    os.link(link, a / "dist/twin.js")
    (a / ".next/linked.js").symlink_to(pair[1])
    (b / "dist/symlink").symlink_to(a / "dist", target_is_directory=True)
    trees = [a, b]

    def snap():
        return snapshot(root, [src, *trees, skip], [src])

    def survey(*flags):
        return must_json(binary, src, "space", "--include-ignored", "--under", a, "--under", b, *flags, "--json")

    before = snap()
    one = survey("--zstd", "--small-files")
    both = survey("--zstd", "--dependencies", "--small-files")
    require(one["version"] == 1 and both["version"] == 2, "old formats changed")
    require(one["compression"]["files"] == 2 and both["dependency_compression"]["files"] == 2, "nested scopes")
    require(not any(s["name"] == "web" for s in one["pool"]["scopes"]), "opt-in scope used by default")
    preview = compact_preview(binary, src, trees, "--web", "--small-files")
    require(counts(preview) == (9, 9, 2 * MIN + 7 * 8192, 1, MIN), preview)
    require(counts(compact_preview(binary, src, trees, "--web")) == (2, 2, 2 * MIN, 1, MIN), "default size")
    shared = survey("--web")
    require(shared["scopes"][-1]["name"] == "web" and shared["scopes"][-1]["matched_bytes"] == MIN, shared)
    for options, default in (([], one), (["--dependencies"], both)):
        result = survey("--web", "--zstd", "--small-files", "--link-pairs", *options)
        require(result["version"] == 3 and result["complete"], result)
        require(result["pool"] == shared and result["web_compression"] == preview, "web preview mismatch")
        require(result["compression"] == default["compression"], "build group changed")
        require(result["dependency_compression"] == default.get("dependency_compression"), "dependency group changed")
        require(result["estimated_savings_bytes"] == default["estimated_savings_bytes"] +
                preview["estimated_savings_bytes"], "overlap counted twice")
    require("Web assets:" in run(src, binary, "space", "--include-ignored", "--web", "--zstd"), "text report")
    for args in (["space", "--web"], ["space", "--web", "--include-ignored", "--web"],
                 ["compact", "--pool", "--web", "--artifacts"], ["compact", "--pool", "--web", "--dependencies"],
                 ["compact", "--zstd", "--web", "--link-pairs"], ["compact", "--zstd", "--web", "--dependencies"],
                 ["compact", "--zstd", "--web", "--web"], ["compact", "--segments", "--web"]):
        if args[0] == "compact":
            args.extend([a, b, "--apply"])
        require(proc(binary, src, *args).returncode, args)
    require(before == snap(), "preview or refusal changed files")
    cmd = ["compact", "--zstd", a, "--web", b, "--small-files", "--apply", "--json"]
    result = must_json(binary, src, *cmd)
    require(result == dict(preview, apply=True), result)
    after = snap()
    require(before[1:] == after[1:] and before[0].keys() == after[0].keys(), "Git or path changes")
    keys = {str(p.relative_to(root)) for p in assets + pair}
    for name, old in before[0].items():
        new = after[0][name]
        require(old[:3] == new[:3] if name in keys else old == new, name)
    require_shared(*pair, MIN)
    for path in assets:
        extent_check(path, 8192, True)
    for path in extra:
        extent_check(path, MIN)
    require(not must_json(binary, src, *cmd)["files"] and after == snap(), "not idempotent")
    pair[1].write_bytes(b"independent")
    require(pair[0].read_bytes() == data, "shared write escaped the checkout")
    # The optional primary copy can seed sharing, never become a target.
    trio = [put(t, "dist/main.cjs", packed("pool", 2 * MIN)) for t in (src, a, b)]
    snap()
    cmd = ["compact", "--pool", "--web", "--from-primary", a, b]
    text = run(src, binary, *cmd)
    require(f"Preview only: {4 * MIN} matching" in text, text)
    require(run(src, binary, *cmd, "--apply") == text.replace("Preview only:", "Remapped"), "pool mismatch")
    require("Preview only: 0 matching" in run(src, binary, *cmd), "repeat pool")
    require(all(p.read_bytes() == packed("pool", 2 * MIN) for p in trio), "pool bytes")


if __name__ == "__main__":
    binary = Path(sys.argv[1]).resolve(strict=True)
    root = Path(tempfile.mkdtemp(prefix="bloodtrees-web-")).resolve()
    print("Retained fixture:", root)
    require(run(root, "stat", "-f", "-c", "%T", ".") == "btrfs", "set TMPDIR to Btrfs")
    ENV.update(GIT_OPTIONAL_LOCKS="0", XDG_CONFIG_HOME=str(root / "isolated"))
    verify(root / "mixed", binary)
    late_add(binary, root / "late", *fixture(root / "late"), web=True)
    print("ok: web scopes, previews, compression, pooling, no double count, hard links, late staging and isolation")
