# Does traffic order matter on the same warmed proxies?

Yes, on this synthetic 8 KiB fixture. When fixed lookup received the first
window of a matched position, the median time gap between full evaluation
and fixed lookup grew by **4.375 µs per request** and **4.875 µs per
response**. The median gap grew in **all eight rounds** in both
directions. Each comparison used the same two proxy instances.

| Direction and statistic | Median full-minus-fixed gap across all positions | Median increase in gap when fixed led | Rounds with a larger gap when fixed led |
| --- | ---: | ---: | ---: |
| Request median | 13.625 µs | +4.375 µs | 8/8 |
| Response median | 12.5 µs | +4.875 µs | 8/8 |
| Request p95 | 21.75 µs | +8.75 µs | 7/8 |
| Response p95 | 22.0 µs | +8.25 µs | 8/8 |

Full evaluation took longer than fixed lookup at both the median and
p95 in all 32 matched positions in each direction. The table gives the
median across eight round estimates. The earlier study found a 7.5 µs
difference for both request and response medians when the two orders ran
on different proxy pairs. The within-pair comparison reproduced the
direction with a smaller magnitude. [Earlier warmed comparison](phase2-warmed-evaluation.md)

![Round-by-round increase in the full-minus-fixed timing gap when fixed lookup led. All median observations are positive. One request p95 observation is slightly below zero.](assets/switch-leader-evaluation.svg)

These are clock-corrected intervals inside Wasm. The follow-up switched traffic
order between the uninstrumented retained filter and a plain router and
measured end-to-end client p95. [Client latency results](phase2-switch-leader-client.md)

The
existing release reference remains **7 of 16 pairs within +2 ms**.
The Phase 2 latency gate stays open. [Release reference](phase2-release-windows.md)

## How was traffic ordered?

Each round started one full-policy proxy and one fixed-lookup proxy.
They loaded the same diagnostic Wasm and shared an upstream fixture.
Both were live before either received its 16 warmup exchanges. A matched
position consisted of one 256-exchange window on each proxy.

| First timed proxy | Position 1 | Position 2 | Position 3 | Position 4 |
| --- | --- | --- | --- | --- |
| Full policy | Full → fixed | Fixed → full | Fixed → full | Full → fixed |
| Fixed lookup | Fixed → full | Full → fixed | Full → fixed | Fixed → full |

This gives each leader the same average position within a round. A change
of leader can give one proxy consecutive windows across a boundary.
The contrast therefore includes any effect of that recent traffic.
Each block of four rounds used all four combinations of startup order
and initial traffic order. The second block ran those combinations in
reverse order.

Four clients sent the same synthetic 8 KiB body on fresh HTTP/1.1
connections with full downstream mutual TLS 1.3 handshakes. Each Envoy
proxy had two workers, a one-CPU quota with a 100 ms period, and a
128 MiB memory limit. The upstream fixture checked the forwarded edit
and the client checked the returned edit. The preflight covered held
headers, alternate bodies, failed replacement writes, mixed filter modes
and rejection of the laboratory schema by the retained module.
[Diagnostic implementation](phase2-fixed-evaluation.md#what-did-the-clock-enclose)

## How was the order effect calculated?

For each request or response callback, subtract its own empty clock
interval from its operation interval. Keep the signed value. Summarize
each timed window by its median and p95 (observation 243 of 256). The
collector validates timing counts and redaction events at each boundary
and excludes the warmups from scoring.

1. For each of the four positions, subtract the fixed window's statistic
   from the full window's statistic, regardless of which ran first.
2. On the same two proxies, take the median of the two gaps where fixed
   led and the median of the two where full led.
3. Subtract the full-led median gap from the fixed-led median gap within
   that round. A positive value means the gap grew when fixed led.
4. Report the median of the eight round contrasts. Each round contributes
   equally.

The 16 scored proxies handled **16,640 exchanges**, including 256
warmups. The 64 timed windows yielded **32,768 directional timing
samples**. All **33,280 redaction events** and 512 warmup timing samples
were verified. The record contains aggregate measurements and relative
window offsets.

## Reproduce locally

Read the stored measurements with

```sh
python3 scripts/summarize-rate-sweep.py tests/host/switch-leader-evaluation.json
```

For a fresh run, start Docker and prepare the
[host-test Python environment](phase1.md#reproduce-locally). Run from
the repository root.

```sh
set -e
study="$PWD/tmp/switch-leader-evaluation-replay"
mkdir -p "$study/baseline" "$study/fault" "$study/runner"
git archive 8ba0af4 | tar -x -C "$study/baseline"
git archive bb54709 | tar -x -C "$study/fault"
git archive a9cd94d | tar -x -C "$study/runner"
(cd "$study/baseline" && bash scripts/build-wasm.sh --wakeup)
(cd "$study/fault" && bash scripts/build-wasm.sh --fixed-body-faults)
(cd "$study/runner" && bash scripts/build-wasm.sh --fixed-body-timing)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-fixed-evaluation.py" \
  --switch-leader --retained "$study/baseline/dist/veilguard-wakeup.wasm" \
  --fault "$study/fault/dist/veilguard-fixed-body-fault.wasm" \
  --control "$study/runner/dist/veilguard-fixed-body-timing.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
