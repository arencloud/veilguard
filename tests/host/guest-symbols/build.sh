#!/usr/bin/env bash
# Build the retained module and a known-hot-function control in private scratch.
set -euo pipefail
umask 077
here=$(cd "$(dirname "$0")" && pwd)
root=$(git -C "$here" rev-parse --show-toplevel)
mkdir -p "${1:?pass an empty output directory}"
out=$(cd "$1" && pwd)
for build in retained control; do
  mkdir "$out/$build"
  git -C "$root" archive 557ae48 | tar -x -C "$out/$build"
  (
    cd "$out/$build"
    if [[ $build == control ]]; then patch -s -p1 <"$here/control.patch"; fi
    host_target=$(rustc -vV | sed -n 's/^host: //p')
    export PILOT_LLD="$(rustc --print sysroot)/lib/rustlib/$host_target/bin/rust-lld"
    export PILOT_LINK_MAP="$out/$build/link.map" CARGO_TARGET_WASM32_UNKNOWN_UNKNOWN_LINKER="$here/map-linker.sh"
    bash scripts/build-wasm.sh --wakeup
  )
done
