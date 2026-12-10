# Does prestarting fixture workers shorten the upstream wait?

Prestarting four upstream workers narrowed VeilGuard's slow-client
post-send wait relative to the router in **three of eight rounds**. The
median within-round change was a **0.89 ms increase**. The slow-client
gap persisted with all four fixture workers already running.

**The 100 ms release gate remains open.** With the original fixture, the
ordinary client measured a median +5.10 ms at p95 for VeilGuard over the
router. Both fixture modes met the +2 ms target in two of eight rounds.

![Within-round changes in VeilGuard's added client p95 and slow-client post-send wait. With prestarted workers, both gaps narrowed in three rounds.](assets/fixture-workers.svg)

| VeilGuard minus router | Per connection, median | Prestarted, median | Median paired change from prestarting | Rounds narrowed |
| --- | ---: | ---: | ---: | ---: |
| Ordinary client added p95 | +5.10 ms | +4.16 ms | +1.18 ms | 3/8 |
| Slow clients' mean post-send wait | +2.32 ms | +2.37 ms | +0.89 ms | 3/8 |

The per-fixture p95 medians fell from +5.10 ms to +4.16 ms, yet the gap
grew in five paired rounds. The two medians can fall in different rounds.
Measuring the change within each round preserves the comparison with its
own router and fixture controls.

## Where did the time go?

| Observed mean | Router, per connection | Router, prestarted | VeilGuard, per connection | VeilGuard, prestarted |
| --- | ---: | ---: | ---: | ---: |
| Slow clients, Envoy waits for the first upstream byte after sending | 1.481 ms | 1.820 ms | 3.062 ms | 3.912 ms |
| Slow clients, fixture handles request and prepares headers | 0.060 ms | 0.061 ms | 0.063 ms | 0.048 ms |
| Other clients, Envoy waits for the first upstream byte after sending | 0.614 ms | 0.499 ms | 0.658 ms | 0.510 ms |

The shorter wait among the other clients occurred on both proxies. For
the slow clients, prestarting workers increased VeilGuard's mean wait
in six rounds. Enabling observation shifted VeilGuard's client p95 by a
median +0.76 ms on the original fixture and +1.09 ms with prestarted
workers. The ordinary client supplied the release scores separately.

All **16,384 timed exchanges** passed request and response byte checks.
All **8,192 observed exchanges** matched a client sample, an Envoy record
and a fixture duration. Before timing, VeilGuard blocked the forbidden
request before it reached either fixture and held response headers while
each fixture withheld its last body byte.

The proxy hit its CPU quota in every ordinary client batch. VeilGuard's
median cumulative throttled time per batch was 104.5 ms on the original
fixture and 104.8 ms on the pool. These counters include warmups and
cannot identify which exchange was waiting. Keep the per-connection
fixture for release scoring. The next comparison will hold the 100 ms
period and two Envoy workers fixed and give the proxy either one or two
CPUs of quota to test whether CPU headroom reduces the post-send wait.

## How the fixture comparison works

Both servers accept a fresh upstream TCP connection per exchange. The
reference starts a Python thread for each accepted socket. The trial
starts four workers and waits until all four have reached a barrier
before serving traffic. It then dispatches accepted sockets to that
pool. Both servers use the same HTTP handler, byte checks and connection
close behavior. The pool changes how work is scheduled as well as when
threads start.

Each of eight rounds crosses two fixture modes, two proxy profiles
(plain router and retained VeilGuard), and two client modes (ordinary
and observed). All eight conditions use the **100 ms release quota
period**, with two Envoy workers sharing one CPU, four concurrent fresh
mTLS clients and 8 KiB JSON. Every condition starts a fresh fixture and
proxy, with 16 warmups followed by 256 timed exchanges. The conditions
share the round's synthetic certificates and local network. Run order
balances positions and immediate predecessors.

The ordinary client supplies the p95 release comparison. In the observed
runs, the client, Envoy and fixture match each exchange by a bounded
synthetic slot. Rank each proxy's 256 timed exchanges by total client
duration and select the longest 13. On these exchanges, the upstream
wait starts at the last request byte sent by Envoy and ends at its first
upstream response byte. Each profile and fixture contributes 104 such
exchanges across the eight rounds. The fixture's handler timer starts
after HTTP header parsing. [Clock boundaries and slot matching](phase2-client-spans.md#what-happens-after-envoy-sends-the-request)

To estimate the effect of the fixture, first subtract the router result
from VeilGuard's result within each fixture and round. Then subtract the
per-connection difference from the prestarted difference in the same round.
A negative value means prestarting workers narrowed the gap in that round.
The chart connects the two results for each round. The table reports the
median of the eight paired changes.

## Reproduce locally

To inspect the stored aggregates, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/fixture-workers.json
```

For a fresh run, use Docker and the [host-test Python environment](phase1.md#reproduce-locally).
From the repository root, run

```sh
set -e
study="$PWD/tmp/fixture-workers-replay"
mkdir -p "$study/retained/tmp" "$study/runner/tmp"
git archive 557ae48 | tar -x -C "$study/retained"
git archive f275e9b | tar -x -C "$study/runner"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-fixture-workers.py" \
  --retained "$study/retained/dist/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
