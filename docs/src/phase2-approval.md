# What does it cost to check approval?

Before VeilGuard releases headers, the holder reads the inspector's state from
Envoy and compares it with the approval record it expects for this policy and
stream direction. A queue notification prompts the holder to look again.
Release requires matching live state, a clear abort check and time remaining
before the stream deadline.

The [previous study](phase2-hostcalls.md) timed this protocol as one group.
We split the measurements and tested whether preparing the expected bytes
once per configuration would reduce latency on the sustained 8 KiB workload.

## What ran inside the proxy

| Operation | What the diagnostic timed |
| --- | --- |
| Read approval state | Fetch the stream-local inspector or holder record. |
| Write approval state | Publish the current state to the stream. |
| Check or set an abort | Access the stream's abort property. |
| Wake the holder | Manage queue addresses, register or resolve queues, and send or drain hints. |
| Prepare expected bytes | Construct the binding or state record inside the guest. The SDK operations above have separate timers. |

The trial prepared the inspecting, holding and approved records when each
filter loaded its configuration. Each new stream retained a reference to
that configuration. Both filters continued to read live state on every check,
verify body replacement, and enforce aborts and deadlines.

## How to read the measurements

Four clients established fresh mutual TLS connections to a local stock Envoy
proxy with two workers, one CPU, a 100 ms quota period and a 128 MiB memory
limit. For each proxy, the diagnostic timers and worker CPU cover 16 warmups
and 256 timed exchanges. The end-to-end p95 uses the 256 timed exchanges.
The fixture checked request bytes at the upstream and response bytes at the
client. All public records contain aggregate results and public build digests.

Each diagnostic interval includes the cost of reading the clock and any
scheduling delay. Worker CPU measures time the two workers actually ran.
The ordinary Wasm binaries supply the latency and worker CPU comparisons.

| Median elapsed time per exchange | Previous | Trial | Trial repeat |
| --- | ---: | ---: | ---: |
| Read approval state | 13.58 µs | 13.63 µs | 13.38 µs |
| Write approval state | 6.75 µs | 6.89 µs | 6.68 µs |
| Check or set an abort | 9.97 µs | 10.12 µs | 9.62 µs |
| Wake the holder | 13.58 µs | 12.91 µs | 12.53 µs |
| Prepare expected bytes | 6.26 µs | 0.03 µs | 0.02 µs |

Each cell is the median of four batch averages. One previous-build batch
averaged 61.80 µs for queue operations. The three others averaged 12.96–13.70 µs.
Preparing records fell from about 18 operations per exchange to six per
proxy batch. Approval reads and queue work each took about 13.6 µs on the
previous build. Neither consistently dominated the comparison.

## Did precomputation improve sustained traffic?

Each entry below is added p95 in milliseconds over the plain router in the
same round. The target is at most 2 ms. The two comparisons rotated all four
proxy profiles through every run position and used identical binary digests.

| Comparison | Ordinary build | Round 1 | Round 2 | Round 3 | Round 4 |
| --- | --- | ---: | ---: | ---: | ---: |
| First | Previous | 7.177 | 5.217 | 4.878 | 9.141 |
| First | Precomputed | 9.651 | 6.872 | 12.068 | 9.096 |
| Repeat | Previous | 8.368 | 9.138 | 8.937 | 10.751 |
| Repeat | Precomputed | 7.466 | 9.434 | 2.759 | 5.700 |

Both builds missed the target in all eight matched rounds. Precomputation
reduced added p95 in four and reduced worker CPU in two. Per batch, the trial
ranged from saving 17.16 ms of worker CPU to consuming an extra 20.99 ms.
We retained per-stream preparation and kept the split diagnostic timers.
The experimental source is available at `da46d5b`. The ordinary baseline
numbers above refer to the pinned `f175b55` binary. Rebuilding the retained
implementation with the diagnostic hooks in the source produces a different
ordinary digest. In four additional rounds, this exact retained build added
11.245, 10.495, 0.099 and 10.352 ms over its router. It met the target in one
round. The [Phase 2 performance target](phase2-latency.md) remains open.

All 16,384 timed exchanges passed across the four studies. The aggregate
records are `tests/host/approval-baseline.json`, `tests/host/approval-trial.json`,
`tests/host/approval-repeat.json` and `tests/host/approval-retained.json`.
In the last file, the `trial` column identifies the retained build.

## Reload and rollback

The local authenticated Envoy test upgraded one filter role at a time.
With different binaries and matching policy, the upstream received the
expected redacted request and the client received the expected redacted
response. A stream was then held open while one role loaded a different
policy under the same revision. A fresh request returned 403 with
`pair-mismatch` and delivered zero upstream headers. The open stream
completed under its original policy. After restoring the previous binary and
policy, a fresh exchange passed. The test repeated this sequence for the
other role. Concurrent HTTP/2 editing, split-input denial, cancellation
and recovery also passed. Both the precomputation trial and the retained
per-stream build passed this local suite against the pinned previous binary.

## Reproduce locally

Use the [local Docker setup](phase2-latency.md#reproduce-the-router-control).
The following commands build the ordinary reference, the initial diagnostic,
and the experimental modules from the measured revisions.

```sh
set -e
study="$PWD/tmp/approval-replay"
mkdir -p "$study/ordinary" "$study/diagnostic" "$study/trial"
git archive f175b55 | tar -x -C "$study/ordinary"
git archive 27aa4eb | tar -x -C "$study/diagnostic"
git archive da46d5b | tar -x -C "$study/trial"
(cd "$study/ordinary" && bash scripts/build-wasm.sh --wakeup)
for variant in hostcalls wakeup; do
  (cd "$study/diagnostic" && bash scripts/build-wasm.sh "--$variant")
done
for variant in wakeup hostcalls wakeup-faults; do
  (cd "$study/trial" && bash scripts/build-wasm.sh "--$variant")
done
baseline="$study/ordinary/dist/veilguard-wakeup.wasm"
trial="$study/trial/dist"
runner=scripts/benchmark-hostcalls.py
.tools/host-tests/bin/python "$runner" --approval --baseline "$baseline" \
  --diagnostic "$study/diagnostic/dist/veilguard-hostcalls.wasm" >"$study/baseline.json"
for run in trial repeat; do
  .tools/host-tests/bin/python "$runner" --approval --baseline "$baseline" \
    --trial "$trial/veilguard-wakeup.wasm" --diagnostic "$trial/veilguard-hostcalls.wasm" \
    >"$study/$run.json"
done
.tools/host-tests/bin/python "$runner" --approval --baseline "$baseline" \
  --trial "$study/diagnostic/dist/veilguard-wakeup.wasm" \
  --diagnostic "$study/diagnostic/dist/veilguard-hostcalls.wasm" >"$study/retained.json"
envoy=$(python3 -c 'import json; print(json.load(open("tests/host/approval-trial.json"))["envoy_image"])')
.tools/host-tests/bin/python "$study/trial/scripts/test-policy-host.py" \
  --variant wakeup --rollback-module "$baseline" --image "$envoy"
```
