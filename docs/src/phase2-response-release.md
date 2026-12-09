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
from work done inside it. The [callback measurements](#where-does-the-queue-release-spend-its-time)
follow below. The sustained fresh-connection release gate still requires
the ordinary router comparison.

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

## Where does the queue release spend its time?

A second diagnostic build reads the host clock at four points on an
approved response. The same completion record carries the release source,
the total approval wait and, for queue releases, the three durations below.

| Interval | Starts | Ends |
| --- | --- | --- |
| Through enqueue | Inspector takes the existing approval timestamp just before publishing its decision | The notification enqueue hostcall returns successfully and the inspector reads the clock |
| Awaiting callback | That post-enqueue timestamp | The holder enters the queue-ready callback, before checking the queue token or dequeuing the hint |
| Inside callback | That callback-entry timestamp | The holder has selected the stream and verified approval, abort state and deadline, and takes its last timestamp before reporting the sample and calling resume |

The callback interval excludes formatting and publishing the diagnostic sample
and executing the resume hostcall. The delivery interval includes recording
the enqueue timestamp and any delay before the host invokes the guest. It
measures elapsed time and cannot distinguish worker scheduling from other
work on the event loop.

The parser checks that the three durations sum to the guest's approval wait
on every queue release. A watchdog tick can release a stream independently.
It contributes to the overall distribution and its own row. The three
queue intervals are defined only for streams that the queue released.
Absolute clock values stay in stream-local state or the callback stack.
The report contains counts and elapsed-time aggregates.

All four configurations wrote the six Envoy spans. The first used the
retained Wasm. The second used an uninstrumented build from the new
source, which compiled to different bytes. The third enabled the guest
timers on the same source, and the fourth also wrote their durations into
the completion record. Eight rounds balanced run order at 550 scheduled
requests/s with the same 8 KiB fixture, four fresh-connection clients,
two workers and one CPU. All three builds passed the blocked-request and
held-final-byte preflights before scoring.

### What happened on the slowest streams?

**The longest queue releases spent most of their approval wait awaiting
callback entry.** Of the 120 streams at or above their run's post-receipt
p95, 112 were released by the queue. On those 112, an average **565.6 µs**
elapsed between successful enqueue and callback entry, or **98.0%** of their
577.2 µs mean approval wait. The callback took 6.2 µs to reach its
pre-resume timestamp. Each row below weights streams equally.

| Release source and selection | Streams | Through enqueue | Awaiting callback | Inside callback | Approval wait | Envoy post-receipt wait |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Queue, all | 2,108 | 4.9 µs | 84.8 µs | 5.9 µs | 95.6 µs | 154.0 µs |
| Queue, post-receipt tail | 112 | 5.4 µs | 565.6 µs | 6.2 µs | 577.2 µs | 661.5 µs |
| Watchdog, all | 68 | — | — | — | 115.6 µs | 169.1 µs |
| Watchdog, post-receipt tail | 8 | — | — | — | 456.9 µs | 534.8 µs |

![Mean queue approval wait grew from 95.6 µs overall to 577.2 µs in the tail. Almost all of the increase occurred before the callback began.](assets/queue-callback.svg)

All 8,192 timed exchanges returned the expected edited bytes. Envoy began
sending after full upstream receipt on all 8,704 observed streams, including
warmup. The mean post-receipt waits were 141.4 µs on the retained build,
143.1 µs on the uninstrumented rebuild, 162.6 µs with guest timing enabled
and 154.5 µs with the guest fields included in the completion record.

| Change, paired within each round | Pairs meeting load checks | Median client p95 delta, all pairs | Median client p95 delta, qualifying pairs | Median post-receipt p95 delta, qualifying pairs |
| --- | ---: | ---: | ---: | ---: |
| Retained to uninstrumented rebuild | 2/8 | +0.559 ms | −0.959 ms | −23.5 µs |
| Enable guest timing on the rebuilt source | 2/8 | +0.297 ms | +0.181 ms | +51.5 µs |
| Include guest fields in the completion record | 3/8 | −0.474 ms | −0.042 ms | +17.0 µs |

Only two same-source build pairs met the load checks. Use the durations
to locate the wait within the diagnostic, with the controls above showing
how far client and server timings moved between runs. The sustained
fresh-connection release gate remains open.

The next experiment should compare one and two Envoy workers at the same
one-CPU quota. Keep the fixture, scheduled load and full-body hold fixed.
Measure enqueue-to-entry time alongside CPU throttling and report how
many runs sustain the schedule at each worker count. This tests whether
worker count changes the delivery wait that dominates the two-worker tail.

### Reproduce the callback measurements

Use the local Docker and Python setup above. Each build command runs in
its own source checkout. The runner checks the three Wasm digests before
starting traffic.

```sh
set -e
study="$PWD/tmp/queue-callback-replay"
mkdir -p "$study/prior/tmp" "$study/current/tmp"
git archive 557ae48 | tar -x -C "$study/prior"
git archive 8b412f6 | tar -x -C "$study/current"
(cd "$study/prior" && bash scripts/build-wasm.sh --wakeup)
(cd "$study/current" && bash scripts/build-wasm.sh --wakeup && bash scripts/build-wasm.sh --queue-timing)
.tools/host-tests/bin/python "$study/current/scripts/benchmark-response-release.py" \
  --retained "$study/prior/dist/veilguard-wakeup.wasm" \
  --queue-control "$study/current/dist/veilguard-wakeup.wasm" \
  --diagnostic "$study/current/dist/veilguard-queue-timing.wasm" >"$study/results.json"
python3 "$study/current/scripts/summarize-rate-sweep.py" "$study/results.json"
```

To repeat the wire and privacy checks on the diagnostic module, keep the
same shell and run

```sh
(cd "$study/current" && bash scripts/build-wasm.sh --queue-timing-faults)
.tools/host-tests/bin/python "$study/current/scripts/test-policy-host.py" \
  --variant queue-timing \
  --image envoyproxy/envoy@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb
```

The check requires the expected decision events and one bounded timing
record per successful edit in the diagnostic build. It checks raw proxy
output for synthetic privacy markers before parsing those events.

To inspect the saved aggregates, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/queue-callback.json
```
