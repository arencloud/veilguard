# Does the 128-byte peak repeat?

**Both 128-byte controls took longer to read the map than the 16- and
1,024-byte cases in only one of eight rounds.** Even with identical inputs,
the controls differed by a median absolute **5.827 µs per snapshot**. The
largest gap was **48.838 µs**. These results give little support for tuning
admission around a 128-byte threshold.

| Bytes per value | Map read (µs/snapshot) | Both scans (µs/snapshot) | Worker CPU (ms/batch) | Run-queue wait (ms/batch) |
| --- | ---: | ---: | ---: | ---: |
| 16 | 9.604 | 1.733 | 1,320.712 | 296.649 |
| 128, control A | 10.714 | 1.736 | 1,477.711 | 253.372 |
| 128, control B | 9.555 | 1.527 | 1,368.736 | 238.207 |
| 1,024 | 13.296 | 1.781 | 1,480.856 | 229.505 |

Each table entry is a median across eight proxy runs. Taking the difference
between A and B inside each round gives a median absolute separation of
**526.938 ms** of worker CPU and **84.056 ms** of runnable wait per batch.
The control with slower SDK reads also used more CPU in **8/8 rounds** and
spent longer waiting for a CPU in **7/8**. Those counters cover both Envoy
workers for the whole batch. They establish that the runs differed beyond
the SDK read, but cannot identify which operation caused the difference.

![Control B minus control A in each round. The map-read and worker CPU differences share a sign in all eight rounds. Run-queue wait differs in sign in round eight.](assets/request-value-controls.svg)

**Next release measurement.** Return to the uninstrumented one-CPU profile.
Run two plain-router controls and two retained VeilGuard controls in each
balanced round and record client p95, worker CPU and run-queue wait. The
earlier repeatability study used one shared router baseline per round.
Repeating the router will measure how much that baseline itself moves.
The **+2 ms added client p95 gate** remains open.
[Earlier release repeatability study](phase2-repeatability.md)

## What makes A and B comparable?

The control labels exist only in the benchmark record. Each control started
a fresh proxy with the same Wasm binary, Envoy image, policy, eight header
names and 128-byte synthetic values. The short and long cases used 16 and
1,024 bytes per value. The fixture accepted a scored exchange only if it
received the eight expected values exactly once and the edited request body.
The client checked the edited response.

Each round included all four cases. In each block of four rounds, every
case occupied every position once and followed every other case once.
The second block repeated the rotations in reverse round order. Each proxy
used two workers, one CPU with a 100 ms quota period, a 128 MiB memory
limit, four clients, fresh HTTP/1.1 connections and full downstream TLS 1.3
mutual authentication.

All 32 proxies served 16 warmups followed by 256 timed exchanges. The
guest and worker counters cover both groups. That gives 8,704 exchanges
and 17,408 map reads across the two roles. Every run required 272 success
events in each direction and 544 request maps with 16–17 fields. Preflight
checked the edited response and precedence of scope and content-type
denials at each value length, plus a separate final-byte hold.

## How should I read the worker counters?

For each proxy, the runner reads Linux `schedstat` for both Envoy workers
before the warmups and after the batch. It verifies that the same workers
were present at both boundaries. Runtime measures time executing on a CPU.
Run-queue wait measures time runnable while waiting for a CPU. The record
sums the deltas over both workers and includes their timeslice count.

For the SDK read, subtract the total matched empty-clock intervals from
the total read time and divide by 544. The two Rust scans have their own
matched clocks. The gap between controls is calculated within each round
before taking an absolute value or comparing signs. Worker counters cover
the whole batch, including TLS, Envoy and body processing. They cannot
attribute a scheduling delay to an individual SDK read.

## Reproduce locally

To inspect the stored result, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/request-value-controls.json
```

For a fresh run, start Docker and prepare the
[host-test Python environment](phase1.md#reproduce-locally). Run from the
repository root.

```sh
set -e
study="$PWD/tmp/request-value-controls-replay"
mkdir -p "$study/runner"
git archive 76a1eab | tar -x -C "$study/runner"
(cd "$study/runner" && bash scripts/build-wasm.sh --request-map-timing)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-header-timing.py" \
  --request-map "$study/runner/dist/veilguard-request-map-timing.wasm" \
  --repeat-128 >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
