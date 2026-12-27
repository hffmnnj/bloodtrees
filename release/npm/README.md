# Bloodtrees

Give each branch or coding agent a real Git checkout. On copy-on-write filesystems, unchanged files share disk blocks and your edits stay private. No daemon or mount.

```sh
npx bloodtrees --help
npm install -g bloodtrees
btree add ../fix --linked --branch fix
btree wt list
```

Use `btree add ../experiment` for independent refs, or `btree wt` for Git's native worktree arguments. Both `btree` and `bloodtrees` run the same CLI.

Requires Git 2.37+. This package bundles the native executables for Linux x64 (glibc 2.34+), Windows x64 and Apple Silicon (macOS 15+). The x64 builds require x86-64-v3. No postinstall script or separate download. Linux was tested natively, Windows under Wine. The macOS build is cross-compiled. Sharing depends on the filesystem; ordinary copies work too.

[Quick start](https://github.com/hffmnnj/bloodtrees#install) · [Storage benchmarks](https://github.com/hffmnnj/bloodtrees#disk-use) · [Native downloads](https://github.com/hffmnnj/bloodtrees/releases/latest)
