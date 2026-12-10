# Does a wider header map favor a single pass?

Both Rust implementations took about **0.4 µs per snapshot** at the
smallest width and **0.8 µs** at the largest. With 40–41 fields, the
single pass was faster in **two of six paired rounds**. Keep the
single-pass implementation experimental. The guest scan shows no
consistent saving that would justify promoting it.

| Fields observed by Wasm | Two passes (µs) | Single pass (µs) | Paired single minus two (µs) | Rounds single pass was faster |
| --- | ---: | ---: | ---: | ---: |
| 8–9 | 0.416 | 0.398 | +0.031 | 3/6 |
| 16–17 | 0.484 | 0.471 | −0.014 | 3/6 |
| 40–41 | 0.792 | 0.799 | +0.006 | 2/6 |

![Faint lines show individual rounds. Both median scan times rise together from about 0.4 microseconds at baseline to 0.8 with 32 added fields.](assets/header-timing.svg)

Looking within the same round, adding 32 fields shifted the single-minus-two
difference by a median **+0.053 µs**. Only two rounds shifted in favor of a
single pass. In the two-pass build at the largest width, the scope scan took
0.061 µs and the representation scan took 0.733 µs. Individual medians need
not sum to the median total.

**Why correct for clock overhead?** At the largest width, raw medians were
1.097 µs for two passes and 0.972 µs for one. An empty timer pair cost about
0.15 µs, and the two-pass diagnostic took one extra pair on every snapshot.
That difference is large enough to change the apparent ranking.

The Phase 2 client p95 gate remains open. This experiment measured the Rust
loops after the SDK had produced an owned map. The next measurement will
time the request-header map read itself at the same three widths, including
the SDK's decoding and allocation. The [previous trial](phase2-single-pass.md)
contains the end-to-end measurements for the uninstrumented builds.

## What did the timer include?

Each filter role first obtains a request-header map from Envoy. The two-pass
build times the Rust method/path scan and the representation scan separately.
The single-pass build times one loop that performs both checks. The two-pass
diagnostic borrows the map for its representation scan so both timers end
before the map is freed. Fetching and decoding the map, enforcing the route
and peer policy, processing the body, and emitting audit events all fall
outside these intervals.

Each timed interval has a matching empty pair of host-clock reads. For each
proxy run we subtract the total empty-pair time from the total scan time,
then divide by the number of snapshots. Two passes contribute two pairs per
snapshot. A single pass contributes one. The table takes the median of the
six run averages. Its paired difference is computed within each round first.
The clock measures elapsed time and can include a descheduled worker.

## How did we keep the runs comparable?

Each round included both builds at all three widths. Across six rounds,
each combination appeared once in each position and followed each of the
other five combinations once. Every run used a fresh local Envoy proxy, the
same policy and 8 KiB synthetic JSON, four clients, two workers, a one-CPU
quota per 100 ms and a 128 MiB proxy limit. The added fields all had
equal-length names and the same synthetic value.

The 36 runs completed 9,216 timed exchanges and 576 warmups over fresh
HTTP/1.1 connections with full downstream TLS 1.3 mutual authentication.
The guest totals include both groups. The client checked the edited response
and the fixture checked the forwarded request. Each proxy emitted 272
successful decisions per direction. Two filter roles examined each request,
giving 19,584 snapshots and 29,376 matching empty clock intervals.

Before measurement, each build admitted the expected edit at every width.
An out-of-scope path with an invalid content type produced a scope denial.
On the admitted route, the same content type produced a header denial.
Neither rejection reached the fixture. A separate split-response check
confirmed that the enforcing proxy held the response through its final byte.
The public record contains aggregate counts, durations and build identifiers.

## Reproduce locally

Read the stored result with

```sh
python3 scripts/summarize-rate-sweep.py tests/host/header-timing.json
```

For a fresh measurement, start Docker and prepare the
[host-test Python environment](phase1.md#reproduce-locally). Run from the
repository root with the pinned Rust toolchain.

```sh
set -e
study="$PWD/tmp/header-timing-replay"
mkdir -p "$study/runner"
git archive 802b989 | tar -x -C "$study/runner"
(cd "$study/runner" && bash scripts/build-wasm.sh --two-pass-timing &&
  bash scripts/build-wasm.sh --single-pass-timing)
dist="$study/runner/dist"
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-header-timing.py" \
  --two-pass "$dist/veilguard-two-pass-timing.wasm" \
  --single-pass "$dist/veilguard-single-pass-timing.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
