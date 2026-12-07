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
connections. The next diagnostic will compare fresh connections with
repeated exchanges on established mutual-TLS connections under the same
CPU quota, measuring how much added p95 persists when the handshake
cost is paid once per connection.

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
