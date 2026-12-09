# Where does Envoy spend time before the upstream responds?

The [ordinary HTTPS study](phase2-rate-sweep.md#what-happened-between-the-request-write-and-the-response-headers)
placed 59.02% of VeilGuard's measured late-start overlap in the interval
between completing a request write and receiving complete response headers.
This experiment measures two intervals inside Envoy on the same exchanges.

| Envoy interval | Starts | Ends | Work covered |
| --- | --- | --- | --- |
| Before forwarding | First downstream request byte (`DS_RX_BEG`) | First upstream request byte sent (`US_TX_BEG`) | Request handling before the upstream write, including time acquiring an upstream connection |
| Upstream to first response byte | First upstream request byte sent (`US_TX_BEG`) | First upstream response byte received (`US_RX_BEG`) | Sending the request, fixture and transport work, and receiving the start of the response |

## How are the measurements associated?

Four clients schedule 550 requests/s on fresh authenticated connections.
In the observed runs, the local proxy returns two integer microsecond
durations with each synthetic response using Envoy's existing
`COMMON_DURATION` formatter. The client checks that each timing field
is present exactly once and contains a bounded decimal value. It also
checks the response bytes and records request-write completion and
response-header receipt using the ordinary HTTPS connection path.

Each client associates a delayed start with its own immediately preceding
exchange, including the final warmup when the first timed start is late.
The report groups predecessors for all timed starts, starts at least one
request slot late, and the subset of those late starts whose delay
overlapped the preceding response-header wait. One slot at this rate is
1/550 s. Only aggregate counts and durations are retained.

The Envoy columns describe the full server intervals for those selected
exchanges. The client header wait has different endpoints and runs on a
different clock. In particular, Envoy can receive part of the request
before the client's write returns, and the client can still be waiting
after Envoy receives the first response byte.

Eight rounds balance the order of plain router and VeilGuard runs, with
and without observation. The controls use the ordinary client without
internal timestamps and the proxy without the timing filter. All runs
use the same 8 KiB fixture and two-worker, one-CPU budget. A comparable
pair must meet the [scheduled-load checks](phase2-rate-sweep.md#how-to-read-the-comparison)
on both proxies.

## Which interval was longer?

Across the **114 VeilGuard exchanges** whose client header wait overlapped
the next late start, Envoy averaged **0.700 ms before forwarding** and
**0.831 ms from forwarding to the first upstream response byte**. The
upstream interval was longer on 76 exchanges and the pre-forward interval
was longer on 38. Both intervals grew relative to the averages for all
VeilGuard predecessors.

| Observed proxy and selection | Exchanges | Mean before forwarding | Mean upstream to first byte | Mean client wait for complete headers |
| --- | ---: | ---: | ---: | ---: |
| Router, all predecessors | 2,048 | 0.210 ms | 0.479 ms | 1.791 ms |
| Router, header wait overlapped a late start | 160 | 0.379 ms | 0.959 ms | 3.602 ms |
| VeilGuard, all predecessors | 2,048 | 0.371 ms | 0.536 ms | 2.258 ms |
| VeilGuard, header wait overlapped a late start | 114 | 0.700 ms | 0.831 ms | 3.843 ms |

Each mean weights exchanges equally. All eight rounds contributed to the
114-exchange VeilGuard subset. Giving each round equal weight and taking
the median of its means yields 0.715 ms before forwarding and 0.813 ms
upstream. The client header-wait column provides context for those same
requests. Subtracting the server means from it would mix intervals with
different endpoints.

![Mean durations on the router and VeilGuard. For VeilGuard the pre-forward and upstream intervals both grew among exchanges whose header wait overlapped a late start.](assets/envoy-upstream-timing.svg)

## How well did the controls match?

All **8,192 timed exchanges** returned the expected bytes. Five ordinary
router–VeilGuard pairs met the load checks. Their median added exchange
p95 was **+0.071 ms**, and all five were within 2 ms. All eight attempted
ordinary pairs were also within 2 ms, with a median of +0.235 ms.

| Configuration | Qualifying pairs | Median added p95 in qualifying pairs | Late router starts | Late VeilGuard starts | Throttled VeilGuard runs |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ordinary control | 5/8 | +0.071 ms | 95 | 108 | 1/8 |
| Envoy observation and client timestamps | 1/8 | +1.021 ms | 161 | 115 | 2/8 |

The one qualifying observed pair contained eight selected VeilGuard
exchanges. They averaged **1.027 ms before forwarding and 0.629 ms
upstream**, reversing the ordering across all observed rounds. Its router
contributed just one selected exchange. This limits any conclusion about
which interval dominates at matched load.

Within rounds, observation shifted VeilGuard exchange p95 by a median
+0.456 ms and router p95 by +0.486 ms. These shifts include the timing
filter, the response fields and client instrumentation. The sustained
fresh-connection release gate remains open.

The [stream-completion study](#how-long-does-envoy-take-to-start-sending-the-response-downstream)
measures the next interval with the ordinary client and proxy-side timing.

## Reproduce the comparison

Use the [local Docker setup](phase2.md#integrated-build-benchmark).
Run both the ordinary controls and the observed proxies in one invocation.

```sh
set -e
study="$PWD/tmp/envoy-phases-replay"
mkdir -p "$study/source/tmp"
git archive 2edd0f5 | tar -x -C "$study/source"
(cd "$study/source" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/source/scripts/benchmark-connection-reuse.py" \
  --envoy-phases --queue-module "$study/source/dist/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$study/source/scripts/summarize-rate-sweep.py" "$study/results.json"
```

To inspect the saved aggregates, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/envoy-phases.json
```

## How long does Envoy take to start sending the response downstream?

The completion experiment uses the ordinary HTTPS client throughout.
In each of eight rounds it sends fresh mTLS requests to four new proxies:
the plain router and the retained VeilGuard build, each with completion
logging on and off. Every run uses the two-worker, one-CPU budget and a
schedule of 550 requests/s. The observed proxies write four integer
microsecond durations per completed stream to a file inside their own
local containers. The logger adds no fields to requests or responses.

| Recorded interval | Envoy timing boundaries |
| --- | --- |
| Before forwarding upstream | `DS_RX_BEG` to `US_TX_BEG` |
| Upstream to first response byte | `US_TX_BEG` to `US_RX_BEG` |
| First upstream response byte to first downstream response byte | `US_RX_BEG` to `DS_TX_BEG` |
| Total to first downstream response byte | `DS_RX_BEG` to `DS_TX_BEG` |

After the client completes and the CPU counters are read, the runner stops
the observed proxy, reads its flushed file and checks for exactly 272
records. It verifies all four fields and reconciles the three consecutive
intervals with the total on every stream, allowing up to 2 µs for
independent truncation. Only counts, sums and quantiles are saved.

The proxy statistics include all 16 warmup and 256 timed requests. A
second group contains streams at or above the batch's p95 **total to first
downstream byte**, retaining ties. All three interval means for that group
use the same streams. Client latency and load qualification use the 256
timed requests per proxy. Without per-request identifiers, the server
groups and individual late client starts cannot be joined.

### What did Envoy measure on the response path?

Across 2,176 completed streams per observed proxy profile, the interval
from the first upstream response byte to the first downstream byte averaged
**0.204 ms with VeilGuard** and **0.014 ms on the plain router**. Its p95
was higher with VeilGuard in every round. The median within-round p95
difference was **+0.403 ms** across all eight pairs and **+0.377 ms**
in the three pairs that met the load checks.

| Proxy and stream selection | Streams | Before forwarding | Upstream to first response byte | First upstream to first downstream response byte | Total to first downstream byte |
| --- | ---: | ---: | ---: | ---: | ---: |
| Router, all | 2,176 | 0.194 ms | 0.452 ms | 0.014 ms | 0.660 ms |
| VeilGuard, all | 2,176 | 0.370 ms | 0.521 ms | 0.204 ms | 1.096 ms |
| Router, at or above total p95 | 120 | 0.435 ms | 1.299 ms | 0.016 ms | 1.750 ms |
| VeilGuard, at or above total p95 | 120 | 0.854 ms | 1.226 ms | 0.413 ms | 2.494 ms |

The table shows stream-weighted means. The upstream wait was the longest
mean stage in the slow group on both proxies. VeilGuard also spent more
time before forwarding and after the first upstream response byte arrived.
The response interval can include receiving the rest of the upstream body,
inspection, editing and releasing the response. The two byte boundaries
alone cannot distinguish their contributions.

![Three consecutive Envoy intervals, from initial request receipt to the first downstream response byte. The response stage averaged 0.413 ms in VeilGuard's slow group and 0.016 ms in the router's.](assets/stream-completion.svg)

### What did the ordinary client observe?

All **8,192 timed exchanges** returned the expected bytes. The 16 proxies
with logging enabled produced exactly **4,352 numeric stream records**,
including warmup. The ordinary client used identical request code in both
configurations.

| Completion logging | Qualifying pairs | Median added exchange p95 in qualifying pairs | Late router starts | Late VeilGuard starts | Throttled VeilGuard runs |
| --- | ---: | ---: | ---: | ---: | ---: |
| Off | 5/8 | −0.508 ms | 75 | 110 | 1/8 |
| On | 3/8 | +0.544 ms | 78 | 88 | 0/8 |

Across all eight attempted pairs, the client measured median added p95
of +0.565 ms with logging off and +0.598 ms with logging on. Within each
round, switching logging on shifted VeilGuard's client p95 by a median
+0.391 ms and the router's by −0.622 ms. The local paced study locates a
repeatable response-path cost. The sustained fresh-connection release gate
remains open.

The [last upstream byte study](#does-envoy-start-sending-before-the-upstream-body-is-complete)
splits the response interval using the end of upstream reception.

### Reproduce the completion measurements

Use the local Docker environment above. Both configurations run in one
invocation to preserve the within-round comparisons.

```sh
set -e
study="$PWD/tmp/stream-completion-replay"
mkdir -p "$study/source/tmp"
git archive 6a198f9 | tar -x -C "$study/source"
(cd "$study/source" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/source/scripts/benchmark-connection-reuse.py" \
  --stream-completion --queue-module "$study/source/dist/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$study/source/scripts/summarize-rate-sweep.py" "$study/results.json"
```

To inspect the saved aggregates, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/stream-completion.json
```

## Does Envoy start sending before the upstream body is complete?

The next experiment adds Envoy's last upstream response byte
(`US_RX_END`) to the completion record. Both proxies run the same ordinary
client at 550 requests/s. Each observed stream supplies two durations from
the same origin, the first upstream response byte (`US_RX_BEG`).

| Comparison | Interpretation |
| --- | --- |
| First downstream byte comes earlier | Envoy starts sending the response while upstream reception continues. |
| Last upstream byte comes earlier | The remaining time until the first downstream byte elapses after upstream reception. |
| Equal recorded durations | The order is unresolved at microsecond precision. |

For each stream, subtract the upstream reception duration from the time to
the first downstream byte. A negative difference records early forwarding.
A positive difference gives the **post-receipt wait**. The smaller of the
two durations gives the portion of the forwarding interval that elapsed
during reception. Those two portions add back to the original forwarding
interval on each stream. A separate duration from the first downstream
request byte to the last upstream response byte cross-checks the new
boundary within the same 2 µs truncation allowance as the previous study.

Before the timed rounds, the fixture deliberately withholds the final byte
of a valid response. The preflight requires the router client to receive
headers before release. On VeilGuard it checks that the headers are still
held, releases the byte and verifies the entire edited response. The
completion record for each proxy must agree with the order seen by the
client. These two preflight streams are excluded from the measured batches.

### How much time elapsed after the last upstream byte?

**VeilGuard started sending downstream after upstream reception finished
on all 2,176 observed streams.** The plain router started sending before
reception finished on all 2,176 of its streams. There were no ties at
microsecond precision. On average, the router started its response
27.3 µs before the last upstream byte. VeilGuard started 141.2 µs after it.

| Observed profile and selection | Streams | Forwarding interval during receipt | Wait after receipt | First upstream to first downstream byte |
| --- | ---: | ---: | ---: | ---: |
| Router, all | 2,176 | 14.7 µs | 0.0 µs | 14.7 µs |
| VeilGuard, all | 2,176 | 69.4 µs | 141.2 µs | 210.6 µs |
| Router, at or above total p95 | 120 | 18.9 µs | 0.0 µs | 18.9 µs |
| VeilGuard, at or above total p95 | 120 | 130.5 µs | 271.6 µs | 402.1 µs |

The table shows stream-weighted means. The time after receipt made up
**67.06%** of VeilGuard's forwarding interval across all streams and
**67.54%** in the group at or above each batch's total p95. In the two
observed pairs that met the load checks, the mean post-receipt wait was
140.8 µs across 544 VeilGuard streams. Its median paired p95 excess over
the router was 335 µs across all eight pairs and 356.5 µs in the two
qualifying pairs.

![Mean response-forwarding time during and after upstream reception. The router started during receipt, while VeilGuard spent about two thirds of the interval after receipt.](assets/response-body-end.svg)

### What did the ordinary controls score?

All **8,192 timed exchanges** passed the exact-byte checks. The 16 observed
proxies produced **4,352 completion records** including warmup. Two pairs
met the scheduled-load checks in each configuration.

| Completion logging | Qualifying pairs | Median added exchange p95 in qualifying pairs | Qualifying pairs within 2 ms | Late starts, router / VeilGuard |
| --- | ---: | ---: | ---: | ---: |
| Off | 2/8 | +1.837 ms | 1/2 | 361 / 319 |
| On | 2/8 | +0.764 ms | 2/2 | 122 / 107 |

Across all eight attempted pairs, added client p95 had a median of
+0.157 ms with logging off and +0.205 ms with logging on. Six ordinary
pairs and eight observed pairs were within 2 ms across those attempts.
The small qualifying subsets limit the end-to-end comparison. The
sustained fresh-connection release gate remains open.

The next experiment should use the existing diagnostic Wasm timings to
measure response policy evaluation and the wait for the holder to release
the response on the same streams as the post-receipt measurement. Compare
with the retained build at the same load. This will help identify which
part of the measured 141.2 µs is worth optimizing while preserving the
full-body approval check.

### Reproduce the final-byte comparison

Use the local Docker setup above. One invocation runs the held-byte
preflight, ordinary controls and observed proxies.

```sh
set -e
study="$PWD/tmp/body-end-replay"
mkdir -p "$study/source/tmp"
git archive 57b5674 | tar -x -C "$study/source"
(cd "$study/source" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/source/scripts/benchmark-connection-reuse.py" \
  --body-end --queue-module "$study/source/dist/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$study/source/scripts/summarize-rate-sweep.py" "$study/results.json"
```

To inspect the saved aggregates, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/body-end.json
```
