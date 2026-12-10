# Does fat link-time optimization improve the retained filter?

**Keep thin LTO for the retained Wasm build.** Fat LTO added a median
**5.609 ms at client p95** over the plain router. It met the +2 ms target
in **one of eight rounds**. Each of the two thin controls also met the
target once. The Phase 2 latency gate remains open.

| Build | Median added p95 over the router | Rounds at or below +2 ms | Median worker CPU per batch |
| --- | ---: | ---: | ---: |
| Plain router | Baseline | — | 389.216 ms |
| Thin LTO, control A | +4.711 ms | 1/8 | 458.388 ms |
| Thin LTO, control B | +7.430 ms | 1/8 | 458.705 ms |
| Fat LTO | +5.609 ms | 1/8 | 454.692 ms |

Comparing fat with the mean of both thin controls **within each round**
gave a median change of **+0.904 ms at client p95** and **−1.816 ms of
worker CPU per batch**. The identical thin controls themselves differed by
a median absolute **4.653 ms at p95** and **4.803 ms of worker CPU**.
Fat's p95 was below both thin controls once, between them five times, and
above both twice. Its worker CPU was below both four times, between them
twice and above both twice. These are eight local observations on the
one-CPU full-handshake profile. [Retained-build repeatability](phase2-repeatability.md)

![Eight rounds comparing the fat build with two thin controls. Fat cleared the p95 target in round three. Its worker CPU fell on both sides of the thin control range across rounds.](assets/lto.svg)

All **8,192 timed exchanges** passed the byte checks and completed a full
TLS 1.3 handshake. Including warmup, each enforcing profile produced
exactly **2,176 success events per direction**.

The next trial will use the existing request-header snapshot to read the
method and path when the filter already needs that snapshot for representation
checks. Verify route admission, request-only and response-only policies, and
denials before comparing host calls and end-to-end latency.
[Earlier header-read measurements](phase2-hostcalls.md)

## What changed in the module?

We compiled the retained source at `557ae48` with Rust 1.100.0. Both builds
used the locked dependencies, wakeup feature, release profile, one codegen
unit and the same Wasm memory limit. The only build setting varied was
`CARGO_PROFILE_RELEASE_LTO`. Thin and fat control how LLVM optimizes code
across crates at link time.

Both ordinary binaries were **384,792 bytes**. The function, element and
code sections differed. Imports, exports, memory declarations and data
sections matched byte for byte. The thin build reproduced the previously
qualified module digest. A separate clean build reproduced the fat binary.

| LTO mode | SHA-256 of the ordinary Wasm binary |
| --- | --- |
| Thin | `88486bca7b7b7ebbdabc37afc642a6528c05cfd0daf7f2c49a484dd74f9e08e7` |
| Fat | `ab7483eb7cf1d1a9f8305a08b9158e55a2d5f48a536ce9cc530b082f6341962e` |

## What passed on the wire?

Both builds agreed with the native Rust CLI on all 16 detector cases.
The local Envoy tests checked exact edited bytes, blocked requests before
recipient headers arrived, and withheld response bytes during split-body
inspection. The HTTP/2 tests covered concurrent streams, cancellation and
recovery. Separate fault-injection builds exercised failed write verification,
expired deadlines and premature wakeup hints.

With fat and thin installed on opposite filter roles, edits still matched.
An in-flight stream completed under its admitted configuration while a fresh
request with mismatched policies was denied. Both role updates rolled back
to the thin build successfully.

## How to read the comparison

Each round used four fresh proxies. One ran the plain router, two loaded the
same thin Wasm file, and one loaded the fat file. Across eight rounds each
configuration occupied each position twice. Each proxy had two workers
sharing one CPU with a 100 ms quota period and a 128 MiB memory limit.
Four clients sent 8 KiB synthetic JSON over fresh HTTP/1.1 connections.
The downstream used a verified full TLS 1.3 handshake with mutual authentication
for every exchange.

The +2 ms verdict subtracts the shared router's p95 from each filter's p95
in the same round. The build comparison subtracts the mean of the two thin
runs from the fat run before taking the median across rounds. The control
gap takes the absolute difference between the two thin runs in each round.
Client p95 covers 256 timed exchanges per proxy. Worker CPU sums the scheduler
runtime of both workers through 16 warmups and the timed exchanges.

## Reproduce locally

To summarize the stored measurements, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/lto.json
```

For a fresh run, start Docker and use the repository's [host-test Python environment](phase1.md#reproduce-locally).
From the repository root, run

```sh
set -e
study="$PWD/tmp/lto-replay"
mkdir -p "$study/source" "$study/runner" "$study/thin" "$study/fat"
git archive 557ae48 | tar -x -C "$study/source"
git archive f079fff | tar -x -C "$study/runner"
for mode in thin fat; do
  (cd "$study/source" &&
    CARGO_PROFILE_RELEASE_LTO="$mode" bash scripts/build-wasm.sh --wakeup &&
    CARGO_PROFILE_RELEASE_LTO="$mode" bash scripts/build-wasm.sh --wakeup-faults)
  cp "$study/source/dist/veilguard-wakeup.wasm" "$study/source/dist/veilguard-wakeup-fault.wasm" "$study/$mode/"
done
(cd "$study/runner" && cargo build --locked -p veilguard-cli)
runner="$study/runner/scripts"
thin="$study/thin/veilguard-wakeup.wasm"
image=$(python3 -c 'import json; print(json.load(open("tests/host/repeatability.json"))["envoy_image"])')
.tools/host-tests/bin/python "$runner/test-policy-host.py" --image "$image" \
  --variant wakeup --module-dir "$study/thin"
.tools/host-tests/bin/python "$runner/test-policy-host.py" --image "$image" \
  --variant wakeup --module-dir "$study/fat" --rollback-module "$thin"
.tools/host-tests/bin/python "$runner/benchmark-sustained-release.py" \
  --retained "$thin" --fat-lto "$study/fat/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$runner/summarize-rate-sweep.py" "$study/results.json"
```
