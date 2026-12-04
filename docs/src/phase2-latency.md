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

The alternating comparison selected the queue build for functional mesh
testing. The original fresh-proxy result is still variable, so the performance
release gate stays open.

## How much do two identical routers differ?

We repeated the comparison with the mesh-qualified queue module and added a
pair of identical plain Envoy routers as a control. Each table entry is the
second router's or queue build's p95 minus its own reference router's p95,
in milliseconds. The reference ran first in rounds 1 and 4. Both comparisons
used the same order within each round.

| Traffic schedule | Comparison | Round 1 | Round 2 | Round 3 | Round 4 |
| --- | --- | ---: | ---: | ---: | ---: |
| Separate proxies, sustained traffic | Router vs router | +0.632 | −1.075 | +1.679 | −0.953 |
| Separate proxies, sustained traffic | Queue vs router | +5.693 | +11.964 | +13.719 | +1.965 |
| Alternating 16-request blocks | Router vs router | +0.463 | +0.151 | +0.194 | −0.467 |
| Alternating 16-request blocks | Queue vs router | +0.360 | +0.582 | +0.678 | +0.281 |

All 8,192 timed exchanges passed. The largest absolute difference between
identical routers was 1.679 ms. The queue build exceeded the 2 ms budget in
three sustained rounds and met it in all four alternating rounds. Alternating
gives each proxy idle time while the other serves traffic. The sustained
profile remains an open release gate.

### What changed under sustained traffic?

A separate diagnostic run repeated all 8,192 exchanges with the same Wasm.
The client measured TCP setup, TLS negotiation and time after TLS. Linux
cgroup counters covered warmup and measurement for each proxy. The table
summarizes the four queue-versus-router comparisons. The last two columns
are means over the slowest 13 end-to-end exchanges from each round, giving
52 observations per row.

| Schedule and proxy | CPU periods throttled | Cumulative throttling per round | TLS in slow exchanges | After TLS in slow exchanges |
| --- | ---: | ---: | ---: | ---: |
| Sustained, router | 12 / 18 | 20.6–57.6 ms | 7.31 ms | 7.55 ms |
| Sustained, queue | 16 / 21 | 96.6–138.1 ms | 13.06 ms | 10.34 ms |
| Alternating, router | 0 / 42 | 0 ms | 5.53 ms | 4.06 ms |
| Alternating, queue | 0 / 47 | 0 ms | 4.50 ms | 4.60 ms |

The sustained queue build used 481–489 ms of CPU per round. Its corresponding
routers used 405–425 ms. The extra CPU demand and throttling identify a
scheduling effect worth isolating. These counters cover the whole proxy and
cannot attribute a particular slow request to a quota period.

## Does the CPU quota period affect sustained latency?

The baseline used the original Docker one-CPU limit, which supplied 100 ms of
CPU time every 100 ms. The comparison supplied 10 ms every 10 ms. Two proxy
workers shared the same CPU allowance at both settings. The runner verified
the quota and period inside every proxy before its warmup.

Each round ran two identical routers and the queue build against its own router
control at both periods. All eight combinations of period order, comparison
order and first proxy ran once. Each proxy started fresh and served 16 warmups
and 256 timed exchanges. Both settings shared a local network, synthetic
certificates and upstream fixture within a round. A fixed 20-second pause
between rounds gave closed connections time to drain. The timed traffic used
four clients and fresh mutual-TLS connections throughout.

| Scored measurement | 100 ms period | 10 ms period |
| --- | ---: | ---: |
| Queue added p95, median of eight round deltas | 8.342 ms | 1.586 ms |
| Queue added p95, range | −0.026 to 12.509 ms | 0.712 to 2.229 ms |
| Queue rounds within the 2 ms budget | 1 / 8 | 6 / 8 |
| Largest absolute difference between identical routers | 4.715 ms | 0.787 ms |

The shorter period reduced the queue's added p95 in seven paired rounds.
The median within-round reduction was 6.670 ms. This supports a contribution
from CPU scheduling on this host. The original 100 ms benchmark remains the
release criterion.

The diagnostic run repeated the same eight rounds with client timers and
cgroup counters. CPU and throttled time below are means per proxy batch,
including warmup. TLS and after-TLS times are means over the slowest 13 timed
exchanges per round, or 104 exchanges per row.

| Period and proxy | CPU used | Cumulative throttled time | Periods throttled | TLS in slow exchanges | After TLS in slow exchanges |
| --- | ---: | ---: | ---: | ---: | ---: |
| 100 ms, router | 410.3 ms | 37.5 ms | 24 / 34 | 6.62 ms | 6.59 ms |
| 100 ms, queue | 491.9 ms | 94.0 ms | 31 / 41 | 10.22 ms | 11.69 ms |
| 10 ms, router | 405.6 ms | 72.3 ms | 259 / 359 | 4.96 ms | 5.15 ms |
| 10 ms, queue | 490.6 ms | 146.2 ms | 347 / 426 | 6.21 ms | 6.67 ms |

