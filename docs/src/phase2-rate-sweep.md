# When does CPU throttling return?

On the [200 requests/s workload](phase2-throttle-phases.md#did-the-fresh-connection-penalty-persist),
the two-worker Envoy recorded zero throttled periods. On the earlier
sustained workload, fresh VeilGuard connections completed a median
607 requests/s and exceeded the 2 ms added-p95 target in six of eight rounds.
This experiment tests three rates between those observations.

| Scheduled rate | Time between request slots | Time between slots for each client |
| ---: | ---: | ---: |
| 300 requests/s | 3.33 ms | 13.33 ms |
| 450 requests/s | 2.22 ms | 8.89 ms |
| 600 requests/s | 1.67 ms | 6.67 ms |

## How to read the comparison

Each round runs the plain router and the retained VeilGuard Wasm on fresh
and reused mTLS connections at each rate. Within a round, the same four
clients send 16 warmups and 256 timed requests to each new proxy. Every
response must match the expected bytes. The two workers share one CPU
with a 100 ms quota period. The rates rotate through all six possible
orders in the first six rounds. At each rate, every proxy and connection
combination occupies each position twice over eight rounds.

A run qualifies if both its actual start rate and completed throughput
are within 5% of the scheduled rate, and its p95 start delay is less
than one request slot. At 600 requests/s the slot is exactly 1/600 s.
The analysis uses the count of requests that missed a slot before any
rounding to milliseconds. The runner's p95 is the 243rd sorted value
out of 256, so up to 13 late starts satisfy the delay check.

Within each round and connection mode, subtract the router's p95 from
VeilGuard's p95. A **comparable pair** requires both of those runs to
qualify. Comparing fresh with reused connections at a common load
requires **all four runs** to qualify. The report retains every run and
gives each subset's sample size. CPU-period counts include warmup.

## What changed as the rate rose?

**Throttling first appeared at the 600 requests/s step.** Every fresh
VeilGuard run at that rate was throttled, for a total of 24 out of 47
quota periods. The fresh router and both reused-connection profiles recorded
zero throttled periods. Across all four profiles, there were zero throttled
periods out of 321 at 300 requests/s and zero out of 225 at 450 requests/s.
All **24,576 timed exchanges** returned the expected bytes.

| Offered requests/s | Comparable fresh pairs | Median added fresh p95 | Comparable reused pairs | Median added reused p95 | Rounds with all four runs comparable |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 300 | 8/8 | +0.22 ms | 4/8 | −0.16 ms | 4/8 |
| 450 | 7/8 | +1.35 ms | 4/8 | +0.17 ms | 4/8 |
| 600 | 0/8 | — | 6/8 | +0.73 ms | 0/8 |

The latency columns use the qualifying pairs for each mode. Restricting
both modes to the same four fully comparable rounds at each lower rate
gives fresh and reused medians of +0.20 and −0.16 ms at 300 requests/s,
and +0.73 and +0.17 ms at 450 requests/s.

![Counts of runs meeting both load checks and runs recording CPU throttling. At 600 requests/s all eight fresh VeilGuard runs were throttled and all eight missed the load checks.](assets/rate-sweep.svg)

### Why is the fresh estimate missing at 600 requests/s?

Fresh VeilGuard runs completed a median **590.38 requests/s**. Six of eight
met both rate bounds, but all eight exceeded the 1.67 ms p95 start-delay
limit. The median of their p95 start delays was **8.60 ms**. Two runs missed
narrowly, each with 14 late starts where 13 were allowed. The most delayed
run had 241 late starts out of 256.

Including every attempted fresh pair gives +2.72 ms median added exchange
p95, or +5.39 ms when measured from the scheduled start. Those numbers
describe the attempted workload. With zero qualifying pairs, the sweep
cannot estimate VeilGuard's fresh-connection penalty at a matched 600
requests/s. At the same rate, all six comparable reused pairs were within
2 ms and neither reused proxy recorded any throttling.

The [500 and 550 requests/s experiment](#how-much-start-delay-overlaps-the-preceding-exchange)
measures how much delay elapsed during each client's preceding exchange.
The sustained fresh-connection release gate remains open.

## Reproduce the sweep

Use the [local Docker setup](phase2.md#integrated-build-benchmark). From
the repository root, build the pinned Wasm and run the complete rotated
schedule in one process.

```sh
set -e
study="$PWD/tmp/rate-sweep-replay"
mkdir -p "$study/source/tmp"
git archive e92f6c1 | tar -x -C "$study/source"
(cd "$study/source" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/source/scripts/benchmark-connection-reuse.py" \
  --rate-sweep --queue-module "$study/source/dist/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$study/source/scripts/summarize-rate-sweep.py" "$study/results.json"
```

To inspect the recorded results without running Envoy, use

```sh
python3 scripts/summarize-rate-sweep.py tests/host/rate-sweep.json
```

## How much start delay overlaps the preceding exchange?

At 500 requests/s a new slot opens every 2 ms and the same client is due
again after 8 ms. At 550 requests/s those intervals are about 1.82 and
7.27 ms. Each rate goes first in four of eight rounds. Both rates use the
same four proxy and connection combinations, qualification checks and 8 KiB
fixture as the preceding sweep.

The client records the scheduled and actual starts of each timed request,
and the actual start and end of its own previous exchange. For the first
timed request that exchange is the final warmup. The benchmark splits
each interval from deadline to actual start into three parts:

| Portion of start delay | What the client clock measures |
| --- | --- |
| Before the previous exchange started | The current deadline had already passed when the preceding exchange began. |
| During the previous exchange | The intersection of the start delay with the preceding exchange's measured lifetime. |
| After the previous exchange ended | Time from the later of the current deadline and the previous completion until the client starts the current exchange. |

The three durations sum exactly to that request's start delay. The middle
portion includes all work observed by the client during an exchange,
including connection setup for fresh mTLS. Delays before the preceding
exchange starts can accumulate across several missed deadlines.

The runner totals these durations after traffic completes, once over all
timed requests and once over starts at least one full slot late.
The report gives the overlap as a share of total delay and the median
of the individual run shares. The saved delay breakdown contains counts
and summed durations.

### What held up the fresh clients?

At 550 requests/s, **all 183 fresh VeilGuard starts at least one slot
late** had a delay window that overlapped the preceding exchange. Across
those requests, 87.88% of the total delay elapsed during that exchange,
12.02% before it started and 0.10% after it finished. The plain router
had 50 such late starts and all 50 overlapped. Reused VeilGuard connections
had 66 late starts, of which eight overlapped.

| Offered requests/s | VeilGuard mode | Starts at least one slot late, out of 2,048 | Of those, overlapping previous exchange | Total delay of late starts | Share during previous exchange |
| ---: | --- | ---: | ---: | ---: | ---: |
| 500 | Fresh | 141 | 135 | 1,797.7 ms | 47.88% |
| 500 | Reused | 46 | 0 | 134.2 ms | 0.00% |
| 550 | Fresh | 183 | 183 | 1,020.7 ms | 87.88% |
| 550 | Reused | 66 | 8 | 255.4 ms | 8.85% |

The shares weight each request by its delay. At 500 requests/s one fresh
VeilGuard run contributed 78.9% of the total late-start delay. Across the
seven runs that had any late starts, the median overlap share was 67.18%.
At 550 requests/s all eight fresh runs had late starts and the median share
was 99.77%. Including every timed start, even those less than one slot
late, gives fresh VeilGuard overlap shares of 35.19% and 61.01% at the
two rates.

![Share of late-start delay before, during and after the preceding exchange, for both proxies and connection modes at 500 and 550 requests per second.](assets/start-delay.svg)

All **16,384 timed exchanges** returned the expected bytes. The table gives
the median paired difference in exchange p95 for each qualifying subset.

| Offered requests/s | Fresh qualifying pairs | Fresh added p95 | Reused qualifying pairs | Reused added p95 | Rounds with all four runs comparable |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 500 | 5/8 | +0.525 ms | 6/8 | +0.660 ms | 3/8 |
| 550 | 5/8 | +0.901 ms | 7/8 | +0.428 ms | 5/8 |

Every qualifying pair was within 2 ms. Across all eight attempted fresh
pairs at each rate, median added p95 was +0.79 ms and +1.21 ms respectively.
Fresh VeilGuard runs recorded one throttled period out of 56 at 500 requests/s
(one run) and six out of 47 at 550 (three runs). The fresh router and both
reused profiles recorded zero. These counters cover whole batches, so an
individual late start cannot be attributed to throttling from these counts.

The [phase comparison](#which-phase-of-a-fresh-exchange-overlaps-the-next-late-start)
locates this overlap within the preceding exchange. The sustained
fresh-connection release gate remains open.

### Reproduce the start-delay measurements

Use the same local Docker setup as the sweep. The aggregate record
contains the timing components for each proxy in run order.

```sh
set -e
study="$PWD/tmp/start-delay-replay"
mkdir -p "$study/source/tmp"
git archive 5055782 | tar -x -C "$study/source"
(cd "$study/source" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/source/scripts/benchmark-connection-reuse.py" \
  --start-delay --queue-module "$study/source/dist/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$study/source/scripts/summarize-rate-sweep.py" "$study/results.json"
```

To inspect the recorded results, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/start-delay.json
```

## Which phase of a fresh exchange overlaps the next late start?

Four clients scheduled 550 requests/s through a fresh mTLS connection per
exchange. Each of eight rounds ran the plain router and the retained
VeilGuard Wasm twice, once with the ordinary client and once with the
[phase-timed client](phase2-throttle-phases.md). The four combinations each
occupied every run position twice. Both clients checked the response bytes,
and each proxy had to see 272 downstream connections for 272 exchanges
including warmup. The ordinary client provides a within-round control for
the change in timing method.

The phase-timed client records TCP completion, verified TLS completion and
the end of the HTTP exchange after reading the response and closing the
socket. For each timed request, the runner takes its start-delay window
and intersects it with those three phases of the same client's preceding
exchange. The final warmup supplies the predecessor for the first timed
request. The three overlaps must sum exactly to the previously defined
in-flight portion of the delay.

The report gives separate totals for all starts and for starts at least
one slot late. Its phase percentages use the summed **in-flight overlap**
as the denominator. The record also includes the full duration of each
preceding phase, allowing comparison with its share of total exchange
time. Because the deadline can arrive partway through an exchange, its
last phase can occupy most of the overlap even when an earlier phase
took longer.

### Where did the late-start overlap fall?

**Post-handshake HTTP accounted for 91.18% of the measured VeilGuard
overlap.** All 47 starts at least one slot late overlapped HTTP on the
same client's previous exchange. Twelve also overlapped TLS. None
overlapped TCP setup. HTTP accounted for the largest share in every
phase-timed VeilGuard round and for 87.92% of the overlap in the four
rounds where the phase-timed router and VeilGuard both met the load checks.

| Phase-timed proxy | Late starts out of 2,048 | In-flight overlap | TCP share | TLS share | HTTP share |
| --- | ---: | ---: | ---: | ---: | ---: |
| Plain router | 185 | 1,265.39 ms | 2.95% | 44.57% | 52.48% |
| VeilGuard | 47 | 133.97 ms | 0.00% | 8.82% | 91.18% |

TLS occupied 51.6% of the *whole* preceding VeilGuard exchange time in
this cohort. HTTP occupied 45.6%. The next request's deadline often fell
after TLS had finished, leaving HTTP at the end of the overlap window.
These client-side intervals include work in the client, proxy, transport
and fixture. They cannot isolate the time spent inside the Wasm filter.

![For the same preceding exchanges, the router spent 44.5% of whole exchange time and 52.5% of overlap in HTTP. VeilGuard spent 45.6% of whole exchange time and 91.2% of overlap in HTTP.](assets/delay-phases.svg)

### Did phase timing change the workload?

All **8,192 timed exchanges** returned the expected bytes. On the ordinary
client, five of eight router–VeilGuard pairs qualified and their median
added p95 was **+0.324 ms**. All five met the 2 ms target. Across all
eight ordinary pairs the median was +1.123 ms, with seven within target.

| Client | Qualifying router–VeilGuard pairs | Median added p95 in qualifying pairs | Late router starts | Late VeilGuard starts | Throttled VeilGuard runs |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ordinary | 5/8 | +0.324 ms | 36 | 254 | 3/8 |
| Phase-timed | 4/8 | +0.032 ms | 185 | 47 | 0/8 |

Comparing client methods within each round, the phase-timed client shifted
VeilGuard exchange p95 by a median −0.763 ms and router p95 by +0.126 ms.
Median paired throughput shifts were +0.31 and −0.33 requests/s respectively.
The change in late-start counts and throttling limits how far the measured
phase distribution can be generalized to the ordinary client.

The [ordinary HTTPS comparison](#where-does-the-ordinary-https-client-wait)
locates the overlap using timestamps inside the existing request helper.
The sustained fresh-connection release gate remains open.

### Reproduce the phase comparison

Use the local Docker setup above and run both client methods in the same
invocation to preserve the balanced run order.

```sh
set -e
study="$PWD/tmp/delay-phases-replay"
mkdir -p "$study/source/tmp"
git archive b69e355 | tar -x -C "$study/source"
(cd "$study/source" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/source/scripts/benchmark-connection-reuse.py" \
  --delay-phases --queue-module "$study/source/dist/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$study/source/scripts/summarize-rate-sweep.py" "$study/results.json"
```

To inspect the aggregate measurements from this run, use

```sh
python3 scripts/summarize-rate-sweep.py tests/host/delay-phases.json
```

## Where does the ordinary HTTPS client wait?

Both clients in this comparison use the same HTTPS connection, request
writer, response reader and close path. The instrumented client reads the
monotonic clock twice more. Eight rounds at 550 requests/s each include
both clients on the router and VeilGuard, with balanced run order. Each
proxy must serve 272 fresh authenticated downstream connections and
272 upstream exchanges, including warmup.

| Client interval | End of interval | What it includes |
| --- | --- | --- |
| Setup and request write | The HTTPS request call returns | Creating the connection, TCP and TLS setup, and writing the request headers and body |
| Wait for response headers | The response call returns with parsed headers | Waiting for the response status and complete headers, including work in Envoy, the fixture and the client |
| Read body and close | The ordinary request helper returns | Collecting response headers, reading the body and closing the connection |

Write completion marks the return of a client call. Header arrival here
means the client has parsed the complete response headers. Neither mark
reports the instant bytes crossed the network.

For every start at least one slot late, the analysis intersects its delay
with each of those three intervals on the same client's preceding exchange.
Their sum must equal the measured in-flight overlap. Results are reported
for all runs and for the subset where both proxies met the scheduled-load
checks. Within-round changes in p95, late starts and CPU throttling help
assess whether the additional timestamps altered the observed tail.

### What happened between the request write and the response headers?

**Waiting for complete response headers accounted for 59.02% of VeilGuard's
measured late-start overlap.** Of 156 instrumented VeilGuard requests
that started at least one slot late, 155 had a delay window overlapping
the preceding exchange. All 155 overlapped the wait for headers. The
interval after the headers arrived accounted for 1.41% of overlap.

| Instrumented proxy | Late starts | Setup and write | Wait for headers | Read body and close |
| --- | ---: | ---: | ---: | ---: |
| Plain router | 58 | 27.93% | 68.63% | 3.43% |
| VeilGuard | 156 | 39.57% | 59.02% | 1.41% |

The percentages divide summed phase overlap by summed in-flight overlap.
The header wait was the largest component in seven of eight VeilGuard
rounds. Round six contributed 46.8% of the total overlap, and setup and
write was its largest component. The four qualifying instrumented pairs
had only 16 overlapping late VeilGuard starts. Header wait accounted for
93.94% of their overlap. On the plain router it accounted for 70.42% in
those same four rounds.

![Waiting for headers was the largest component of overlap on both proxies. Setup and write occupied more than half of whole preceding exchange time for both.](assets/http-phases.svg)

### Did the ordinary controls show the same tail?

All **8,192 timed exchanges** returned the expected bytes. On the control
client, six of eight router–VeilGuard pairs qualified and their median
added p95 was **−0.256 ms**. All eight attempted control pairs were within
2 ms, with a median of −0.053 ms across the eight.

| Client | Qualifying pairs | Median added p95 in qualifying pairs | Late router starts | Late VeilGuard starts | Throttled VeilGuard runs |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ordinary control | 6/8 | −0.256 ms | 52 | 77 | 2/8 |
| Same HTTPS path with two timestamps | 4/8 | +0.217 ms | 58 | 156 | 0/8 |

Compared within each round, adding timestamps shifted VeilGuard p95 by a
median +0.642 ms and router p95 by −0.113 ms. Median paired throughput
changes were less than half a request/s on both proxies. The VeilGuard
late-start counts and throttling differed between the two cohorts, so the
phase shares describe the instrumented requests. The sustained
fresh-connection release gate remains open.

The next comparison should use Envoy's existing timing boundaries at this
load to distinguish time before forwarding the request from time between
the first upstream request byte and the first upstream response byte.
The control should use the ordinary client without internal timestamps.
[Existing Envoy timing measurements](phase2-latency.md)

### Reproduce the ordinary HTTPS comparison

Use the local Docker setup above to run the ordinary controls and the
instrumented requests together.

```sh
set -e
study="$PWD/tmp/http-phases-replay"
mkdir -p "$study/source/tmp"
git archive 91f44c5 | tar -x -C "$study/source"
(cd "$study/source" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/source/scripts/benchmark-connection-reuse.py" \
  --http-phases --queue-module "$study/source/dist/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$study/source/scripts/summarize-rate-sweep.py" "$study/results.json"
```

To inspect the recorded aggregates, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/http-phases.json
```
