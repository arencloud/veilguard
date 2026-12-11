#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
cargo_args=(--locked)
output_name=veilguard
case "${1:-}" in
  "") ;;
  --lab-faults) cargo_args+=(--features lab-faults); output_name=veilguard-fault ;;
  --paired) cargo_args+=(--features paired-filter); output_name=veilguard-paired ;;
  --wakeup-faults) cargo_args+=(--features lab-wakeup,lab-faults); output_name=veilguard-wakeup-fault ;;
  --fast-poll-faults) cargo_args+=(--features lab-fast-poll,lab-faults); output_name=veilguard-fast-poll-fault ;;
  --wakeup) cargo_args+=(--features lab-wakeup); output_name=veilguard-wakeup ;;
  --request-map-timing) cargo_args+=(--features lab-request-map-timing); output_name=veilguard-request-map-timing ;;
  --two-pass-timing) cargo_args+=(--features lab-header-timing); output_name=veilguard-two-pass-timing ;;
  --single-pass-timing) cargo_args+=(--features lab-header-timing,lab-single-pass); output_name=veilguard-single-pass-timing ;;
  --single-pass) cargo_args+=(--features lab-single-pass); output_name=veilguard-single-pass ;;
  --single-pass-faults) cargo_args+=(--features lab-single-pass,lab-faults); output_name=veilguard-single-pass-fault ;;
  --scope-snapshot) cargo_args+=(--features lab-scope-snapshot); output_name=veilguard-scope-snapshot ;;
  --scope-snapshot-hostcalls) cargo_args+=(--features lab-scope-snapshot,lab-hostcalls); output_name=veilguard-scope-snapshot-hostcalls ;;
  --scope-snapshot-faults) cargo_args+=(--features lab-scope-snapshot,lab-faults); output_name=veilguard-scope-snapshot-fault ;;
  --rule-reuse) cargo_args+=(--features lab-rule-reuse); output_name=veilguard-rule-reuse ;;
  --rule-reuse-faults) cargo_args+=(--features lab-rule-reuse,lab-faults); output_name=veilguard-rule-reuse-fault ;;
  --borrowed-strings) cargo_args+=(--features lab-wakeup,veilguard-policy/lab-borrowed-strings); output_name=veilguard-borrowed-strings ;;
  --borrowed-strings-timing) cargo_args+=(--features lab-wakeup,lab-timing,veilguard-policy/lab-borrowed-strings); output_name=veilguard-borrowed-strings-timing ;;
  --borrowed-strings-faults) cargo_args+=(--features lab-wakeup,veilguard-policy/lab-borrowed-strings,lab-faults); output_name=veilguard-borrowed-strings-fault ;;
  --success-event) cargo_args+=(--features lab-success-event); output_name=veilguard-success-event ;;
  --success-event-faults) cargo_args+=(--features lab-success-event,lab-faults); output_name=veilguard-success-event-fault ;;
  --header-control) cargo_args+=(--features lab-header-control); output_name=veilguard-header-control ;;
  --fixed-body) cargo_args+=(--features lab-fixed-body); output_name=veilguard-fixed-body ;;
  --fixed-body-timing) cargo_args+=(--features lab-fixed-body-timing); output_name=veilguard-fixed-body-timing ;;
  --fixed-body-faults) cargo_args+=(--features lab-fixed-body,lab-faults); output_name=veilguard-fixed-body-fault ;;
  --body-timing) cargo_args+=(--features lab-body-timing); output_name=veilguard-body-timing ;;
  --hostcalls) cargo_args+=(--features lab-hostcalls); output_name=veilguard-hostcalls ;;
  --queue-timing-faults) cargo_args+=(--features lab-queue-timing,lab-faults); output_name=veilguard-queue-timing-fault ;;
  --queue-timing) cargo_args+=(--features lab-queue-timing); output_name=veilguard-queue-timing ;;
  --wakeup-timing) cargo_args+=(--features lab-wakeup,lab-timing); output_name=veilguard-wakeup-timing ;;
  --timing) cargo_args+=(--features lab-timing); output_name=veilguard-timing ;;
  --fast-poll) cargo_args+=(--features lab-fast-poll); output_name=veilguard-fast-poll ;;
  --fast-poll-timing) cargo_args+=(--features lab-fast-poll,lab-timing); output_name=veilguard-fast-poll-timing ;;
  --replacement-probe-faults) cargo_args+=(--features replacement-probe,lab-faults); output_name=veilguard-replacement-probe-fault ;;
  --replacement-probe) cargo_args+=(--features replacement-probe); output_name=veilguard-replacement-probe ;;
  --paired-faults) cargo_args+=(--features paired-filter,lab-faults); output_name=veilguard-paired-fault ;;
  *) echo 'Usage: build-wasm.sh [--request-map-timing|--two-pass-timing|--single-pass-timing|--single-pass|--single-pass-faults|--scope-snapshot|--scope-snapshot-hostcalls|--scope-snapshot-faults|--rule-reuse|--rule-reuse-faults|--borrowed-strings-timing|--borrowed-strings|--borrowed-strings-faults|--success-event|--success-event-faults|--queue-timing-faults|--queue-timing|--body-timing|--header-control|--fixed-body|--fixed-body-faults|--fixed-body-timing|--hostcalls|--wakeup-faults|--fast-poll-faults|--wakeup|--wakeup-timing|--timing|--fast-poll|--fast-poll-timing|--lab-faults|--paired|--paired-faults|--replacement-probe|--replacement-probe-faults]' >&2; exit 2 ;;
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