With more frequent replenishment the queue proxy accumulated **more** throttled
time while its slow exchanges completed sooner. CPU demand stayed near 491 ms
per batch at both periods, about 82–85 ms above the corresponding router.
The [worker CPU study](phase2-worker-cpu.md) measured the two workers directly
and tested a change to the email detector on the original sustained profile.

All 32,768 timed exchanges across the completed score and diagnostic runs
passed. The per-round p95 values are in `tests/host/quota-period.json` and
the client timings and cgroup counters are in `tests/host/quota-period-profile.json`.

Four preliminary attempts without the inter-round pause stopped during a TLS
handshake in round five. That round passed when run alone. The failed attempts
produced no complete score. The timing of the failure was consistent with
pressure on local connections, but its cause was unconfirmed.

### Reproduce the router control

Use the [local Docker setup](phase2.md#integrated-build-benchmark) and extract
the module from the pinned queue image. The runner checks its SHA-256 against
the mesh acceptance record. Run the score and diagnostics separately.
Both verify fresh handshakes and the expected bytes in both directions.

```sh
set -e
mkdir -p tmp/router-control
image=$(python3 -c 'import json; print(json.load(open("tests/mesh/phase2-wakeup-candidate.json"))["image"])')
container=$(docker create --platform linux/amd64 "$image" /plugin.wasm)
trap 'docker rm "$container" >/dev/null' EXIT
docker cp "$container:/plugin.wasm" tmp/router-control/queue.wasm
envoy=$(python3 -c 'import json; print(json.load(open("tests/host/tail-benchmark.json"))["envoy_image"])')
run_control() {
  .tools/host-tests/bin/python scripts/benchmark-router-control.py \
    --queue-module tmp/router-control/queue.wasm --image "$envoy" "$@"
}
run_control >tmp/router-control/score.json
run_control --profile >tmp/router-control/profile.json
```

The repository records both p95s and their signed difference for every round
in `tests/host/router-control.json`. The corresponding timing and CPU
observations are in `tests/host/router-control-profile.json`.

The quota-period study uses the same module and Envoy image. With the
`run_control` shell function above, run its score and diagnostics separately.
It requires local Docker with cgroup v2.

```sh
run_control --short-period-us 10000 >tmp/router-control/quota-score.json
run_control --short-period-us 10000 --profile >tmp/router-control/quota-profile.json
```

## Mesh qualification of the queue build

The same queue module ran on the inbound sidecar, mutual-TLS ingress gateway,
egress gateway hop and Service-targeted ambient waypoint. Each attachment
accepted 32 synthetic exchanges on v0.1.0, 32 on the queue build, and 32 after
rollback to v0.1.0. In each candidate batch the upstream verified the edited
request and the client verified the edited response. Both workers handled
traffic, including 31 resumed TLS sessions per candidate batch. On each
attachment the two rejected requests delivered zero upstream headers, and the
two rejected responses withheld protected headers and body bytes.

On a single HTTP/2 connection per attachment, one stream returned its edited
response while a partial request remained held on another. Finishing the
partial request with a detector match split across DATA frames caused a denial.
A response-side match was withheld, and a fresh stream succeeded after another
partial stream was cancelled. The runner verified HTTP/2 at the application
listener and checked the number of headers received upstream.

On the first waypoint HTTP/2 attempt, the isolation check reached its 60-second
deadline after a cold proxy replacement. The runner stopped before installing
the candidate for that test. Three subsequent probes confirmed isolation, and
the waypoint then passed the full HTTP/2 stage with the original deadline.

The mesh tests measured recipient-visible behavior. Determining whether the
queue notification or the fallback timer released a particular stream requires
instrumentation. The latency figures in this chapter come from the local
benchmark.

The selected public image is pinned in `tests/mesh/phase2-wakeup-candidate.json`.
For a new isolated run, pass `--candidate wakeup` at the `prepare` stage of
the [mesh qualification procedure](phase2.md#reproduce-the-mesh-qualification).
Later stages and the aggregate exporter use that saved selection. The image
contains the standard queue guest, license and notice. Timing headers are
created only by the diagnostic Docker configuration.

Cleanup removed the owned lab resources and verified the recorded WasmPlugin
CRD and shared control-plane specifications against their pre-test snapshots.

<details>
<summary>View the queue build digests and per-attachment results</summary>

```json
{{#include ../../tests/mesh/phase2-wakeup-acceptance.json}}
```

</details>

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
