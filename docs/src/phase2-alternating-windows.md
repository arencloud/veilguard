# Does bringing the router and filter windows closer change the result?

Alternating traffic cut the median time between paired window midpoints
from **4.150 s to 1.073 s**. The measured effect of which proxy served
first was smaller under alternation. Added p95 fell in only **four of
eight** rounds relative to the grouped schedule. The shorter interval
makes alternation useful for diagnosis. **The +2 ms release gate remains
open.**

| Window | Grouped median added p95 | Grouped within +2 ms | Alternating median added p95 | Alternating within +2 ms |
| --- | ---: | ---: | ---: | ---: |
| 1 | +6.68 ms | 2/8 | +6.58 ms | 3/8 |
| 2 | +7.95 ms | 3/8 | +5.38 ms | 1/8 |
| 3 | +9.36 ms | 2/8 | +8.99 ms | 0/8 |
| 4 | +5.73 ms | 3/8 | +8.80 ms | 1/8 |

The median paired change from grouped to alternating was **−1.53 ms**.
The eight round differences ranged from **−13.38 to +18.56 ms**.
Alternation brought observations closer together in every round, while the
score moved in both directions.

![Alternating windows have closer midpoints in all eight rounds. In four rounds their median added p95 is lower, and in four it is higher.](assets/alternating-windows.svg)

## How much did the measurement leader matter?

| Schedule | Median round score, router first | Median round score, VeilGuard first | Matched VeilGuard-first minus router-first |
| --- | ---: | ---: | ---: |
| Grouped | +12.90 ms | +2.19 ms | −10.22 ms |
| Alternating | +7.82 ms | +7.84 ms | −0.48 ms |

The last column compares rounds with the same setup and schedule order
before taking the median. Four matched contrasts contribute to each
estimate. This is evidence of less order sensitivity in this local run.
The earlier release comparison used independently started proxy runs and
retains its first-window scores of 7/16 within target.
[First-window release reference](phase2-release-windows.md)

**Next measurement.** Run the same alternating 256-exchange schedule
with two plain routers and rotate which one leads. Their signed and
absolute p95 differences will show how much apparent overhead the
shorter pairing interval can produce with identical configurations.
The earlier router cross-check used 16-request blocks.
[Earlier router control](phase2-latency.md#how-much-do-two-identical-routers-differ)

## How did the schedules differ?

Each schedule started a fresh router and a fresh VeilGuard proxy in the
same loopback Docker lab. They shared one synthetic upstream fixture.
Both were live before either received its 16 warmups. Each proxy then
served four windows of 256 exchanges. Only one proxy received benchmark
traffic at any instant. Both kept their client TLS contexts, and four
client threads served both proxies throughout.

| Schedule | Execution order when the router leads |
| --- | --- |
| Grouped | R1, R2, R3, R4, V1, V2, V3, V4 |
| Alternating | R1, V1, R2, V2, R3, V3, R4, V4 |

R denotes the router and V denotes VeilGuard. The numeral is the window
position on that proxy. When VeilGuard led, the two names exchanged
places. Each of eight rounds exercised both schedules with the same
measurement leader and the same setup and warmup order. Across rounds,
each combination of schedule order, measurement leader and setup leader
occurred once. The second schedule in a round used a new proxy pair and
fixture. Twenty seconds separated rounds.

Each proxy had two Envoy workers, a 100 ms CPU quota per 100 ms period
and a 128 MiB memory limit. Four clients sent 8 KiB synthetic JSON over
fresh HTTP/1.1 connections using full downstream TLS 1.3 handshakes
with mutual authentication. The filter used the digest-pinned retained
Wasm from the release reference.

## How are windows paired?

Pair the first router window with the first filter window, then match the
remaining windows by position. In each window the client p95 is observation
243 of 256 sorted request latencies. Subtract the router p95 from the filter
p95. A difference of +2.000 ms or less meets the diagnostic target.

The client records monotonic start and end offsets from the end of warmup.
The distance between the two window midpoints measures how far apart the
paired observations actually occurred. The reporter rejects overlapping,
out-of-order and incomplete windows. For each round it also subtracts
the grouped score from the alternating score at each position, then takes
the median of those four differences. The reported schedule effect is the
median of the eight round differences.

To compare measurement leaders, take the median added p95 within each
four-window run. Match a filter-first round with a router-first round that
had the same setup leader and schedule order. Each schedule yields four
such contrasts. Host conditions can vary between rounds, and switching
proxies also changes how long each proxy sits idle between windows.

## What did we check?

Preflight checked redaction, denials, escaped input and the final-byte
hold. On all scored traffic the fixture verified the forwarded request
body and the client verified the response. Each of 32 proxies handled
16 warmups and 1,024 timed exchanges, making 33,280 full downstream
handshakes across 128 timed windows and their warmups. The connection
counters required a fresh connection per exchange on both sides.
Each retained proxy emitted 1,040 success events per direction. The
plain routers emitted zero VeilGuard events.

## Reproduce locally

Read the stored measurements with

```sh
python3 scripts/summarize-rate-sweep.py tests/host/alternating-windows.json
```

For a fresh run, start Docker and prepare the
[host-test Python environment](phase1.md#reproduce-locally). Run from the
repository root.

```sh
set -e
study="$PWD/tmp/alternating-windows-replay"
mkdir -p "$study/retained" "$study/runner"
git archive 557ae48 | tar -x -C "$study/retained"
git archive 6b79d80 | tar -x -C "$study/runner"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-alternating-windows.py" \
  --retained "$study/retained/dist/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
