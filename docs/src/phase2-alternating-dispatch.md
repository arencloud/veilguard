# What do two Wasm filters add before enforcement?

Two filters that immediately continued each callback added a median
**2.363 ms** to client p95 over a plain Envoy router. With those
minimal filters as the baseline, VeilGuard added a further **5.914 ms**
in a separate, directly measured comparison. Enforcement also consumed
more worker CPU in **all eight rounds**. The Phase 2 latency gate remains open.

| Direct comparison | Median paired p95 difference | Windows above +2 ms | Median extra worker CPU per 1,040 exchanges | Extra CPU per exchange | Rounds with higher CPU |
| --- | ---: | ---: | ---: | ---: | ---: |
| Minimal filters minus plain router | +2.363 ms | 17/32 | +133.65 ms | +128.5 µs | 5/8 |
| VeilGuard minus minimal filters | +5.914 ms | 27/32 | +425.43 ms | +409.1 µs | 8/8 |

![The median p95 difference was positive for both comparisons in every round. The minimal filters used less CPU than the router in three rounds. VeilGuard used more CPU than the minimal filters in all eight.](assets/alternating-dispatch.svg)

The cost of invoking two filters varied enough that the minimal pair
used less CPU than its router in three rounds. The more consistent CPU
increase came when both proxies already ran Wasm and one enforced
policy. That difference includes checking policy, holding headers,
editing and verifying bytes, emitting events, and the resulting change
in traffic and scheduling. The table keeps each comparison separate
because it used its own proxies and fixture.

An earlier six-round run with shorter batches also found higher CPU for
enforcement over the minimal pair, about 216 µs per exchange. Run length
and scheduling differ between the studies. The release reference remains
**7 of 16** matched VeilGuard–router pairs within +2 ms in the first
window. [Earlier minimal-filter study](phase2-dispatch.md) ·
[Release reference](phase2-release-windows.md)

The next experiment will use the existing fixed-body control to compare
full policy evaluation with a precomputed edit in the same Wasm binary
under this alternating schedule. Both modes hold headers, verify the edit
and emit decisions. That comparison can narrow how much of the observed
cost changes when the replacement bytes are already available.
[Fixed-body control design and checks](phase2-dispatch.md#what-remains-when-the-edit-is-known-in-advance)

## How did the controls work?

The plain router forwarded an 8 KiB synthetic JSON body. The minimal
configuration added two Rust Proxy-Wasm filters in VeilGuard's filter
positions. Each created a stream context and immediately continued every
request and response callback. Both configurations delivered the original
bytes. VeilGuard applied the retained policy, held headers pending a
decision and delivered the expected redacted bytes to the upstream and
the client. Every exchange checked both recipients.

A separate, instrumented build ran 272 exchanges before timing. Both
filter roles received 272 header callbacks and 272 final body callbacks
in each direction. The scored minimal build recorded only filter
activation. The runner verified both roles on each of its 16 proxies.
VeilGuard also passed its redaction, denial and final-byte hold preflights.

## How were latency and CPU measured?

Each of eight rounds ran two independent proxy pairs. Each pair shared
an upstream fixture. Both proxies were running before either received
traffic. Each proxy had two Envoy workers, a one-CPU quota with a
100 ms period and a 128 MiB memory limit. Four clients used fresh
HTTP/1.1 connections and full downstream mutual TLS 1.3 handshakes.

After 16 warmups per proxy, each pair alternated four windows of 256
exchanges per proxy. Each round used a different combination of pair
order, first proxy warmed, and first proxy timed. For each proxy's
first window, we compared its client p95 with its partner's first
window, and likewise for the next three. The table gives the median of
the 32 signed differences. The chart takes the median of the four
differences in each round. The windows within a round share processes.

Worker CPU is the sum of scheduler runtime on both worker threads from
before warmup until both proxies finished timing. It includes activity
while the partner was serving traffic. Each CPU difference compares one
pair over 1,040 exchanges per proxy. Dividing by 1,040 gives an average
increment per exchange. These counters do not resolve CPU per callback
or explain how much of a client's wall-clock latency was spent waiting.

All 32 proxies handled 1,040 fresh upstream and downstream connections
apiece, with **33,280** full downstream handshakes across the scored
runs. Each enforcing proxy recorded 1,040 success events per direction.
The routers and minimal filters emitted zero decision events. The record
contains aggregate measurements and synthetic traffic counts.

## Reproduce locally

Read the stored measurements with

```sh
python3 scripts/summarize-rate-sweep.py tests/host/alternating-dispatch.json
```

For a fresh run, start Docker and prepare the
[host-test Python environment](phase1.md#reproduce-locally). Run from
the repository root. The runner checks all three Wasm digests before
starting traffic.

```sh
set -e
study="$PWD/tmp/alternating-dispatch-replay"
mkdir -p "$study/retained" "$study/probe" "$study/runner"
git archive 557ae48 | tar -x -C "$study/retained"
git archive 02b4056 | tar -x -C "$study/probe"
git archive cd0ff1c | tar -x -C "$study/runner"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
(cd "$study/probe" && bash scripts/build-callback-probe.sh --dispatch)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-alternating-windows.py" \
  --retained "$study/retained/dist/veilguard-wakeup.wasm" \
  --dispatch-dir "$study/probe/target/callback-probe" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
