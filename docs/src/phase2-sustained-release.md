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
varies by round and the release target remains open. Next, measure
allocation counts and bytes during policy evaluation of the same 8 KiB
fixture, starting with decoded JSON strings. That measurement can identify
whether borrowing unescaped strings merits another proxy trial.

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
