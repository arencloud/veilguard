# How long does VeilGuard take to release an approved response?

The [final-byte experiment](phase2-upstream-timing.md#how-much-time-elapsed-after-the-last-upstream-byte)
found that the retained filter held the response for an average of 141.2 µs
after Envoy received its last upstream byte. This experiment measures the
policy evaluator and the response holder on each stream to see how their
durations compare with that wait.

## What does each clock measure?

| Interval | Start | End |
| --- | --- | --- |
| Post-receipt wait (Envoy) | Envoy receives the last upstream response byte | Envoy begins sending the downstream response |
| Policy evaluation (diagnostic Wasm) | The inspector calls the compiled JSON policy on the buffered response | The evaluator returns the edited bytes |
| Approval wait (diagnostic Wasm) | After verifying the edited buffer and deadline, the inspector takes a timestamp immediately before publishing approval | The holder has checked approval and its deadline and takes a timestamp immediately before calling resume |

Envoy writes one completion record per stream. The diagnostic module
publishes two durations and the release source in stream-local filter
state. The completion formatter reads that property directly alongside the
six Envoy spans. This pairs the measurements without adding headers to
traffic or collecting stream IDs. The parser rejects missing records,
unknown release sources, malformed durations and inconsistent Envoy spans.

The three intervals have different endpoints. Reading the original body,
writing and verifying the edit, and forwarding after the resume call all
fall outside the two guest timers. The experiment records elapsed durations
on separate clocks. Their relative sizes guide the next experiment, but
subtracting the guest durations from Envoy's wait cannot identify where
the remaining time was spent.

## What changed between runs?

Four clients scheduled 550 fresh, mutually authenticated HTTP/1.1 connections
per second to a two-worker Envoy with a one-CPU quota. Each run checked
the edited bytes from an 8 KiB input on 16 warmup and 256 timed exchanges.
The order of the four configurations rotated over eight rounds.

| Build | Completion logging | What the comparison measures |
| --- | --- | --- |
| Retained | Off | Ordinary client and proxy |
| Retained | Six Envoy spans | Effect of writing the spans |
| Diagnostic | Same six spans | Effect of enabling guest timing and its diagnostic events |
| Diagnostic | Six spans plus guest timings | Effect of adding the two durations and release source to the record |

Before scoring, both builds passed a blocked-request check and the same
split-response check. The fixture held its last byte while the client
waited for headers. The plain router sent headers during the hold.
VeilGuard released headers only after the fixture continued, and the
client then received the complete edited body.

## Where did the slow responses spend time?

**On the 120 diagnostic streams with the longest post-receipt waits, policy
evaluation averaged 12.3 µs and the wait for the holder averaged 594.3 µs.**
Envoy measured 664.0 µs from receiving the last upstream byte to sending
the first downstream byte on those same streams.

| Diagnostic streams | Count | Mean post-receipt wait | Mean policy evaluation | Mean approval wait | Released by queue / watchdog tick |
| --- | ---: | ---: | ---: | ---: | ---: |
| All | 2,176 | 156.5 µs | 11.0 µs | 99.2 µs | 2,123 / 53 |
| At or above each batch's post-receipt p95 | 120 | 664.0 µs | 12.3 µs | 594.3 µs | 119 / 1 |

Each mean weights streams equally. The tail includes ties at each proxy's
p95 threshold and the 16 warmup exchanges participate in that ranking.
Client latency and throughput use the 256 timed exchanges per run.

![On the slow diagnostic streams, approval wait rose to 594.3 µs while evaluation averaged 12.3 µs.](assets/response-release.svg)

All 8,192 timed exchanges passed. On all 6,528 observed streams, including
warmup, Envoy sent its first downstream byte after receiving the last
upstream byte. With only the six Envoy spans logged, the retained build
averaged **157.0 µs** after receipt and the diagnostic build **149.4 µs**.
The diagnostic runs with guest measurements in the completion record
averaged **156.5 µs**.

### How much did observation change the measurement?

Each row pairs two configurations within the same round. Both runs must
meet the [scheduled-load checks](phase2-rate-sweep.md#how-to-read-the-comparison)
to qualify. Deltas are medians of paired differences. A negative value
means the second configuration had a lower measured p95.

| Change | Qualifying pairs | Client p95 delta, all pairs | Client p95 delta, qualifying pairs | Post-receipt p95 delta, qualifying pairs |
| --- | ---: | ---: | ---: | ---: |
| Enable six-span logging on the retained build | 2/8 | +0.607 ms | +0.755 ms | Unmeasured with logging off |
| Switch to the diagnostic build with the same six spans | 1/8 | −0.113 ms | +0.037 ms | +34.0 µs |
| Add guest timings to the diagnostic completion record | 0/8 | +1.061 ms | — | — |

Only one source-matched build pair met the load checks with six-span
logging. No pair qualified for the extra guest fields, so their effect on
client latency at matched load remains unresolved. The approval wait grew
from 99.2 µs across all joined streams to 594.3 µs in the tail. The release
source counts alone cannot distinguish delay before the queue callback
from work done inside it. The next experiment should time the interval
from notification to callback entry and from entry to the holder's resume
call, with watchdog releases reported separately. Keep the final-byte
preflight and the retained build as controls. The sustained fresh-connection
release gate still requires the ordinary router comparison.

## How to reproduce the comparison

Use the Python environment from the [host setup](phase1.md#reproduce-locally)
and a running Docker engine. The runner checks both module digests against
the experiment pins before starting a proxy. Build both artifacts from the
same checkout. An older guest-timing build also emits valid samples but
includes different application code.

```sh
set -e
study="$PWD/tmp/response-release-replay"
mkdir -p "$study/source/tmp"
git archive 80ad1a9 | tar -x -C "$study/source"
(cd "$study/source" && bash scripts/build-wasm.sh --wakeup && bash scripts/build-wasm.sh --wakeup-timing)
.tools/host-tests/bin/python "$study/source/scripts/benchmark-response-release.py" \
  --retained "$study/source/dist/veilguard-wakeup.wasm" \
  --diagnostic "$study/source/dist/veilguard-wakeup-timing.wasm" >"$study/results.json"
python3 "$study/source/scripts/summarize-rate-sweep.py" "$study/results.json"
```

To inspect the recorded aggregates from the repository root, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/response-release.json
```
