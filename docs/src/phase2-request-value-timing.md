# What do longer header values cost?

With eight added fields, the SDK map read took **13.51 µs** at 16 bytes per
value, **31.51 µs** at 128 bytes and **13.41 µs** at 1,024 bytes. Across
these six rounds, read time showed **no consistent increase with value
length**. The map read took longer than the two Rust admission scans
combined in every run.

| Bytes per value | Total added value bytes | SDK map read (µs) | Both scans (µs) |
| ---: | ---: | ---: | ---: |
| 16 | 128 | 13.506 | 1.797 |
| 128 | 1,024 | 31.515 | 1.871 |
| 1,024 | 8,192 | 13.406 | 1.678 |

![The median SDK read peaks at 128 bytes. Individual run averages at that length range from about 12 to 47 microseconds.](assets/request-value-timing.svg)

Comparing the longest value with the shortest **within the same round**,
the map read was slower in **four of six rounds**. The median paired
increase was **2.65 µs**, with differences ranging from **−5.12 to
+26.35 µs**. Subtracting the independently computed medians in the table
would hide that variation.

The previous field-count study measured 3.43 µs for the same eight
16-byte values and the same Wasm binary. This study ran in a separate session and
added a recipient-side check of the eight values on every forwarded request. The
discrepancy makes a cross-session estimate of cost per byte unreliable.
We followed up with two identical 128-byte controls per round and measured
worker CPU time and run-queue wait. [Paired control results](phase2-request-value-controls.md)

The Phase 2 client p95 gate remains open. [Earlier map timings](phase2-request-map-timing.md) ·
[End-to-end gate results](phase2-single-pass.md)

## How did we isolate the value length?

The client always sent the same eight field names. Each value contained
16, 128 or 1,024 ASCII bytes, giving 128, 1,024 or 8,192 bytes of added
values per request. Names, path, policy and 8 KiB JSON body stayed fixed.
The two filter roles recorded maps with 16 or 17 fields across the runs. The
upstream fixture required all eight synthetic names exactly once, with
byte-for-byte matching values, before it returned success.

The Wasm module and Envoy image have the same digests as in the
[field-count experiment](phase2-request-map-timing.md). In each of six rounds
a fresh proxy served each value length. All six orderings ran once. Each proxy
used two workers, a 100 ms CPU quota per 100 ms period and a 128 MiB memory limit. Four clients
opened fresh HTTP/1.1 connections with full downstream TLS 1.3 mutual
authentication.

The SDK timer surrounds the call that returns the owned request-header map.
Separate timers measure the Rust method/path and representation scans on
that map. Each timer has a matching empty pair of clock reads. For each
run, subtract those empty intervals from the measured totals, then divide
by 544 snapshots. The table gives medians of six run averages. The paired
change compares the two endpoint lengths *within* each round before taking
the median. The elapsed clock can include worker scheduling.

## What did the fixture verify?

Each of the 18 proxies handled 16 warmups and 256 timed exchanges. The
upstream checked the eight synthetic values and the edited request body
on all 4,896 exchanges. As a separate check of the fixture itself, at each
length it accepted one complete field set and rejected both a missing field
and a value shortened by one byte. The client checked the edited response body.
Each proxy emitted 272 successful decisions in each direction and recorded
544 map reads across the two roles. The timing totals include the warmups.

At each value length the preflight checked that a bad route with an
unsupported content type produced a scope denial, and the same content
type on an admitted route produced a header denial. Both denials stopped
before the fixture. A separate split-response test checked that the
enforcing proxy waited for the final byte. The stored record contains
aggregate counts, timings, lab settings and build digests.

## Reproduce locally

To inspect the stored measurements, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/request-value-timing.json
```

For a fresh run, start Docker and prepare the
[host-test Python environment](phase1.md#reproduce-locally). From the
repository root, run

```sh
set -e
study="$PWD/tmp/request-value-replay"
mkdir -p "$study/runner"
git archive 6a5c44d | tar -x -C "$study/runner"
(cd "$study/runner" && bash scripts/build-wasm.sh --request-map-timing)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-header-timing.py" \
  --request-map "$study/runner/dist/veilguard-request-map-timing.wasm" \
  --vary-value-bytes >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
