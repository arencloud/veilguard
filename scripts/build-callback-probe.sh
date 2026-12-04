#!/usr/bin/env bash
# Laboratory-only artifact: never copied to dist/ or selected by normal packaging.
set -euo pipefail
cd "$(dirname "$0")/.."
encoded_flags=$(printf '%s\037' '-C' 'link-arg=--max-memory=16777216' \
  "--remap-path-prefix=$PWD=/src/veilguard" \
  "--remap-path-prefix=$HOME/.cargo/registry/src=/cargo/registry")
export CARGO_TARGET_DIR="$PWD/target/callback-probe"
export CARGO_ENCODED_RUSTFLAGS="${encoded_flags%$'\037'}"
build=(cargo build --manifest-path tests/host/callback-probe/Cargo.toml --target wasm32-unknown-unknown --release --locked)
case "${1:-}" in
  "") "${build[@]}" ;;
  --dispatch)
    artifact=wasm32-unknown-unknown/release/examples/dispatch.wasm
    "${build[@]}" --example dispatch
    cp "$CARGO_TARGET_DIR/$artifact" "$CARGO_TARGET_DIR/dispatch.wasm"
    "${build[@]}" --example dispatch --features dispatch-counts --target-dir "$CARGO_TARGET_DIR/counted"
    cp "$CARGO_TARGET_DIR/counted/$artifact" "$CARGO_TARGET_DIR/dispatch-counted.wasm" ;;
  *) echo 'Usage: build-callback-probe.sh [--dispatch]' >&2; exit 2 ;;
esac
