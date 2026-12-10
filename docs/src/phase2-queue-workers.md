# Does one worker deliver queue notifications sooner?

In the [two-worker callback study](phase2-response-release.md#where-does-the-queue-release-spend-its-time),
slow queue-released responses averaged 565.6 µs between successful enqueue
and callback entry. The callback itself averaged 6.2 µs. This experiment
changes Envoy's worker count while keeping the CPU allowance and scheduled
arrival rate fixed.

## How the comparison works

Four clients schedule a total of 550 requests/s over fresh, mutually
authenticated HTTP/1.1 connections. Each proxy receives 16 warmup and
256 timed exchanges with the same 8 KiB input. The CPU allowance is
100 ms per 100 ms period, with default CPU placement and a 128 MiB memory
limit. The runner checks the actual worker threads and CPU quota before
measuring each proxy.

Each of eight rounds runs four configurations in balanced order. The
retained Wasm runs with completion logging off at each worker count.
The diagnostic Wasm runs at both counts and pairs response timing with
Envoy's completion record on each stream. Both binaries are pinned to
the preceding study. The blocked-request and held-final-byte preflights
run on both binaries at both worker counts.

The **post-receipt tail** includes streams at or above their own proxy
run's p95 for time from the final upstream byte to the first downstream
byte. The timing table separates queue and watchdog releases. Queue delivery
begins immediately after successful enqueue and ends at guest callback entry.
These statistics include warmup. Client p95 and schedule eligibility use
the 256 timed exchanges. Cgroup counters cover the whole proxy batch.

A run qualifies when its start and completion rates are each within 5% of
550 requests/s and at most 13 timed starts miss their slot by a full
interval. A pair qualifies only when both worker counts meet those checks
in the same round and on the same build. The retained controls show how
client latency and throttling change with diagnostics disabled.

## Reading the two attempts

The first eight-round attempt produced no qualifying worker pair. We kept
every run, rebuilt and verified the two module digests, then repeated the
full eight rounds once with identical settings. Each attempt has a separate
aggregate record. The graph and tables keep their results separate so a
change in achieved load is visible.

**Two workers delivered queue notifications sooner in 15 of 16 rounds,
but no round had both worker counts on schedule.** In the repeat, the
post-receipt tail averaged **814.1 µs with one worker** and **527.4 µs
with two**. These means describe observed streams. The comparison at an
equally sustained 550 requests/s remains unresolved.

| Attempt | Workers | All queue releases | Mean delivery, all | Queue / watchdog releases in tail | Mean delivery, queue tail | Mean callback work, queue tail |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 1 | 2,010 | 269.9 µs | 110 / 13 | 1,379.7 µs | 20.9 µs |
| 1 | 2 | 2,025 | 150.1 µs | 109 / 11 | 908.8 µs | 14.2 µs |
| 2 | 1 | 2,070 | 163.8 µs | 110 / 10 | 814.1 µs | 9.3 µs |
| 2 | 2 | 2,109 | 86.2 µs | 114 / 6 | 527.4 µs | 7.7 µs |

![Mean queue delivery time among slow responses at one and two workers for each attempt.](assets/queue-workers.svg)

### Which configurations sustained the schedule?

| Attempt | Build | Workers | Runs on schedule | Median completed requests/s | Median client p95 | Throttled periods / periods |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | Retained | 1 | 0/8 | 281.2 | 20.08 ms | 122 / 687 |
| 1 | Retained | 2 | 0/8 | 293.9 | 29.24 ms | 50 / 77 |
| 1 | Diagnostic | 1 | 0/8 | 236.6 | 21.61 ms | 0 / 85 |
| 1 | Diagnostic | 2 | 0/8 | 352.7 | 27.36 ms | 46 / 77 |
| 2 | Retained | 1 | 0/8 | 542.9 | 8.86 ms | 0 / 48 |
| 2 | Retained | 2 | 3/8 | 546.7 | 7.37 ms | 9 / 48 |
| 2 | Diagnostic | 1 | 0/8 | 538.9 | 9.53 ms | 0 / 48 |
| 2 | Diagnostic | 2 | 3/8 | 546.3 | 7.50 ms | 11 / 48 |

The client p95 column takes the median of eight run p95 values.
The differences below subtract the two-worker p95 from the one-worker
p95 in each round before taking the median.

| Attempt | Build | Qualifying pairs | Median client p95 difference, all | Median client p95 difference, qualifying |
| ---: | --- | ---: | ---: | ---: |
| 1 | Retained | 0/8 | −6.674 ms | — |
| 1 | Diagnostic | 0/8 | −4.675 ms | — |
| 2 | Retained | 0/8 | +1.273 ms | — |
| 2 | Diagnostic | 0/8 | +1.767 ms | — |

In the repeat, every configuration met both rate windows on all eight
runs. Late starts decided eligibility. With one worker, even the best
retained run had 33 late starts and the best diagnostic run had 17,
against a limit of 13. With two workers, three retained runs and three
diagnostic runs qualified. The one-worker diagnostic recorded zero
throttled periods in both attempts despite its longer queue delivery
times. The cgroup counters cover whole batches and cannot attribute an
individual notification's wait to CPU throttling.

One retained one-worker batch in the first attempt contributed 613
of that configuration's 687 quota periods and all 122 throttled periods.
The record includes this outlier. The timing data do not establish its
cause. In the repeat, the same configuration recorded zero throttled
periods across eight batches. The change in sign of the retained client
p95 difference between attempts also limits any configuration recommendation.

Across the two attempts, all **16,384 timed exchanges** returned the
expected edited bytes. The diagnostic runs produced **8,704 stream
records**, including warmup. All showed downstream transmission starting
after upstream reception finished. Queue and watchdog counts reconciled
in every run, and the three queue intervals summed to each stream's
approval wait.

The [450 requests/s comparison](#results-at-450-requestss) follows below.
The earlier [rate sweep](phase2-rate-sweep.md) supplies a reference at that rate.
The release gate continues to use the retained filter and a plain router
on the sustained two-worker, fresh-connection profile.

## Results at 450 requests/s

At this rate the allowed window for both starts and completions is
427.5–472.5 requests/s. Each slot is 2.22 ms. A run still qualifies with
at most 13 timed starts a full slot late. Both worker counts must qualify
in the same round to compare delivery at matched load.

**Six of eight diagnostic pairs sustained the schedule with both worker
counts.** In those pairs, the mean time from enqueue to callback entry
among slow queue-released responses was **495.7 µs with one worker**
(87 streams) and **338.7 µs with two** (84 streams). Two workers had the
shorter mean in five of the six rounds. Taking the difference within each
round first gives a median reduction of 104.6 µs.

| Diagnostic rounds | Workers | Queue / watchdog releases in tail | Mean delivery, all queue releases | Mean delivery, queue releases in tail | Mean callback work, queue releases in tail |
| --- | ---: | ---: | ---: | ---: | ---: |
| All eight | 1 | 116 / 4 | 84.5 µs | 536.9 µs | 6.4 µs |
| All eight | 2 | 112 / 8 | 61.4 µs | 325.3 µs | 8.6 µs |
| Qualifying | 1 | 87 / 3 | 81.2 µs | 495.7 µs | 6.1 µs |
| Qualifying | 2 | 84 / 6 | 60.8 µs | 338.7 µs | 7.3 µs |

![Time between successful enqueue and callback entry at 450 scheduled requests/s.](assets/queue-workers-450.svg)

Each timing mean weights streams equally. The client p95 column below is
the median of eight run p95 values.

| Build | Workers | Runs on schedule | Median completed requests/s | Median client p95 | Throttled periods / periods |
| --- | ---: | ---: | ---: | ---: | ---: |
| Retained | 1 | 5/8 | 447.7 | 8.13 ms | 0 / 56 |
| Retained | 2 | 6/8 | 447.8 | 7.14 ms | 2 / 56 |
| Diagnostic | 1 | 7/8 | 448.0 | 8.72 ms | 0 / 56 |
| Diagnostic | 2 | 6/8 | 447.9 | 7.52 ms | 0 / 56 |

Four of eight retained pairs qualified. In those four, the two-worker
client p95 was lower by a median of 0.627 ms. None of the qualifying
retained or diagnostic runs recorded a throttled CPU period. All 8,192
timed exchanges returned the expected edited bytes. The 4,352 diagnostic
stream records, including warmup, all placed downstream transmission
after complete upstream receipt.

The 450 requests/s result supports keeping two workers for the next
release-profile measurement. Run the uninstrumented retained build and
plain router under sustained fresh connections to score the 2 ms added-p95
gate, and measure queue delivery on a separate diagnostic run under the
same workload. This scheduled worker comparison measures a different
latency difference and leaves the release gate open.

### Certificate timing during the local run

The first attempt stopped during round four on a TLS certificate-validity
alert. A clock readiness check stopped the next attempt before round three
when the Docker VM was about 95 seconds behind the certificate issuer.
The completed run used fresh synthetic certificates whose 24-hour validity
starts five minutes before issuance. The original trust, peer identity and
expiry checks remain active. Neither partial attempt contributes to the
reported results.

## Reproduce the worker comparison

Use the Python environment from the [local host setup](phase1.md#reproduce-locally)
and a running Docker engine. Build the retained and diagnostic Wasm from
their respective source revisions, then run the benchmark from the
checkout containing the comparison.

```sh
set -e
study="$PWD/tmp/queue-workers-replay"
mkdir -p "$study/retained/tmp" "$study/current/tmp"
git archive 557ae48 | tar -x -C "$study/retained"
git archive 73c96f5 | tar -x -C "$study/current"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
(cd "$study/current" && bash scripts/build-wasm.sh --queue-timing)
.tools/host-tests/bin/python "$study/current/scripts/benchmark-response-release.py" \
  --worker-comparison --retained "$study/retained/dist/veilguard-wakeup.wasm" \
  --diagnostic "$study/current/dist/veilguard-queue-timing.wasm" >"$study/results.json"
python3 "$study/current/scripts/summarize-rate-sweep.py" "$study/results.json"
```

For the lower-rate comparison, use the same binaries and the runner with
the synthetic certificate fix.

```sh
mkdir -p "$study/lower/tmp"
git archive 802a703 | tar -x -C "$study/lower"
.tools/host-tests/bin/python "$study/lower/scripts/benchmark-response-release.py" \
  --worker-comparison --rate 450 --retained "$study/retained/dist/veilguard-wakeup.wasm" \
  --diagnostic "$study/current/dist/veilguard-queue-timing.wasm" >"$study/results-450.json"
python3 "$study/lower/scripts/summarize-rate-sweep.py" "$study/results-450.json"
```

To inspect the stored aggregates, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/queue-workers.json
python3 scripts/summarize-rate-sweep.py tests/host/queue-workers-repeat.json
python3 scripts/summarize-rate-sweep.py tests/host/queue-workers-450.json
```
