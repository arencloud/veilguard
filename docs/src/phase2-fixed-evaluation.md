# How long does policy evaluation take inside Wasm?

On the synthetic 8 KiB body, full policy evaluation took a median
**8 µs more per request** and **7 µs more per response** than looking up
a precomputed edit. Those are paired differences after subtracting the
empty clock interval on each callback. At p95, full evaluation took
longer in both directions in all eight rounds.

| Direction | Full policy, median / p95 | Fixed lookup, median / p95 | Paired full minus fixed, median / p95 |
| --- | ---: | ---: | ---: |
| Request | 11.5 / 17.5 µs | 3.0 / 4.0 µs | +8.0 / +12.5 µs |
| Response | 11.0 / 16.0 µs | 3.5 / 4.0 µs | +7.0 / +12.0 µs |

The full-policy median exceeded the fixed median in all eight request
rounds and seven response rounds, with one tie.
The empty interval had a median of **0 µs** and a p95 of **1 µs** in
every proxy and direction. A zero reading means both clock reads landed
on the same reported time. Even the fixed lookup exceeded its paired
empty interval in all 4,352 fixed-mode observations. Fractional
microseconds in the table come from taking medians.

![Per-round clock-corrected medians on a common scale. Full evaluation ranges from 9 to 28 microseconds and fixed lookup ranges from 3 to 9 microseconds.](assets/fixed-evaluation.svg)

**The estimate varied with run order.** When full policy ran first, the
median paired differences were +4.0 µs for requests and +3.5 µs for
responses. When fixed lookup ran first, both differences were +12.5 µs.
Each order occurred four times. To separate traffic order from proxy
startup, the next diagnostic will warm both proxies before alternating
traffic windows and vary which proxy starts and receives traffic first.

These intervals cover one part of enforcement. The earlier uninstrumented
comparison found a +0.698 ms client p95 difference and higher full-policy
worker CPU in four of eight rounds. The next release still requires an
end-to-end comparison against the plain router. The reference remains
**7 of 16 pairs within +2 ms**, and the Phase 2 latency gate remains open.
[Uninstrumented comparison](phase2-alternating-fixed-body.md) ·
[Release reference](phase2-release-windows.md)

## What did the clock enclose?

Both modes used one Wasm binary and inspected the same synthetic 8 KiB
JSON document. In full-policy mode, the timed call selected the matching
rule, parsed and inspected the body, removed the protected field and
returned the validated JSON. In fixed mode, the timed call compared the
route and all input bytes with the prepared fixture, then borrowed the
replacement bytes. The fixed lookup is a laboratory control. Both modes
read the input before timing and wrote and verified the edited output
afterward.

Each call first took two host clock readings around an empty operation.
It then took two more around the evaluator or lookup. The diagnostic
consumed the result inside the timed interval to keep the compiler from
moving the work past the final clock read. It emitted only the mode,
direction, counts, elapsed nanoseconds and clock-error count. A failed
clock reading, a backwards interval, a missing sample or an unexpected
guest record invalidates the run. The two measured intervals include
host-clock overhead and any interruption within the interval.

For each callback, we subtracted its own empty interval from its operation
interval. Negative differences were retained. Each proxy contributed the
median and p95 for the raw operation, empty interval and paired difference
in each direction. P95 uses observation 258 of 272 sorted samples, the
benchmark's existing percentile convention. The table takes the median of
the eight proxy statistics for each mode and direction. The comparison
between modes subtracts within each round before taking the median.

## Traffic and verification

Eight rounds alternated which mode ran first. Each mode started a fresh
two-worker Envoy proxy with a one-CPU quota, a 100 ms quota period and
128 MiB of memory. Four clients used fresh HTTP/1.1 connections with full
mutual TLS 1.3 handshakes. All 16 warmups and 256 timed exchanges per
proxy contributed in-guest samples. Each exchange verified the edit at
the upstream and the client. A separate preflight exercised incomplete
requests, alternate bodies, both fault-injected writes, mixed filter modes
and rejection of the experimental schema by the retained module.

The record contains aggregate durations and counts. Across 16 proxies,
4,352 exchanges yielded **8,704 directional observations** and **8,704
validated decision events**. The fault and retained modules served only
the preflight. [Control design and wire checks](phase2-dispatch.md#what-remains-when-the-edit-is-known-in-advance)

## Reproduce locally

Read the stored measurements with

```sh
python3 scripts/summarize-rate-sweep.py tests/host/fixed-evaluation.json
```

For a fresh run, start Docker and prepare the
[host-test Python environment](phase1.md#reproduce-locally). Run from the
repository root.

```sh
set -e
study="$PWD/tmp/fixed-evaluation-replay"
mkdir -p "$study/baseline" "$study/fault" "$study/runner"
git archive 8ba0af4 | tar -x -C "$study/baseline"
git archive bb54709 | tar -x -C "$study/fault"
git archive 4945848 | tar -x -C "$study/runner"
(cd "$study/baseline" && bash scripts/build-wasm.sh --wakeup)
(cd "$study/fault" && bash scripts/build-wasm.sh --fixed-body-faults)
(cd "$study/runner" && bash scripts/build-wasm.sh --fixed-body-timing)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-fixed-evaluation.py" \
  --retained "$study/baseline/dist/veilguard-wakeup.wasm" \
  --fault "$study/fault/dist/veilguard-fixed-body-fault.wasm" \
  --control "$study/runner/dist/veilguard-fixed-body-timing.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
