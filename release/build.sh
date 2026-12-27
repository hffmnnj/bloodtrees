#!/usr/bin/env bash
# Run from the repo root on Linux with Blood 0.0.23, Clang 22, Zig 0.15.2, zip and npm.
set -euo pipefail
out=${1:?Usage: bash release/build.sh NEW_OUTPUT_DIRECTORY}
mkdir -- "$out"
out=$(realpath "$out")
mkdir "$out/ir" "$out/npm"
cp release/npm/{package.json,cli.cjs,README.md} LICENSE release/NOTICES.txt "$out/npm/"

build() (
    target=$1 abi=$2 triple=$3 cpu=$4
    shift 4
    bin="$out/$target"
    ir="$out/ir/$target"
    blood build --target "$target" --emit ir -o "$ir"
    mkdir "$bin" "$ir/obj"
    cp LICENSE release/NOTICES.txt "$bin/"
    cd "$ir"
    # Blood selects the CPU in the IR. Link against the target ABI, not the host libc.
    printf '%s\n' *.ll | xargs -P "${JOBS:-4}" -I{} \
        clang -c -O3 -ffp-contract=off -Wno-override-module -fPIC \
        --target="$triple" "$cpu" '{}' -o 'obj/{}.o'
    for src in native/*/native/*.c; do
        zig cc -target "$abi" -O3 -c "$src" -o "obj/$(basename "$src").o"
    done
    ext=
    if [[ $target == windows-x64 ]]; then ext=.exe; fi
    zig cc -target "$abi" -s -o "$bin/bloodtrees$ext" obj/*.o "$@"
    cd "$bin"
    ln "bloodtrees$ext" "btree$ext"
    cp "bloodtrees$ext" "$out/npm/$target$ext"
    if [[ $target == windows-x64 ]]; then
        zip -Xq "$out/bloodtrees-$target.zip" bloodtrees.exe btree.exe LICENSE NOTICES.txt
    else
        tar -czf "$out/bloodtrees-$target.tar.gz" --owner=0 --group=0 \
            bloodtrees btree LICENSE NOTICES.txt
    fi
)

build linux-x64 x86_64-linux-gnu.2.34 x86_64-unknown-linux-gnu -march=x86-64-v3 -pie -lm
build macos-arm64 aarch64-macos.15.0 arm64-apple-macosx15.0 -mcpu=apple-m1
build windows-x64 x86_64-windows-gnu x86_64-w64-windows-gnu -march=x86-64-v3 \
    -lws2_32 -lbcrypt -lntdll -lapi-ms-win-core-synch-l1-2-0
cd "$out"
(cd npm && npm pack --pack-destination ..)
sha256sum bloodtrees-*.tar.gz bloodtrees-*.zip bloodtrees-*.tgz > SHA256SUMS
