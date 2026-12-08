# Which part of a slow request overlaps a CPU throttle update?

The [whole-request study](phase2-worker-cpu.md#do-slow-requests-overlap-throttle-accounting-updates)
found a throttle-counter update during 93 of the 104 slowest sampled VeilGuard
exchanges. This experiment splits a fresh connection into three consecutive
intervals to locate that overlap from the client's perspective.

| Phase | Starts | Ends |
| --- | --- | --- |
| TCP setup | Before creating the HTTP connection | When the TCP connect call returns |
| TLS handshake | At TCP completion | When the verified client TLS wrap returns |
| Post-handshake HTTP | At TLS completion | After sending the request, reading the response body and closing the connection |

Four clients sent 8 KiB JSON over fresh mutual TLS. The upstream checked the
request bytes and the client verified the response. The two-worker proxy ran
with 128 MiB of memory and a one-CPU quota with a 100 ms period. Each of eight
rounds ran four fresh proxies, balancing run position and adjacent run order.
The sampled lanes used the existing timed TLS client. The sampling-off lanes
used the ordinary client and determined the release score.

For each sampled batch, the runner ranked 256 exchanges by end-to-end time.
It kept the same 13 slowest exchanges for all three phase comparisons. It
verified that each exchange's phases occurred in order and that their
durations summed to the complete interval. A single accounting window can
cross a phase boundary. A request can also span more than one update. The
record gives counts by phase, counts exclusive to one phase, and counts
that touched multiple phases.

The observer targeted 2 ms between reads of the proxy's cumulative
`throttled_usec` counter. An overlap places a counter increase between
two reads during a client interval. It cannot identify the instant a worker
stopped or resumed. The duration-matched reference shifts the windows
around the timed batch and preserves their spacing and each phase's
duration. The same clock-offset range is applied to every phase.
[Window definition and clock calibration](phase2-worker-cpu.md#matching-the-two-clocks)

## Where did the updates fall?

**Both TLS and post-handshake HTTP overlapped updates on slow VeilGuard
requests.** Of the 104 slowest sampled exchanges, 34 overlapped only during
TLS, 41 only after TLS, seven during both and 22 during neither. None
overlapped during TCP setup. HTTP had more hits than TLS in four of the
eight rounds, TLS had more in three, and one round tied.

| Sampled proxy and phase | Slowest 104, observed | Slowest 104, duration-matched reference | Other 1,944, observed | Other 1,944, duration-matched reference |
| --- | ---: | ---: | ---: | ---: |
| Router · TCP setup | 0 (0%) | 1.8% | 13 (0.7%) | 1.8% |
| Router · TLS handshake | 21 (20.2%) | 6.1% | 21 (1.1%) | 3.7% |
| Router · post-handshake HTTP | 33 (31.7%) | 6.8% | 22 (1.1%) | 3.2% |
| VeilGuard · TCP setup | 0 (0%) | 2.0% | 9 (0.5%) | 2.0% |
| VeilGuard · TLS handshake | 41 (39.4%) | 8.9% | 18 (0.9%) | 4.2% |
| VeilGuard · post-handshake HTTP | 48 (46.2%) | 9.3% | 11 (0.6%) | 3.9% |

![Slow-request overlap by phase for the router and VeilGuard. Whiskers show sensitivity to clock alignment.](assets/throttle-phases.svg)

The slow VeilGuard group spent a mean 0.22 ms in TCP setup, 9.25 ms in
TLS and 9.71 ms after the handshake. The remaining requests averaged
0.22, 3.06 and 2.69 ms respectively. The duration-matched reference
accounts for the longer intervals in the slow group. An update during
HTTP can coincide with client, proxy, transport or upstream work.

The typical read window was about 2.16 ms, and the widest was 7.23 ms.
Clock-offset bound widths ranged from 0.37 to 0.66 ms. Across that
uncertainty, all 41 slow VeilGuard TLS hits persisted. The conservative
and upper counts for post-handshake HTTP were 42 and 48.

## What did the ordinary build score?

All **8,192 timed exchanges** passed. Across the eight sampling-off pairs,
VeilGuard added a median **8.16 ms at p95** over the router and met the
**2 ms target in 2 of 8 rounds**. The round differences in milliseconds
were 7.257, 0.606, 7.478, 8.849, 10.177, 10.004, 0.637 and 10.654.

| Median sampled minus unsampled within the same round | Plain router | VeilGuard |
| --- | ---: | ---: |
| Worker CPU per batch of 272 exchanges, including warmup | +6.52 ms | +12.51 ms |
| Timed exchanges per second | −11.86 | −9.80 |
| Timed p95 | +1.26 ms | −5.89 ms |

The VeilGuard p95 difference between sampled and unsampled runs ranged
from −7.87 to +6.47 ms. The release gate stays on fresh, unobserved
connections. The [connection-reuse comparison](#does-reusing-an-authenticated-connection-reduce-added-p95)
measures how much added p95 persists when each client pays the handshake
cost once.

## Reproduce the comparison

Use the [local Docker setup](phase2.md#integrated-build-benchmark) with
cgroup v2. From the repository root:

```sh
set -e
study="$PWD/tmp/throttle-phase-replay"
mkdir -p "$study/source/tmp"
git archive 07e7c88 | tar -x -C "$study/source"
(cd "$study/source" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/source/scripts/benchmark-throttle-windows.py" --phases \
  --queue-module "$study/source/dist/veilguard-wakeup.wasm" >"$study/results.json"
```

The aggregate measurements in `tests/host/throttle-phases.json` include the
module and image digests, all runs in order, and clock sensitivity bounds
for each phase.

## Does reusing an authenticated connection reduce added p95?

The earlier phase measurements placed counter updates during both the TLS
handshake and post-handshake HTTP. To test how much latency persists after
setup, this comparison changes only the client-to-proxy connection mode.
The plain router and the retained build each ran in both modes. The upstream
fixture closed its connection after each response in all four cases.

| Downstream mode | Per client | Measured latency |
| --- | --- | --- |
| Fresh, release criterion | 68 full mutual-TLS handshakes for 68 requests | Includes connection creation, handshake, HTTP exchange and close |
| Reused, diagnostic | One full mutual-TLS handshake during warmup, followed by 68 requests on that socket | Starts immediately before sending a request on the established connection and ends after reading its response |

Each new proxy served four clients. Each client sent four warmups and 64
timed requests sequentially. In reuse mode the client disabled automatic
reconnection and checked the identity and open state of its TLS socket on
every exchange. Its TLS context had to report exactly one successful
handshake. The fresh client had to report 68. Both modes required zero
session-cache hits. The study also checked Envoy's downstream HTTP/1
connection count, upstream connection count and request counts on both
sides of the proxy.

A separate preflight sent two approved requests on one authenticated
connection and verified both edited responses. A third request containing
a synthetic email address received a 403. The fixture's header count did
not advance, confirming that the second approval did not carry over to the
third request.

The eight matched rounds used the same two-worker, one-CPU quota and
8 KiB fixture as the preceding study. Every profile occupied each run
position twice. Both modes used the ordinary Wasm with the timing observer
off. Worker CPU and throttling include warmup. Latency and throughput cover
the subsequent 256 exchanges per proxy. Subtracting each round's router
p95 from VeilGuard's p95 gives the added p95 for that connection mode.

### What changed when clients reused their sockets?

All 8,192 timed exchanges returned the expected bytes. Each fresh proxy
saw 272 downstream connections. Each reuse proxy saw four. All 32 proxies
recorded exactly 272 downstream requests, upstream requests and upstream
connections, including warmup.

| Downstream mode | Router p95 | VeilGuard p95 | Paired added p95 | Rounds at or below 2 ms |
| --- | ---: | ---: | ---: | ---: |
| Fresh | 8.94 ms | 17.20 ms | **+8.27 ms** | **2/8** (release criterion) |
| Reused | 2.93 ms | 2.74 ms | **−0.33 ms** | **8/8** (diagnostic) |

Each latency column gives the median across eight rounds. The added-p95
column takes the difference *within* each round before computing the median.
Reuse narrowed the gap in seven rounds. The median within-round change in
the gap was −9.38 ms. Round four had the largest negative reused gap:
the reused router recorded 13.11 ms and VeilGuard 3.30 ms. The plot shows
the variation behind the two medians.

![Paired added p95 by round. Fresh connections crossed above 2 ms in six rounds. Reused connections stayed below 2 ms in all eight.](assets/connection-reuse.svg)

VeilGuard used extra worker CPU in both modes. Its median paired excess
per 272 exchanges was 60.77 ms on fresh connections and 54.02 ms on reused
connections. The corresponding excess cgroup throttled time fell from
64.24 ms to 0.00 ms. Across the eight reused runs Envoy was throttled in
two quota periods with VeilGuard and zero with the router.

The fresh-connection release gate remains open. Connection setup is the
next place to investigate. The four clients sent another request as soon
as the preceding one finished, so reuse also changed the achieved rate:
VeilGuard went from 607 to 1,949 requests/s and the router from 702 to
2,088 requests/s (medians). Persistent connections can also change the
distribution of requests across workers. The [matched-rate comparison](#what-happens-at-the-same-scheduled-request-rate)
measures added latency when clients offer both modes the same load.

### Reproduce the connection-reuse comparison

From the repository root, use the same local setup as above:

```sh
set -e
study="$PWD/tmp/connection-reuse-replay"
mkdir -p "$study/source/tmp"
git archive 641bdec | tar -x -C "$study/source"
(cd "$study/source" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/source/scripts/benchmark-connection-reuse.py" \
  --queue-module "$study/source/dist/veilguard-wakeup.wasm" >"$study/results.json"
```

The runner pins the ordinary Wasm to the phase study. The aggregate record
in `tests/host/connection-reuse.json` includes the image and module digests,
run order, connection counts and all per-proxy measurements.

## What happens at the same scheduled request rate?

The slowest proxy in the closed-loop study completed 206 requests/s. We
chose **200 requests/s** for this comparison so that even the slowest
observed profile had some headroom. The fixture, ordinary Wasm, TLS
verification, CPU quota, worker count and eight-round run order are the
same as in the connection-reuse comparison.

Four clients take turns starting a request every 5 ms, giving each client
a slot every 20 ms. All deadlines use one monotonic clock. The schedule
runs through 16 warmups and the next 256 timed requests without a pause.
A client with an outstanding request waits for the response, sends the
late request, and keeps subsequent deadlines on the original schedule.
Every scheduled request must complete and pass its wire checks.

The following checks define a comparable run at this rate:

- Both the measured start rate and completed throughput must be within
  5% of 200 requests/s. Start rate uses the span between first and last
  actual starts. Throughput counts all completions from the first timed
  deadline to the last response.
- The p95 delay between deadline and actual start must be below one 5 ms
  slot. The record also gives the maximum delay and counts starts late by
  at least one slot.

Exchange latency runs from actual start to response completion. A second
p95 runs from the scheduled start to completion and includes client delay.
Both are computed from individual exchanges. The established release
criterion uses the original sustained fresh-connection workload.

### Did the fresh-connection penalty persist?

At 200 requests/s, the median added p95 was **0.61 ms on fresh connections
and 0.64 ms on reused connections** across the five rounds in which all
four runs met both load checks. Every pair in those rounds was within
2 ms. The previous sustained workload had a median fresh-connection
penalty of 8.27 ms.

| Downstream mode | Router exchange p95 | VeilGuard exchange p95 | Paired added exchange p95 | Paired added deadline-to-response p95 |
| --- | ---: | ---: | ---: | ---: |
| Fresh, all eight rounds | 7.86 ms | 8.76 ms | +0.50 ms | +1.06 ms |
| Reused, all eight rounds | 3.31 ms | 3.97 ms | +0.76 ms | +0.45 ms |

Each column reports its median across rounds. The two rightmost columns
subtract the router result from the VeilGuard result within each round.
Seven of eight pairs were within 2 ms of added exchange p95 in each mode.

All **8,192 timed requests** returned the expected bytes. Actual start rates
ranged from 198.95 to 200.52 requests/s and completed throughput from
192.31 to 200.34 requests/s. All 32 runs met the rate check. Three exceeded
the 5 ms p95 start-delay limit: the reused router in round four (9.32 ms),
fresh VeilGuard in round six (5.34 ms) and reused VeilGuard in round seven
(5.46 ms). Overall, 154 requests started at least one slot late. Counting
from the deadline, median paired added p95 across the five fully comparable
rounds was 0.61 ms fresh and 0.89 ms reused.

![Added p95 for fresh and reused connections at 200 requests per second. The second panel shows that rounds four, six and seven exceeded the start-delay limit.](assets/matched-rate.svg)

The proxy cgroups recorded **zero throttled periods out of 471**. VeilGuard
still used extra worker CPU: a median paired 91.89 ms per 272 exchanges
on fresh connections and 68.15 ms on reused connections. At this rate,
exchanges on fresh connections took longer for both proxies. VeilGuard's
added latency was similar across modes. The result supports testing the effect
of load on the original fresh-connection penalty. One paced rate cannot
locate where throttling starts.

The sustained fresh-connection release gate remains open. Next, raise
the scheduled rate in steps toward the earlier sustained throughput.
At each step, check start delay and achieved rate before interpreting
any change in throttling or added p95.

### Reproduce the matched-rate comparison

Use the local Docker environment from the [integrated build benchmark](phase2.md#integrated-build-benchmark).
From the repository root, run

```sh
set -e
study="$PWD/tmp/matched-rate-replay"
mkdir -p "$study/source/tmp"
git archive 78f0fd2 | tar -x -C "$study/source"
(cd "$study/source" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/source/scripts/benchmark-connection-reuse.py" \
  --matched-rate --queue-module "$study/source/dist/veilguard-wakeup.wasm" >"$study/results.json"
```

The aggregate record in `tests/host/matched-rate.json` includes the order of
all 32 runs, pinned digests, achieved rates, latency, scheduling lag, CPU
accounting and connection counts.
