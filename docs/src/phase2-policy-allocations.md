# What does decoding a JSON string cost?

On the sustained 8 KiB fixture, borrowing unescaped JSON strings reduced
native policy evaluation from **six allocations to three** and saved
**8,177 bytes per body**. One escape in the long padding value cut that
saving to 14 bytes. The [local Envoy trial](#does-borrowing-improve-proxy-latency)
measures how that saving translates to client latency on fresh connections.

## What did the allocator count?

Each cell reports one evaluation. Requests and responses produced the same
counts. The number in parentheses is the count of reallocations, recorded
separately from allocations.

| 8,192-byte input | Ordinary allocations (reallocations) | Trial allocations (reallocations) | Ordinary bytes | Trial bytes | Bytes saved |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original sustained fixture | 6 (0) | 3 (0) | 16,665 | 8,488 | 8,177 |
| One escape in the padding value | 7 (1) | 5 (1) | 24,818 | 24,804 | 14 |
| One escape in each member name | 8 (0) | 7 (0) | 16,671 | 8,518 | 8,153 |

The evaluator checks two member names and one string value in this fixture.
The ordinary decoder creates an owned string for each. With
`lab-borrowed-strings` enabled, Serde can lend the evaluator a slice of the
input for an unescaped string. For an escaped string, it still supplies
decoded text. Both builds run detectors on decoded text, compare decoded
keys for duplicates and selectors, and copy the original spelling of
retained tokens into the output buffer.

Escaping only the seven-byte names leaves the large value available to
borrow. Escaping the value leaves only the two names available to borrow.
The 8,192-byte output reservation is present in every successful evaluation.

## How to reproduce it

From the repository root, use the [host-test Python environment](phase1.md#reproduce-locally)
and the pinned Rust toolchain.

```sh
.tools/host-tests/bin/python scripts/benchmark-policy-allocations.py
```

The runner reuses the proxy study's input, expected bytes and two-direction
policy. It shortens the synthetic padding in the escaped controls to keep
wire length fixed. A single-threaded release binary compiles the policy
before taking allocator snapshots immediately before and after each
`Policy::evaluate` call. Allocated bytes include requested allocation
sizes and increases in size from reallocation. Peak memory, allocator
overhead, logging and proxy time are outside the measurement.

Each build checked all 256 outputs per direction and fixture against the
expected bytes and required identical allocation counts on every iteration.
Two complete runs on native arm64 macOS with Rust 1.100.0 produced identical
aggregates. The stored report is `tests/host/policy-allocations.json`.

The benchmark uses the MIT-licensed `stats_alloc` 0.1.10 as a native-only
development dependency. The pinned release has no dependencies. Its stable
implementation forwards to the system allocator and counts operations with
atomics. Its release changelog dates to 2022, so the exact version and
counter semantics should be reviewed when updating it. Cargo excludes it
from the Wasm runtime dependency tree.

The same native tests passed with both decoders, including escaped detector
matches in removed fields, duplicate keys in both insertion orders and
byte-exact retained Unicode.

## Does borrowing improve proxy latency?

**Keep the borrowed-string decoder opt-in.** It added a median **6.06 ms**
to client p95 over the router and met the 2 ms target in **two of eight
rounds**. Against ordinary decoding from the same source, its client p95 was
higher in seven rounds. The native allocation saving reproduced, but the
proxy trial gives no reason to switch the default decoder.

### Wire and rollback checks

The local trial passed authenticated request and response editing,
chunk-split denials, failed writes, deadline expiry, concurrent HTTP/2
recovery and mixed-binary rollback in each filter role. All 16 detector
cases agreed with the ordinary native simulator.

Each of the three enforcing Wasm builds also ran the two escaped 8 KiB
fixtures from the allocation study. The upstream checked the edited request
bytes and the client checked the edited response bytes. Both insertion
orders of a literal and an escaped duplicate key in a removed subtree were
denied before upstream headers arrived. An escaped email address in a member
name inside a removed field produced a detector denial. All seven expected
decision records per filter matched byte for byte.

### Sustained comparison

Four clients established fresh HTTP/1.1 connections with mutual TLS. Each
proxy had two workers sharing one CPU, a 100 ms quota period and 128 MiB of
memory. Each round ran a plain router, the retained filter, and two builds
from the same source with ordinary or borrowed string decoding. All three
filters used ordinary success-event logging. The order balanced each profile
across positions and predecessors over eight rounds.

Client p95 covers the 256 timed exchanges per proxy. Worker CPU includes
16 warmups. Subtract the plain router's p95 in the same round to score the
2 ms target. Subtract the ordinary decoder's p95 to isolate the build change.
The [sustained benchmark chapter](phase2-sustained-release.md) describes the
load and connection checks.

| Build | Median worker CPU per batch | Median added p95 over router | Rounds at or below +2 ms |
| --- | ---: | ---: | ---: |
| Plain router | 392.9 ms | Baseline | — |
| Retained filter | 457.4 ms | +4.21 ms | 2 of 8 |
| Same-source ordinary decoder | 454.2 ms | +3.13 ms | 4 of 8 |
| Same-source borrowed decoder | 464.5 ms | +6.06 ms | 2 of 8 |

![Added client p95 by round. Borrowed strings met the target in rounds five and eight. Only in round eight did they beat ordinary decoding.](assets/borrowed-strings.svg)

The median within-round difference between borrowed and ordinary decoding
was **+1.90 ms** at client p95. Worker CPU went down in four rounds and up
in four, with a median paired change of **+0.71 ms** per batch. These
differences pair the runs before taking the median.

All 8,192 timed exchanges passed byte checks at both ends. Including
warmups, each enforcing build emitted exactly 2,176 success records per
direction. All 13,056 records matched byte for byte and the router emitted
zero guest records. The stored aggregates contain timings, counters,
artifact digests and the synthetic test configuration.

The timed workload used the original unescaped 8 KiB body. The
[Wasm evaluation timings](#how-long-does-evaluation-take-inside-wasm)
cover all three fixtures.

### Reproduce the proxy trial

With Docker running, build the retained module and the two same-source
modules in separate directories from the repository root.

```sh
set -e
study="$PWD/tmp/borrowed-strings-replay"
mkdir -p "$study/retained/tmp" "$study/current/tmp"
git archive 557ae48 | tar -x -C "$study/retained"
git archive 12a6b0e | tar -x -C "$study/current"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
(cd "$study/current" && bash scripts/build-wasm.sh --wakeup && bash scripts/build-wasm.sh --borrowed-strings && bash scripts/build-wasm.sh --borrowed-strings-faults)
.tools/host-tests/bin/python "$study/current/scripts/test-policy-host.py" \
  --variant borrowed-strings --rollback-module "$study/retained/dist/veilguard-wakeup.wasm" \
  --image envoyproxy/envoy@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb
.tools/host-tests/bin/python "$study/current/scripts/benchmark-sustained-release.py" \
  --retained "$study/retained/dist/veilguard-wakeup.wasm" \
  --source-control "$study/current/dist/veilguard-wakeup.wasm" \
  --decoder-trial "$study/current/dist/veilguard-borrowed-strings.wasm" >"$study/results.json"
python3 "$study/current/scripts/summarize-rate-sweep.py" "$study/results.json"
```

To inspect the stored aggregates, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/borrowed-strings.json
```

## How long does evaluation take inside Wasm?

On the original 8 KiB body, borrowing reduced evaluation p95 by a median
**0.5 µs per direction** across six paired rounds. The native saving of
8,177 bytes per evaluation had only a small effect on this interval. In
the separate uninstrumented trial the borrowed build raised client p95
by a median 1.90 ms against the same-source control. Keep the ordinary
decoder as the default.

| 8 KiB fixture | Direction | Ordinary evaluation p95 | Borrowed evaluation p95 | Median paired change | Rounds lower / tied / higher |
| --- | --- | ---: | ---: | ---: | ---: |
| Original | Request | 15 µs | 14.5 µs | −0.5 µs | 3 / 3 / 0 |
| Original | Response | 15 µs | 14 µs | −0.5 µs | 3 / 2 / 1 |
| Escape in value | Request | 17.5 µs | 16 µs | −1.5 µs | 5 / 1 / 0 |
| Escape in value | Response | 17 µs | 16 µs | −1 µs | 4 / 1 / 1 |
| Escapes in keys | Request | 17 µs | 16 µs | −1 µs | 5 / 1 / 0 |
| Escapes in keys | Response | 17 µs | 15.5 µs | −2 µs | 5 / 1 / 0 |

The two p95 columns give the median of each build's six round p95s.
The change column takes the difference within each round first. Each
round uses the benchmark's existing p95 convention, rank 243 of 256
sorted samples. Fractional microseconds arise when taking medians.

![Per-round differences in evaluation p95 for requests and responses. Borrowing lowered response p95 in five rounds with escaped keys, compared with three rounds on the original body.](assets/decoder-timing.svg)

### Measurement boundary

The inspector reads the Envoy host clock immediately before calling
`Policy::evaluate` and again when it returns a successful edit. The
interval includes decoding, detector and selector checks, and building
and validating the output. The host buffer read precedes this interval.
Writing and verifying the edit, waiting for approval, and emitting the
decision event follow it. The clock reports elapsed time in whole
microseconds and includes any time the worker spent descheduled.

The two pinned Wasm builds used the same source, timing hook, wakeup
mechanism, policy and success-event formatter. Six rounds rotated the
three fixture pairs across positions, with each decoder running first in
three rounds per fixture. Each batch used a fresh proxy with two workers
sharing one CPU and four concurrent clients opening fresh mTLS connections.
The upstream checked the edited request and each client checked the edited
response. The runner verified every timing and success record per direction
and excluded the 16 warmups before summarizing the 256 measured exchanges.

The complete run checked 9,216 timed exchanges and retained 18,432
evaluation samples in aggregate, equally split across directions. Including
warmups, 19,584 timing records and 19,584 success events passed validation.
An earlier attempt stopped in round five when one batch returned 272
response success events and 271 response timing records. The cause of the
missing timing record is unknown. All reported measurements come from a
fresh six-round run with the same binaries and settings.

### Reproduce the evaluation timings

From the repository root with Docker running, build both timing modules in
a separate checkout of the experiment source.

```sh
set -e
study="$PWD/tmp/decoder-timing-replay"
mkdir -p "$study/source/tmp"
git archive 41ad495 | tar -x -C "$study/source"
(cd "$study/source" && bash scripts/build-wasm.sh --wakeup-timing && bash scripts/build-wasm.sh --borrowed-strings-timing)
.tools/host-tests/bin/python "$study/source/scripts/benchmark-decoder-timing.py" \
  --owned "$study/source/dist/veilguard-wakeup-timing.wasm" \
  --borrowed "$study/source/dist/veilguard-borrowed-strings-timing.wasm" >"$study/results.json"
.tools/host-tests/bin/python "$study/source/scripts/summarize-rate-sweep.py" "$study/results.json"
```

To summarize the stored per-round aggregates, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/decoder-timing.json
```
