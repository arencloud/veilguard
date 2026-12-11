# How much does the router baseline move the release score?

**The +2 ms added client p95 gate remains open.** VeilGuard A met the
target in **4/8** rounds against router A. VeilGuard B met it in **3/8**
against router B. Changing only the router baseline flipped the verdict
for **4 of the 16 VeilGuard runs**.

| Matched pair | Median added p95 | Rounds at or below +2 ms |
| --- | ---: | ---: |
| VeilGuard A minus router A | +1.845 ms | 4/8 |
| VeilGuard B minus router B | +5.191 ms | 3/8 |

In round one, the same VeilGuard A measurement scored −2.622 ms against
router A and +4.812 ms against router B. Across all four combinations,
every comparison passed in round two and every comparison missed in round
six. The other six rounds contained both outcomes. Negative scores mean
the measured filter run had a lower client p95 than its router run.

![Each line spans the two possible router baselines for a fixed VeilGuard run. Four lines cross the +2 ms threshold, including both VeilGuard runs in round one.](assets/release-controls.svg)

## How far apart were identical runs?

| Repeated configuration | Median absolute p95 gap | Largest absolute p95 gap | Median absolute worker CPU gap per batch | Median absolute run-queue wait gap per batch |
| --- | ---: | ---: | ---: | ---: |
| Plain routers | 9.681 ms | 35.307 ms | 278.800 ms | 31.054 ms |
| Retained VeilGuard | 18.990 ms | 118.203 ms | 495.309 ms | 135.845 ms |

These gaps are calculated *within each round*. Both configurations varied
by more than the gate margin even without an implementation change.
Round six accounts for the largest VeilGuard gap. All eight rounds,
including that one, contribute to the results.

**Next measurement.** Keep each router and VeilGuard proxy alive for four
successive 256-exchange windows after the usual 16 warmups. Retain the
first window for comparison with this release profile. The later windows
will show how much p95 varies on an already running proxy, alongside the
variation between fresh proxy runs.

## How did we measure the release gate?

Every round used two separately started plain routers and two separately
started VeilGuard proxies. Both VeilGuard runs used the retained Wasm
artifact from the earlier release study. The scored proxies used the
ordinary filter with its normal decision events. The timing came from
the client and the Linux scheduler.

Each of the eight rounds contained all four runs. Within each block of
four rounds, each configuration occupied every position once and followed
each other configuration once. The second block reversed the sequence
of rotations. We started a fresh proxy and fixture for every run and
left 20 seconds between rounds.

Four clients sent 8 KiB synthetic JSON over fresh HTTP/1.1 connections.
The downstream used full TLS 1.3 handshakes with mutual authentication.
The local Envoy proxy had two workers, a 100 ms CPU quota per 100 ms
period and a 128 MiB memory limit. Each proxy served 16 warmups followed
by 256 timed requests. Client p95 uses the 256 timed exchanges. The
worker counters include the warmups as well.

For the primary comparison, subtract router A's p95 from VeilGuard A's
p95 in the same round, then do the same for B. A score of +2.000 ms or
less meets the target. For the baseline sensitivity check, keep each
VeilGuard result fixed and substitute the other router from the same
round. The four combinations in a round share observations.

CPU and runnable wait are deltas from Linux `schedstat`, summed over the
two Envoy workers. The runner checks worker identity and timeslices at
the batch boundaries. Runnable wait measures time a worker could run
while waiting for a CPU. Both counters cover the whole proxy batch and
cannot identify the cause of an individual slow request.

## What did we verify?

The retained module passed synthetic redaction, denial and final-byte
hold checks before scoring. The fixture checked the forwarded request
body and each client checked its response. The runner verified 272 new
upstream and downstream connections per proxy, 272 full downstream
handshakes, and exactly 272 success events in each direction for every
VeilGuard run. The plain routers emitted zero VeilGuard events.

Across the 32 proxy runs that covers 8,192 timed exchanges, 512 warmups,
and 4,352 successful VeilGuard decisions per direction. The public record
contains aggregate timings, counts, configuration and artifact digests.

## Reproduce locally

Read the stored measurements with

```sh
python3 scripts/summarize-rate-sweep.py tests/host/release-controls.json
```

For a fresh run, start Docker and prepare the
[host-test Python environment](phase1.md#reproduce-locally). Run from the
repository root.

```sh
set -e
study="$PWD/tmp/release-controls-replay"
mkdir -p "$study/retained" "$study/runner"
git archive 557ae48 | tar -x -C "$study/retained"
git archive be09c4d | tar -x -C "$study/runner"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-sustained-release.py" \
  --repeat-both --retained "$study/retained/dist/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
