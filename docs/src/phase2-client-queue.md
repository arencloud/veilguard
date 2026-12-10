# Do slow clients also wait for slow queue callbacks?

The [quota-period experiment](phase2-sustained-release.md#does-a-shorter-cpu-quota-period-change-response-queue-delivery)
found lower client p95 at the shorter period even though mean queue
delivery took longer on responses that Envoy forwarded slowly. This study
measures TLS setup, response queue delivery and total client time on the
same exchange.

**At the 100 ms release setting, slow queue callbacks were equally common
in the two client groups to one decimal place.** Among queue-released
responses, 5 of 88 slow-client exchanges (5.7%) had a slow callback,
compared with 107 of 1,883 other exchanges (5.7%). The slow-client group
had the higher rate in three of eight rounds. At the 10 ms setting, the
rates were 13 of 85 (15.3%) and 99 of 1,866 (5.3%), with a higher rate
in the slow-client group in six rounds.

![Mean time spent in TCP setup, TLS, response queue delivery and other work, alongside the fraction of queue releases with slow callbacks in each client group.](assets/client-queue.svg)

| Quota period | Client group | Exchanges | Mean total | TCP setup | TLS handshake | Response queue | Remaining |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 100 ms | Slowest 5% | 104 | 23.198 ms | 0.195 ms | 9.326 ms | 0.073 ms | 13.604 ms |
| 100 ms | Other | 1,944 | 5.712 ms | 0.205 ms | 2.931 ms | 0.082 ms | 2.495 ms |
| 10 ms | Slowest 5% | 104 | 12.189 ms | 0.210 ms | 5.722 ms | 0.189 ms | 6.069 ms |
| 10 ms | Other | 1,944 | 6.508 ms | 0.205 ms | 3.277 ms | 0.087 ms | 2.939 ms |

Each time column is a mean over all exchanges in its row. Counting only
queue releases, mean delivery took 86.1 µs in the slow group and 84.3 µs
in the other group at 100 ms. At 10 ms those means were 231.8 µs and
90.6 µs. At 100 ms the watchdog released 16 of 104 slow exchanges and
61 of 1,944 other exchanges. At 10 ms those counts were 19 of 104 and
78 of 1,944. Their approval wait falls in the remaining-time column.

## What the client measured

The diagnostic Wasm filter records the interval from successful enqueue
to entry into the response holder's callback. A local Envoy test filter
copies the timing sample from that stream into a single response header.
The client reads it from the response whose edited bytes it verifies.
This keeps concurrent streams paired without identifiers or synchronized
clocks. The runner checks the release source and verifies that the time
through enqueue, queue delivery and callback work sum to the approval
wait. Watchdog releases have their own count.

Each timed client measures TCP setup, the fresh mTLS handshake, and the
full exchange through reading the body and closing the connection. The
remaining time is the total less TCP, TLS and measured response queue
delivery. It includes HTTP work, request-side enforcement, time in the
upstream and any watchdog wait. Only cohort counts, summed durations,
batch thresholds and proxy-level aggregates enter the stored report.

Within each diagnostic batch, sort the 256 timed exchanges by client
duration. The slow group contains the longest 13 and the comparison
group contains the other 243. Separately, rank the queue releases in
that batch by delivery time. A slow callback takes at least the duration
at rank `floor(0.95 × queue releases)`, counting from one and including
ties. Both rankings exclude warmups. A watchdog release still receives
a client rank and has no queue interval.

## Controls and release score

Eight rounds use two Envoy workers sharing one CPU, four concurrent clients
and an 8 KiB request and response. At each quota period, four fresh proxies
serve the same workload. The plain router and retained filter give the
release comparison. The diagnostic module runs once with ordinary
clients and once with the response header and client
phase timing enabled. Run order rotates across all eight conditions,
balancing positions and immediate predecessors.

The release score is the retained filter's client p95 minus its own
same-round router p95 at 100 ms. The 10 ms period keeps the same CPU
allowance and provides a scheduling comparison. The paired difference
between the two diagnostic runs estimates the combined effect of reading
the timing header and using the phase-timed client under this workload.

| Median within-round difference in client p95 | 100 ms period | 10 ms period |
| --- | ---: | ---: |
| Retained filter minus plain router | +8.036 ms | +1.180 ms |
| Diagnostic module with ordinary clients minus retained filter | −2.023 ms | −0.034 ms |
| Diagnostic module with timing header and phase-timed clients minus same module with ordinary clients | +2.489 ms | +0.136 ms |
| Retained rounds within the 2 ms target | 1 of 8 | 7 of 8 |

The **100 ms release gate remains open**. The combined probe increased
client p95 in seven of eight rounds at that period. The joined measurements
describe the instrumented path. They cannot assign portions of the
retained filter's 8.036 ms added p95 to individual phases.

All 16,384 timed exchanges passed byte checks at both ends. The 4,096
joined exchanges each supplied one validated release sample. The next
comparison will split the time after TLS into request write, wait for
response headers, and body read and close on the ordinary router and
retained filter, using client-side clocks and no diagnostic headers.

## Reproduce locally

From the repository root, use Docker and the [host-test Python environment](phase1.md#reproduce-locally).

```sh
set -e
study="$PWD/tmp/client-queue-replay"
mkdir -p "$study/retained/tmp" "$study/diagnostic/tmp" "$study/runner/tmp"
git archive 557ae48 | tar -x -C "$study/retained"
git archive 063304a | tar -x -C "$study/diagnostic"
git archive 5034d0f | tar -x -C "$study/runner"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
(cd "$study/diagnostic" && bash scripts/build-wasm.sh --queue-timing)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-client-queue.py" \
  --retained "$study/retained/dist/veilguard-wakeup.wasm" \
  --diagnostic "$study/diagnostic/dist/veilguard-queue-timing.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```

To inspect the stored aggregates, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/client-queue.json
```
