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

The next comparison should measure the interval from Envoy receiving the
first upstream response byte to sending the first downstream response
byte. Recording numeric durations in the local proxy at stream completion
would allow the ordinary client to run without timing headers or internal
timestamps.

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
