# Which part of a slow request is VeilGuard waiting for?

On 8 KiB JSON, the queue prototype spent **0.24 ms** waiting for approval
across both directions in its slowest exchanges. The same exchanges averaged
**24.35 ms** end to end. The client spent **10.72 ms** establishing TLS, and
the upstream took **4.19 ms** from the start of the request write to the first
response byte. These are means from the same 52 exchanges.

## Selecting a mesh test build

The release target is at most 2 ms added p95 over the router on fresh mutual-TLS
connections. Both comparisons below used the ordinary binaries, four clients,
two Envoy workers, one proxy CPU and a 128 MiB proxy memory limit. Each round
included 256 timed exchanges per profile following 16 warmups.

| Candidate and comparison | Round 1 | Round 2 | Round 3 | Round 4 | Within target |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 ms polling, separate proxy runs | −1.46 ms | 0.27 ms | 4.77 ms | −0.52 ms | 3/4 |
| Queue, separate proxy runs | 1.33 ms | 6.17 ms | 11.69 ms | 4.57 ms | 1/4 |
| 1 ms polling, alternating traffic | 1.89 ms | 1.01 ms | 0.97 ms | 2.08 ms | 3/4 |
| Queue, alternating traffic | −0.57 ms | 1.37 ms | −0.30 ms | −0.91 ms | 4/4 |

Separate runs followed the historical benchmark and rotated profile order.
The cross-check kept a candidate and its router control running in separate
capped containers. Four clients sent a block of 16 requests to one proxy,
then 16 to the other. The first proxy alternated between windows. This reduces
the time between observations of the two profiles. Negative deltas mean the
router's measured p95 was higher in that round.

**Select the queue build for four-attachment functional qualification.** It
had the shortest measured holder waits and met the target in all four
alternating comparisons. The original fresh-proxy result is still variable,
so the performance release gate stays open. The existing mesh acceptance
record applies to the earlier 10 ms candidate. Functional checks on the queue
image exercise enforcement and rollback. A successful response alone cannot
show whether the queue or its timer fallback released a stream.

The selected public image is pinned in `tests/mesh/phase2-wakeup-candidate.json`.
For a new isolated run, pass `--candidate wakeup` at the `prepare` stage of
the [mesh qualification procedure](phase2.md#reproduce-the-mesh-qualification).
Later stages and the aggregate exporter use that saved selection. The image
contains the standard queue guest, license and notice. Timing headers are
created only by the diagnostic Docker configuration.

## Measuring a single exchange

The client times TCP setup, TLS negotiation, the complete exchange and the
interval from receiving the response headers through reading the body and
closing the connection. It verifies a fresh authenticated session and the
expected output bytes. The upstream fixture only returns a successful response
after verifying the request representation.

A local Envoy response filter reads two stream-local Wasm samples after the
holder releases the response. It returns their durations and release sources
alongside Envoy's upstream timings to the synthetic client. This connects the
stages on a single HTTP/1.1 response without recording any request ID. The
ordinary scored runs omit the observation filter and use uninstrumented Wasm.
The upstream interval spans `US_TX_BEG` to `US_RX_BEG`. Connection acquisition
occurs earlier in the exchange. [Envoy timing operators](https://www.envoyproxy.io/docs/envoy/v1.40.2/configuration/advanced/substitution_formatter.html)

The diagnostic starts used the same four-client load. For each profile, the
table averages the slowest 13 of 256 exchanges from each of four starts.

| Profile | End to end | TLS | Both holder waits | Both policy evaluations | Upstream to first byte | Other elapsed time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Router | 15.30 ms | 9.35 ms | — | — | 1.37 ms | 4.59 ms |
| 10 ms timer | 29.52 ms | 5.83 ms | 18.95 ms | 0.05 ms | 0.49 ms | 4.20 ms |
| 1 ms timer | 14.23 ms | 5.62 ms | 2.10 ms | 0.05 ms | 1.40 ms | 5.06 ms |
| Queue | 24.35 ms | 10.72 ms | 0.24 ms | 0.05 ms | 4.19 ms | 9.16 ms |

For the queue, the other 243 requests per start averaged **5.87 ms** total,
**3.07 ms** in TLS and **0.64 ms** upstream. In the slow cohort, the 9.16 ms
of other elapsed time included 0.20 ms for TCP, 1.28 ms before the upstream
write outside guest evaluation and waiting, and 0.07 ms reading the response
body and closing. The remaining 7.62 ms spans unmeasured client, proxy and
transport work. The measurements do not identify a single cause for it.

## Reproduce locally

Use the [local benchmark setup and digest-pinned module extraction](phase2.md#integrated-build-benchmark).
Run the study with the two scored prototypes and their diagnostic variants.

```sh
set -e
for variant in fast-poll wakeup timing fast-poll-timing wakeup-timing; do
  bash scripts/build-wasm.sh "--$variant"
done
.tools/host-tests/bin/python scripts/benchmark-tail.py \
  --qualified-module tmp/holder-bench/qualified.wasm \
  --image envoyproxy/envoy@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb
```

All 12,288 timed exchanges succeeded. The per-round scores, post-handshake
p95s, release-source counts, cohort means and Wasm digests are recorded in
`tests/host/tail-benchmark.json`.
