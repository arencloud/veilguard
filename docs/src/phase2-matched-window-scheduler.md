# Which CPU measurement tracked the client p95 gap?

**Envoy worker CPU time tracked the gap most consistently.** Within
each round, the position with the larger matched p95 gap also had a
larger worker CPU gap in **38 of 48** comparisons. Worker run-queue wait
agreed in **30 of 48**. CPU throttled time agreed in **25 of 48**.
Each counter had a positive matched difference in all eight rounds.

| Counter | Median added time per 256 exchanges, after subtracting the plain-router control | Positions ordered the same way as p95 | Positions ordered in the opposite direction |
| --- | ---: | ---: | ---: |
| Envoy worker CPU time | +181.23 ms | 38/48 | 10/48 |
| Worker run-queue wait | +115.86 ms | 30/48 | 18/48 |
| Proxy cgroup throttled time | +113.41 ms | 25/48 | 23/48 |

Worker CPU time agreed with p95 in at least four of the six comparisons
in every round. Throttling occurred in all 32 VeilGuard windows and in
95 of 96 plain-router windows. Its frequency alone gives little
information about which position had the larger p95 gap.

![Eight rounds of within-round comparisons. Worker CPU time agreed with p95 in a majority of comparisons in every round. Worker wait and throttled time varied more across rounds.](assets/matched-window-scheduler.svg)

## How did VeilGuard perform?

The direct VeilGuard-minus-router p95 gap was **+7.70 ms** across
rounds. Subtracting the matched plain-router control left **+7.40 ms**,
positive in seven of eight rounds. Only **1 of 32** direct comparisons
met +2 ms. That pass came at the third position. The release gate
remains open at **7 of 16** first-window pairs on its reference schedule.
[Release reference](phase2-release-windows.md)

The two boundary reads took a combined median **216.65 ms** of wall time
per window outside the client timer. They also ran code in the proxy
cgroup and changed the spacing between traffic windows. The earlier run
without these reads measured +8.44 ms direct and +8.70 ms after control
subtraction. The sessions ran separately, so the difference between
their results cannot isolate the effect of reading the counters.
[Earlier matched comparison](phase2-switch-leader-matched.md)

The run verified 33,280 full handshakes including warmups, 32,768 timed
exchanges, and all 16,640 expected request and response redaction events.
The upstream fixture and clients checked the forwarded bytes.
The follow-up sampled the instructions that workers executed during
enforcement and plain routing, with sampling-off windows on the same
proxies. [Worker CPU profile](phase2-worker-profile.md)

## What did the counters measure?

Each of eight rounds ran two pairs in succession. One compared VeilGuard
with a plain router. The other compared two copies of that router, A and
B. Each pair used two warmed proxies. Each proxy had two Envoy workers
sharing a one-CPU quota with a 100 ms period. Four clients drove fresh
mutually authenticated TLS 1.3 connections with 8 KiB synthetic JSON.
The pairs followed the same startup and traffic order within a round.
The first pair alternated between rounds.
[Window schedule and fixture](phase2-switch-leader-matched.md#how-did-the-pairs-share-a-session)

Immediately before and after each 256-exchange window, one local
container command read each worker’s Linux `schedstat` counters and
the proxy cgroup’s `cpu.stat`. The client timer ran between these reads.

| Measurement | What an increase means |
| --- | --- |
| Worker run-queue wait | The two Envoy workers spent more total time runnable and waiting for CPU. |
| CPU throttled time | The kernel charged more throttled time to the proxy cgroup. This covers the whole container. |
| Worker CPU time | The two Envoy workers spent more total time executing on CPU. |

The counter deltas cover the whole window and its sampling boundaries.
They cannot assign time to a particular request. The collector checked
worker identity and monotonic counters. A contention preflight verified
that the local kernel accounted for run-queue wait. The stored record
contains aggregate deltas and relative timestamps.

## How were the positions compared?

1. At each position, calculate the VeilGuard-minus-router gap for each
   metric. Subtract the plain B-minus-A gap at that same position. Apply
   this calculation separately to client p95, worker wait, throttled time
   and worker CPU time.
2. Within each round, compare all six possible pairs of its four
   positions. Count one agreement when the position with higher matched
   p95 also has a higher matched scheduler value. Count a reversal when
   it has a lower value. An equal value on either axis counts as a tie.
3. Sum the counts over eight rounds. The 48 comparisons share windows.
   They describe ordering within this session. For an estimate of size,
   take the median of each round’s four differences, then the median of
   those eight values. Scheduler differences are totals per 256 exchanges.
4. Score the +2 ms threshold on the direct VeilGuard-minus-router p95
   gap. The canonical release reference uses its own uninstrumented
   first-window schedule. [Release reference](phase2-release-windows.md)

## Reproduce locally

Summarize the checked-in record with

```sh
python3 scripts/summarize-rate-sweep.py tests/host/matched-window-scheduler.json
```

For a fresh run, start Docker and prepare the
[host-test Python environment](phase1.md#reproduce-locally). From the
repository root, build the retained Wasm and run the pinned benchmark.

```sh
set -e
study="$PWD/tmp/matched-window-scheduler-replay"
mkdir -p "$study/retained" "$study/runner"
git archive 557ae48 | tar -x -C "$study/retained"
git archive 7ec4191 | tar -x -C "$study/runner"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-alternating-windows.py" \
  --matched-switch --window-scheduler --retained "$study/retained/dist/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
