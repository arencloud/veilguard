# Does a larger proxy CPU quota reduce added latency?

**Doubling the proxy's CPU allowance narrowed VeilGuard's added client
p95 in all eight rounds.** At the one-CPU release setting, VeilGuard
added a median **7.55 ms** over the router and missed the +2 ms target
in every round. At two CPUs it added **0.75 ms** and met the target in
six rounds. The one-CPU release gate remains open.

| VeilGuard minus router | One CPU, median | Two CPUs, median | Median within-round change | Rounds narrowed |
| --- | ---: | ---: | ---: | ---: |
| Ordinary client added p95 | +7.55 ms | +0.75 ms | −6.47 ms | 8/8 |
| Slow clients' mean wait after Envoy sent the upstream request | +1.13 ms | +0.48 ms | −0.14 ms | 4/8 |
| Cumulative throttled time per ordinary batch | +82.24 ms | 0 ms | −82.24 ms | 8/8 |

![Eight paired rounds at one and two CPUs. Added p95 fell and recorded throttling disappeared every time. The upstream wait difference moved in both directions.](assets/cpu-headroom.svg)

## What accounts for the difference?

The kernel recorded throttling in all 16 ordinary one-CPU batches, and
in zero of the 16 two-CPU batches. VeilGuard still consumed more worker
CPU time per batch than the router at either quota. Increasing the
allowance let the proxy serve the closed-loop workload at a higher rate.

| Ordinary runs, median per batch unless indicated | Router, 1 CPU | VeilGuard, 1 CPU | Router, 2 CPUs | VeilGuard, 2 CPUs |
| --- | ---: | ---: | ---: | ---: |
| Periods throttled / periods measured across eight batches | 16/33 | 31/40 | 0/34 | 0/40 |
| Cumulative throttled time | 20.60 ms | 107.15 ms | 0 ms | 0 ms |
| Combined Envoy worker CPU time | 388.47 ms | 451.26 ms | 392.81 ms | 463.62 ms |
| Completed requests per second | 694 | 608 | 718 | 652 |

The observed exchanges tell a less uniform story about the upstream
wait. On slow VeilGuard exchanges the wait averaged 2.777 ms at one CPU
and 2.214 ms at two. On the router those means were 1.395 ms and
1.122 ms. The VeilGuard-minus-router wait narrowed in four rounds and
grew in four. This interval alone cannot explain the consistent change
in ordinary client p95.

Among the slow clients at one CPU, the TLS handshake averaged 10.390 ms
with VeilGuard and 6.459 ms on the router. At two CPUs those means were
5.913 ms and 6.108 ms. The next comparison will return to one CPU and
test full versus resumed mTLS sessions on fresh sockets, verifying peer
identity and enforcement in both cases. This tests how much the full
handshake contributes to quota pressure.

All **16,384 timed exchanges** passed request and response byte checks.
All **8,192 observed exchanges** matched a client sample, an Envoy record
and a fixture duration. Before timing at each quota, VeilGuard blocked the
forbidden request before it reached the upstream and held response headers
while the fixture withheld its last body byte.

## What changed between runs?

Both proxy configurations replenish their CPU allowance every 100 ms.
The release configuration can consume 100 ms of CPU time in that
period. The comparison can consume 200 ms across the proxy's threads.
Before sending traffic, the runner reads `cpu.max` inside the proxy and
checks the configured quota and period. It verifies that the same two
Envoy workers accumulated CPU time during the batch.

Eight rounds cross the two quotas with two proxy profiles (router and
retained filter) and two clients (ordinary and observed). The order
balances positions and immediate predecessors. Each condition starts
a fresh proxy and a fresh thread-per-connection upstream fixture. Within
a round they share a synthetic certificate authority and Docker network.
Four concurrent clients send 8 KiB JSON over fresh mTLS connections, with
16 warmups followed by 256 timed exchanges. The clients send again when
the previous exchange finishes, so completion rates can change with quota.

The release score is the ordinary client's VeilGuard p95 minus its
router p95 **at one CPU**. The two-CPU results test sensitivity to the
resource budget. To compare quotas, calculate each VeilGuard-minus-router
difference within the same round and quota, then subtract the one-CPU
difference from the two-CPU difference. Negative values mean the gap
narrowed with the larger allowance.

In the observed runs, match each exchange to its client, Envoy and fixture
timings. The post-send wait starts at Envoy's last request byte sent
upstream and ends at its first response byte received. Each proxy
contributes the 13 longest whole-client exchanges in its batch. Across
eight rounds, this gives 104 slow exchanges per profile and quota.
Throttled time is a cumulative proxy cgroup counter over warmups and
timed requests. It cannot identify when a particular exchange stalled.
[Clock boundaries and matching method](phase2-client-spans.md#what-happens-after-envoy-sends-the-request)

## Reproduce locally

To inspect the stored aggregates, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/cpu-headroom.json
```

For a fresh run, use Docker with at least two CPUs available and the
[host-test Python environment](phase1.md#reproduce-locally). From the
repository root, run

```sh
set -e
study="$PWD/tmp/cpu-headroom-replay"
mkdir -p "$study/retained/tmp" "$study/runner/tmp"
git archive 557ae48 | tar -x -C "$study/retained"
git archive a869bf1 | tar -x -C "$study/runner"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-fixture-workers.py" \
  --cpu-quota --retained "$study/retained/dist/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
