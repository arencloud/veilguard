#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
cargo_args=(--locked)
output_name=veilguard
case "${1:-}" in
  "") ;;
  --lab-faults) cargo_args+=(--features lab-faults); output_name=veilguard-fault ;;
  --paired) cargo_args+=(--features paired-filter); output_name=veilguard-paired ;;
  --replacement-probe-faults) cargo_args+=(--features replacement-probe,lab-faults); output_name=veilguard-replacement-probe-fault ;;
  --replacement-probe) cargo_args+=(--features replacement-probe); output_name=veilguard-replacement-probe ;;
  --paired-faults) cargo_args+=(--features paired-filter,lab-faults); output_name=veilguard-paired-fault ;;
  *) echo 'Usage: build-wasm.sh [--lab-faults|--paired|--paired-faults|--replacement-probe|--replacement-probe-faults]' >&2; exit 2 ;;
esac
rustup target add wasm32-unknown-unknown
# Bound guest linear memory to 16 MiB. Host buffers need independent limits.
encoded_flags=$(printf '%s\037' '-C' 'link-arg=--max-memory=16777216' \
  "--remap-path-prefix=$PWD=/src/veilguard" \
  "--remap-path-prefix=$HOME/.cargo/registry/src=/cargo/registry")
CARGO_ENCODED_RUSTFLAGS="${encoded_flags%$'\037'}" \
  cargo build -p veilguard-wasm --release --target wasm32-unknown-unknown "${cargo_args[@]}"
mkdir -p dist
cp target/wasm32-unknown-unknown/release/veilguard_wasm.wasm "dist/${output_name}.wasm"
if [[ "$output_name" == veilguard ]]; then cp dist/veilguard.wasm dist/plugin.wasm; fi
cp LICENSE NOTICE dist/
printf '*\n!plugin.wasm\n!LICENSE\n!NOTICE\n' > dist/.dockerignore
(cd dist && shasum -a 256 "${output_name}.wasm" > "${output_name}.wasm.sha256")
