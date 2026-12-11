# Does traffic order change end-to-end client p95?

On the synthetic 8 KiB fixture, VeilGuard added a median **5.13 ms** to
client p95 over a plain router. **Eight of 32 matched positions** met the
+2 ms target. When the router took the first window at a matched position,
the gap was larger in seven of eight rounds. The median within-round
increase was **2.42 ms**.

| First window in the matched position | Median added client p95 | Positions within +2 ms |
| --- | ---: | ---: |
| Plain router | +6.06 ms | 2/16 |
| VeilGuard | +4.15 ms | 6/16 |

Both orders ran on the same pair of warmed proxies each round. The
2.42 ms figure compares the orders within each round before taking the
median. The two values in the table summarize each order independently.

![Added client p95 for both traffic orders in eight rounds. The router-led gap is higher in seven rounds. Round four has the widest separation.](assets/switch-leader-client.svg)

Round four had the largest change between orders, +18.69 ms. In its
last position, VeilGuard's client p95 was 36.552 ms and the router's was
58.232 ms. This gives a negative added p95 for that position. The
aggregate measurements establish which proxy was slower in that window,
but cannot identify the cause.

The target was met in **3/8** first positions, **3/8** second positions,
and **1/8** in each of the last two positions. These four windows share
proxies within a round. The separately scheduled release reference
remains **7/16** first-window pairs within +2 ms. **The Phase 2 latency
gate stays open.** [Release reference](phase2-release-windows.md)

The next control will replace the enforcing proxy with a second identical
plain router and repeat the same within-pair order switch. It will
measure how large a leader-dependent gap appears with identical
configurations. The earlier plain-router study kept one leader
throughout each round. [Earlier plain-router control](phase2-alternating-router-control.md)

## What did the client measure?

Each synthetic request carried 8 KiB of JSON. The plain router passed the
original request and response. The retained VeilGuard filters removed
the protected field in both directions. The upstream fixture checked the
forwarded request bytes and the client checked the returned response.
The retained artifact passed its redaction, denial and final-byte hold
preflights before timing.

Four clients opened a fresh HTTP/1.1 connection per exchange with a full
downstream mutual TLS 1.3 handshake. The client timed the call through
reading the response and closing the connection. Each proxy had two
Envoy workers, a one-CPU quota with a 100 ms period, and a 128 MiB memory
limit. The proxy pair shared one upstream fixture per round. Each proxy
also opened a fresh upstream connection per exchange.

## How did the order switch?

Both proxies were running before each received 16 warmup exchanges.
Warmup followed startup order. Each matched position then gave each
proxy one window of 256 exchanges. The initial leader served the first
window of positions 1 and 4, and the other proxy led positions 2 and 3.
The table shows the sequence when the router led first.

| Position 1 | Position 2 | Position 3 | Position 4 |
| --- | --- | --- | --- |
| Router → VeilGuard | VeilGuard → router | VeilGuard → router | Router → VeilGuard |

The opposite initial order exchanged the proxy names throughout.
Each four-round block used all four combinations of startup order and
initial traffic order. The second block reversed the sequence of those
combinations. A proxy sometimes received consecutive windows across a
position boundary, so the order comparison also reflects recent traffic.

For each window, client p95 is observation 243 of 256 sorted end-to-end
latencies. Subtract the router's p95 from VeilGuard's at each matched
position. Within each round, take the median of the two router-led gaps
and the median of the two VeilGuard-led gaps. Subtract the latter from
the former, then take the median of the eight signed differences.
A positive difference means that added latency was higher when the
router led. Individual windows at exactly +2 ms count as within target.

The completed run checked **16,640 full handshakes**, including 256
warmups. The 64 timed windows comprised **16,384 exchanges**. The eight
enforcing proxies emitted 8,320 redaction events in each direction and
the plain routers emitted zero. Decision records and connection counters
were checked after timing. The stored data contain aggregate client p95,
counters and relative window offsets.

## Reproduce locally

Read the stored measurements with

```sh
python3 scripts/summarize-rate-sweep.py tests/host/switch-leader-client.json
```

For a fresh run, start Docker and prepare the
[host-test Python environment](phase1.md#reproduce-locally). Run from
the repository root.

```sh
set -e
study="$PWD/tmp/switch-leader-client-replay"
mkdir -p "$study/retained" "$study/runner"
git archive 557ae48 | tar -x -C "$study/retained"
git archive e2c5140 | tar -x -C "$study/runner"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-alternating-windows.py" \
  --switch-leader --retained "$study/retained/dist/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
