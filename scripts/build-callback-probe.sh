#!/usr/bin/env bash
# Laboratory-only artifact: never copied to dist/ or selected by normal packaging.
set -euo pipefail
cd "$(dirname "$0")/.."
encoded_flags=$(printf '%s\037' '-C' 'link-arg=--max-memory=16777216' \
  "--remap-path-prefix=$PWD=/src/veilguard" \
  "--remap-path-prefix=$HOME/.cargo/registry/src=/cargo/registry")
CARGO_TARGET_DIR="$PWD/target/callback-probe" \
CARGO_ENCODED_RUSTFLAGS="${encoded_flags%$'\037'}" \
  cargo build --manifest-path tests/host/callback-probe/Cargo.toml \
    --target wasm32-unknown-unknown --release --locked
