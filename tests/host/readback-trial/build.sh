#!/usr/bin/env bash
# Build the isolated exact-readback trial against the measured release source.
set -euo pipefail
umask 077
here=$(cd "$(dirname "$0")" && pwd)
root=$(git -C "$here" rev-parse --show-toplevel)
mkdir "${1:?pass a new output directory}"
cd "$1"
git -C "$root" archive 557ae48 | tar -x
patch -s -p1 <"$here/activate.patch"
cp "$here/readback.rs" crates/veilguard-wasm/src/readback.rs
cargo test --locked -p veilguard-wasm --lib
bash scripts/build-wasm.sh --wakeup
bash scripts/build-wasm.sh --wakeup-faults
