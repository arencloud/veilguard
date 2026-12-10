# Does the retained filter meet the sustained latency target?

The [450 requests/s study](phase2-queue-workers.md#results-at-450-requestss)
found shorter queue delivery with two workers on slow responses in five of
six matched rounds. Here the four clients send their next request as soon
as the previous exchange completes. Throughput is an outcome of each run.

## How the release score is calculated

Each round starts a plain router and the retained VeilGuard filter on
separate, identically limited proxies. Both use two workers sharing a
100 ms CPU allowance per 100 ms period, a 128 MiB memory limit and fresh
HTTP/1.1 connections with mutual TLS. Four clients each send four warmup
and 64 timed requests. The upstream fixture checks the request bytes,
and the client checks the response bytes for its profile.

Subtract the router's client p95 from the retained filter's client p95
in the same round. A difference of **2 ms or less** meets the target
for that round. Both scored proxies use ordinary clients with completion
timing disabled. The two proxies run back to back, with their order
reversed in half the rounds.

Each round also starts a second identical router and a diagnostic filter
on separate proxies. The second router measures variation between two
ordinary router runs. The diagnostic pairs Envoy's post-receipt wait with
the guest's queue and watchdog observations on each stream. Eight rounds
cover both orders within each pair and both orders of the two pairs.
All eight rounds contribute to the score.

## Release result

**The retained filter met the 2 ms target in one of eight rounds.** The
median within-round difference was **+5.49 ms**. Round four passed at
+1.174 ms. Round eight missed by 0.053 ms. The sustained Phase 2 latency
gate remains open.

| Round | Plain router p95 | Retained filter p95 | Added p95 | Within 2 ms |
| ---: | ---: | ---: | ---: | --- |
| 1 | 10.585 ms | 15.924 ms | +5.339 ms | No |
| 2 | 9.721 ms | 15.357 ms | +5.636 ms | No |
| 3 | 10.216 ms | 12.545 ms | +2.329 ms | No |
| 4 | 9.693 ms | 10.867 ms | +1.174 ms | Yes |
| 5 | 10.507 ms | 18.698 ms | +8.191 ms | No |
| 6 | 8.103 ms | 19.315 ms | +11.212 ms | No |
| 7 | 8.891 ms | 15.886 ms | +6.995 ms | No |
| 8 | 9.091 ms | 11.144 ms | +2.053 ms | No |

![Per-round added p95 for the retained filter and a second identical router. Round four was the only retained score below the 2 ms target.](assets/sustained-release.svg)

The two routers differed by up to 2.213 ms in absolute terms. This makes
the narrow miss in round eight hard to distinguish from run variation.
Five retained scores exceeded 5 ms. All eight scored pairs together
completed 4,096 timed exchanges, and the reference router and diagnostic
filter completed another 4,096. Every client received the expected bytes.
Both filter builds also passed the blocked-request and held-final-byte checks.

| Profile | Median client p95 | Median completed requests/s | Median worker CPU per batch | Throttled periods / periods |
| --- | ---: | ---: | ---: | ---: |
| Plain router | 9.71 ms | 676.3 | 403.6 ms | 21 / 39 |
| Retained filter | 15.62 ms | 591.4 | 463.6 ms | 31 / 41 |
| Reference router | 10.29 ms | 690.8 | 390.5 ms | 20 / 36 |
| Diagnostic filter | 15.28 ms | 591.5 | 459.9 ms | 32 / 42 |

CPU and quota counts cover warmup and timed traffic. The p95 and throughput
columns cover timed traffic only. The table summarizes each profile over
eight rounds; the release score uses paired differences.

## Where did diagnostic responses wait?

Envoy received the complete upstream body before starting downstream
transmission on all 2,176 diagnostic streams. The queue released 2,087
of these and the watchdog released 89. The slow group contains streams
at or above their own run's p95 for the interval from final upstream byte
to first downstream byte. Each mean weights the selected streams equally.

| Release source and selection | Streams | Mean queue delivery | Mean callback work before resume | Mean approval wait | Mean post-receipt wait |
| --- | ---: | ---: | ---: | ---: | ---: |
| Queue, all | 2,087 | 95.5 µs | 6.1 µs | 106.4 µs | 172.9 µs |
| Queue, slow group | 114 | 644.6 µs | 7.8 µs | 658.5 µs | 888.9 µs |
| Watchdog, all | 89 | — | — | 108.4 µs | 165.2 µs |
| Watchdog, slow group | 6 | — | — | 749.3 µs | 796.7 µs |

For slow queue releases, most of the approval wait elapsed between
successful enqueue and callback entry. The scored client p95 measures the
whole exchange on a different proxy. These measurements cannot assign a
fraction of the 5.49 ms median added p95 to queue delivery.

The ordinary guest allocates and formats a success record for each edit.
The [next experiment](#does-borrowing-the-success-event-improve-sustained-latency)
measures what happens when the guest borrows those fixed bytes.

## Reproduce the comparison

Use the Python environment from the [local host setup](phase1.md#reproduce-locally)
and a running Docker engine. The runner verifies the module digests before
traffic, checks the worker threads and CPU quota, and verifies that the
client established fresh TLS sessions.

```sh
set -e
study="$PWD/tmp/sustained-release-replay"
mkdir -p "$study/retained/tmp" "$study/current/tmp"
git archive 557ae48 | tar -x -C "$study/retained"
git archive 063304a | tar -x -C "$study/current"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
(cd "$study/current" && bash scripts/build-wasm.sh --queue-timing)
.tools/host-tests/bin/python "$study/current/scripts/benchmark-sustained-release.py" \
  --retained "$study/retained/dist/veilguard-wakeup.wasm" \
  --diagnostic "$study/current/dist/veilguard-queue-timing.wasm" >"$study/results.json"
python3 "$study/current/scripts/summarize-rate-sweep.py" "$study/results.json"
```

To inspect the stored aggregates, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/sustained-release.json
```

## Does borrowing the success event improve sustained latency?

The trial met the 2 ms added-p95 target in **three of eight rounds**.
Its median added p95 was **+5.02 ms**. Keep the trial opt-in.

A completed request edit and a completed response edit each have one fixed
success record. The trial passes a static string for the corresponding
direction to the same Wasm logging hostcall, at the same point after
successful resume. Block decisions continue through the existing formatter.

The native parity test compares both static strings byte for byte with the
original formatter. The wire suite checks the exact JSON encoding and
decision sequence, including denials. It also exercises failed edits,
deadline expiry, concurrent HTTP/2 streams, premature queue notifications
and mixed-binary rollback.

### How the trial is scored

Each of eight rounds runs four fresh proxies under the sustained profile
above. One plain router supplies the baseline for all three filter scores.
The retained filter is the binary from the preceding study. The ordinary
source control and the trial are built from the same revision, with only
the event feature toggled. Comparing the trial with that control isolates
the build change. Comparing it with the router scores the release target.
The order balances each profile across all four positions and balances
which profile immediately precedes another.

After the client timing and CPU snapshots, the runner inspects guest logs
locally. Each filter must emit exactly 272 request and 272 response success
records per batch, including warmup, with the expected bytes and no extra
guest messages. The plain router must emit zero. The report stores only
aggregate counts, durations, rates and artifact digests.

### What changed across the eight rounds?

| Build | Median worker CPU per batch | Median added client p95 | Rounds at or below +2 ms |
| --- | ---: | ---: | ---: |
| Plain router | 385.3 ms | Baseline | — |
| Retained filter | 459.1 ms | +5.79 ms | 1 of 8 |
| Same-source filter with ordinary events | 462.6 ms | +4.69 ms | 2 of 8 |
| Same-source filter with borrowed events | 451.2 ms | +5.02 ms | 3 of 8 |

![Per-round added client p95 for three filters. The borrowed-event trial crosses below the 2 ms target in rounds 1, 2 and 8.](assets/success-events.svg)

Comparing the two same-source builds within each round, the trial lowered
client p95 in the first four rounds and raised it in the last four. The
median paired difference was −1.98 ms. Worker CPU fell in five rounds,
with a median paired difference of −17.7 ms per batch. These differences
use paired measurements before taking the median. CPU covers the 16
warmups and 256 timed exchanges. Client p95 covers the timed exchanges.

All 8,192 timed exchanges passed request and response byte checks. Across
warmups and timed exchanges each enforcing build emitted exactly 2,176
success records per direction. All 13,056 records matched the expected
bytes. The router emitted zero guest events.

The local trial preserves the event contract, but its latency improvement
varies by round and the release target remains open. The
[allocation study](phase2-policy-allocations.md) measures the cost of
decoding JSON strings on the same 8 KiB fixture.

### Reproduce the success-event trial

From the repository root, use the same local Docker and Python setup.

```sh
set -e
study="$PWD/tmp/success-events-replay"
mkdir -p "$study/retained/tmp" "$study/current/tmp"
git archive 557ae48 | tar -x -C "$study/retained"
git archive 4d5307c | tar -x -C "$study/current"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
(cd "$study/current" && bash scripts/build-wasm.sh --wakeup && bash scripts/build-wasm.sh --success-event && bash scripts/build-wasm.sh --success-event-faults)
.tools/host-tests/bin/python "$study/current/scripts/test-policy-host.py" \
  --variant success-event --rollback-module "$study/retained/dist/veilguard-wakeup.wasm" \
  --image envoyproxy/envoy@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb
.tools/host-tests/bin/python "$study/current/scripts/benchmark-sustained-release.py" \
  --retained "$study/retained/dist/veilguard-wakeup.wasm" \
  --source-control "$study/current/dist/veilguard-wakeup.wasm" \
  --event-trial "$study/current/dist/veilguard-success-event.wasm" >"$study/results.json"
python3 "$study/current/scripts/summarize-rate-sweep.py" "$study/results.json"
```

To inspect the stored aggregates, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/success-events.json
```

## Does a shorter CPU quota period change response queue delivery?

**The 10 ms quota period reduced added client latency, while slow responses
spent longer waiting for their queue callbacks.** At the 100 ms release
setting, the retained filter added a median **5.321 ms** at client p95
and met the 2 ms target in **one of six rounds**. The Phase 2 latency
gate remains open.

The [earlier quota experiment](phase2-latency.md#does-the-cpu-quota-period-affect-sustained-latency)
found that replenishing CPU time more frequently reduced client p95 on
this host. This experiment measures the interval from a successful enqueue
to entry into the holder's queue callback. Two workers share one CPU under
both settings. The 100 ms period is the release configuration.

### How the comparison works

Each round starts six fresh proxies. Each quota period gets a plain router,
the retained Wasm filter and a diagnostic filter with queue timing enabled.
The runner reads the cgroup quota and period before traffic. Every condition
occupies each of the six positions once and immediately follows each other
condition once across the six rounds.

Four clients send the next 8 KiB exchange as soon as the previous one
completes, using a fresh mutually authenticated connection each time.
Throughput can differ between settings. For each period, subtract the
ordinary router's client p95 from the retained filter's p95 in the same
round. Only the original 100 ms comparison scores the release criterion.

On the separate diagnostic proxy, Envoy and Wasm record durations for the
same response. The slow group starts at the batch's p95 for time from the
last upstream byte to the first downstream byte. Within that group, compare
the mean enqueue-to-callback interval for responses released by the queue.
Watchdog releases have their own count. Diagnostic summaries cover all 272
responses per batch, including 16 warmups. The client score uses the 256
timed exchanges. Each diagnostic proxy is stopped before its timing file is read, and
only aggregates are retained in the report.

### What changed across the six rounds?

| Measurement | 100 ms period | 10 ms period |
| --- | ---: | ---: |
| Median added client p95 over same-period router | +5.321 ms | +0.295 ms |
| Rounds within +2 ms | 1 of 6 | 5 of 6 |
| Retained throughput, median requests/s | 601.5 | 598.2 |
| All diagnostic releases, queue / watchdog | 1,574 / 58 | 1,558 / 74 |
| Mean queue delivery, all queue releases | 84.5 µs | 100.5 µs |
| Slow diagnostic releases, queue / watchdog | 84 / 6 | 84 / 6 |
| Mean queue delivery, slow queue releases | 514.8 µs | 762.8 µs |
| Mean callback entry to pre-resume timestamp, slow queue releases | 7.1 µs | 46.7 µs |

![Added client p95 and mean queue delivery for each round. At 10 ms the client difference fell in five rounds, while slow queue delivery rose in five.](assets/queue-quota.svg)

The table weights delivery means by the number of queue-released streams.
Pairing measurements within each round gives a median change at 10 ms of
**−4.970 ms** in added client p95 and **+238.9 µs** in mean slow-response
queue delivery. Across all queue releases, the round mean increased in all
six rounds. Each queue release's enqueue, delivery and callback intervals
summed to its measured approval wait.

All 9,216 timed exchanges passed byte checks at both ends. The diagnostic
runs accounted for all 3,264 responses, including warmups. The client
clock covers fresh TLS and the complete exchange. Envoy selects slow
responses using only the interval after the last upstream byte. These
measurements came from separate proxies, so the two groups can contain
different exchanges. To locate the difference, the next diagnostic will
measure client latency and response queue delivery on the same exchanges.

### Reproduce the quota-period queue comparison

Use the local Docker and Python setup above. Build the two Wasm modules
at their recorded revisions, then run the comparison from the repository root.

```sh
set -e
study="$PWD/tmp/queue-quota-replay"
mkdir -p "$study/retained/tmp" "$study/diagnostic/tmp" "$study/runner/tmp"
git archive 557ae48 | tar -x -C "$study/retained"
git archive 063304a | tar -x -C "$study/diagnostic"
git archive 5be9b5e | tar -x -C "$study/runner"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
(cd "$study/diagnostic" && bash scripts/build-wasm.sh --queue-timing)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-sustained-release.py" \
  --quota-comparison --retained "$study/retained/dist/veilguard-wakeup.wasm" \
  --diagnostic "$study/diagnostic/dist/veilguard-queue-timing.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```

To inspect the stored aggregates, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/queue-quota.json
```
