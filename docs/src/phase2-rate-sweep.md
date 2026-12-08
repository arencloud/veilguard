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

The sustained fresh-connection release gate remains open. The next local
experiment targets **500 and 550 requests/s** between the two upper steps.
For each delayed start, record how much of the delay elapsed while that
client's previous exchange was still in flight. This distinguishes a busy
client connection from a late start after the previous exchange finished.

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
of the individual run shares. Only counts and summed durations leave
the timing harness.
