# What does reading a request-header map cost?

Fetching and decoding the map took **2.79 µs per snapshot** at 8–9 fields
and **5.33 µs** at 40–41 fields. The SDK read took longer than both Rust
scans combined in **all 18 runs**. At the largest width the scans took
0.87 µs on the same requests.

| Fields observed by Wasm | SDK map read (µs) | Both scans (µs) | Paired read minus scans (µs) |
| --- | ---: | ---: | ---: |
| 8–9 | 2.794 | 0.406 | +2.334 |
| 16–17 | 3.432 | 0.517 | +2.899 |
| 40–41 | 5.329 | 0.869 | +4.469 |

![At all three widths, the six runs cluster around a higher median for the SDK map read than for the two Rust scans.](assets/request-map-timing.svg)

Adding 32 fields increased map-read time in every round. The median
within-round increase was **2.610 µs**. Each difference in the table was
also calculated within a run before taking the median. An empty clock pair
cost 0.136–0.174 µs across the three width medians.

**Decision.** Keep single-pass admission experimental. This study locates
most of the measured header-processing time inside the SDK read. Adding
fields increased both the number of per-field allocations and the bytes
transferred. The next comparison will hold the field count fixed and vary
the length of the synthetic values to measure sensitivity to byte volume.
The Phase 2 client p95 gate still requires an end-to-end run with the
uninstrumented build. [Previous scan comparison](phase2-header-timing.md) ·
[End-to-end gate results](phase2-single-pass.md)

## What is inside a map read?

The timer starts just before the Rust SDK calls
`get_map_bytes(HttpRequestHeaders)`. Envoy returns a serialized block of
header pairs. The pinned Proxy-Wasm SDK (0.2.5) decodes the block into an
owned vector of names and values. The timer stops once the SDK returns.
The interval includes the host call, transfer into the guest, decoding,
allocation and disposal of the temporary block. The returned fields stay
alive for admission and representation checks. Their later destruction is
outside the interval.

The same opt-in Wasm build separately times the method/path scan and the
representation scan. It records an empty timer pair immediately before each
operation. For each proxy run, subtract the sum of the matching empty
intervals from the operation total and divide by the number of snapshots.
The table reports the median of six run averages. All durations use the
host's elapsed clock, so worker scheduling can affect them.

## What makes the widths comparable?

The six rounds exercise every ordering of zero, eight and 32 extra synthetic
fields. A new proxy serves each width in each round. The two filter roles see
slightly different baseline maps. We verify the minimum, maximum and sum of
their field counts, so the comparisons use the sizes actually seen by Wasm.

Every run uses the same policy and 8 KiB synthetic JSON, four clients, two
Envoy workers, a one-CPU quota per 100 ms and a 128 MiB proxy limit. Each of
the 18 proxies serves 16 warmups and 256 timed exchanges over fresh HTTP/1.1
connections with full downstream TLS 1.3 mutual authentication. Both roles
read the map on every request. Guest totals therefore include 9,792 map reads
across 4,608 timed exchanges and 288 warmups.

The fixture verifies the forwarded request bytes and the client verifies the
edited response. Each proxy must emit 272 success events in each direction.
Before scoring, a bad route with an unsupported content type must give a
scope denial. The same content type on the admitted route must give a header
denial. Both checks run at every width and confirm the fixture receives
nothing. A separate split-response test verifies the final-byte hold.

Only aggregate timings, counts, build identifiers and fixed lab settings
enter the stored record. The local fixture runs on stock Envoy.

## Reproduce locally

Read the stored result with

```sh
python3 scripts/summarize-rate-sweep.py tests/host/request-map-timing.json
```

For a fresh measurement, start Docker and prepare the
[host-test Python environment](phase1.md#reproduce-locally). Run from the
repository root.

```sh
set -e
study="$PWD/tmp/request-map-replay"
mkdir -p "$study/runner"
git archive 92384df | tar -x -C "$study/runner"
(cd "$study/runner" && bash scripts/build-wasm.sh --request-map-timing)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-header-timing.py" \
  --request-map "$study/runner/dist/veilguard-request-map-timing.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
