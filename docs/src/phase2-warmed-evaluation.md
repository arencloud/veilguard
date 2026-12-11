# Does the evaluation gap persist after both proxies warm up?

Yes. On the synthetic 8 KiB body, full policy evaluation took a median
**13.375 µs more per request** and **13.0 µs more per response** than
looking up the prepared edit. Full evaluation had the higher corrected
median and p95 in all **32 matched windows** in both directions.

| Direction | Full policy, median / p95 | Fixed lookup, median / p95 | Paired full minus fixed, median / p95 |
| --- | ---: | ---: | ---: |
| Request | 20.875 / 30.5 µs | 6.375 / 8.0 µs | +13.375 / +21.75 µs |
| Response | 20.5 / 32.25 µs | 6.5 / 8.0 µs | +13.0 / +23.5 µs |

The paired column subtracts within each matched window before taking
medians. Fractional microseconds arise from aggregation.

## Which order mattered?

| Group of four rounds | Median request gap | Median response gap |
| --- | ---: | ---: |
| Full policy started and warmed first | +13.5 µs | +13.0 µs |
| Fixed lookup started and warmed first | +13.375 µs | +13.0 µs |
| Full policy received the first timed window | +9.0 µs | +8.75 µs |
| Fixed lookup received the first timed window | +16.5 µs | +16.25 µs |

The median gap differed by **7.5 µs in each direction** when grouped by
first timed window. Grouping the same rounds by startup order gave a
0.125 µs difference on requests and equal medians on responses. In the
earlier sequential run, full policy had a smaller median gap when it
ran first, too. That study included warmups in its summaries and started
a fresh proxy for each mode. [Sequential measurement](phase2-fixed-evaluation.md)

![Each startup and traffic order was repeated twice. All round differences are positive. Groups timing fixed lookup first generally have larger median and p95 gaps.](assets/warmed-evaluation.svg)

Each pair kept one traffic leader for all four matched positions, so
the first-window groups used different proxy instances. A follow-up
can let each mode lead twice on the **same warmed proxy pair**, balancing
the sequence across rounds. That will show whether the order difference
persists within a pair.

These guest intervals cover policy evaluation and fixture lookup. The
release criterion uses end-to-end client p95 against a plain router.
The reference remains **7 of 16 pairs within +2 ms**. The Phase 2 latency
gate stays open. [Release reference](phase2-release-windows.md)

## How the comparison worked

Each round started two fresh local Envoy proxies with the same diagnostic
Wasm digest and a shared upstream fixture. One evaluated the full policy.
The other accepted the exact 8 KiB fixture and returned its prepared
edit. Both held headers and verified the edited body. The preflight
checked incomplete requests, alternate bodies, failed replacement writes,
mixed filter modes and rejection of the laboratory schema by the
retained module. [Diagnostic design](phase2-fixed-evaluation.md#what-did-the-clock-enclose)

Both proxies were live before warmup. Each received 16 warmup exchanges
in startup order. Timed traffic then alternated between the two proxies,
four windows of 256 exchanges per proxy. Each block of four rounds used
all combinations of first proxy started and first proxy timed. The
second block ran the combinations in reverse order. Startup and warmup
order were linked throughout the study.

Each proxy ran two Envoy workers with a one-CPU quota, a 100 ms quota
period and a 128 MiB memory limit. Four clients used fresh HTTP/1.1
connections and full downstream mutual TLS 1.3 handshakes. The upstream
fixture and the client checked the edited bytes on every exchange.

## Which samples were scored?

The guest measured an empty clock interval immediately before each
operation. For each callback, we subtracted the empty interval and kept
the signed result. After warmup and each timed window, the collector
checked the cumulative counts, validated every decision event, and
verified that earlier timing records were still present in the same
order. It then summarized only the newly appended samples. Collection
ran between traffic windows, outside the measured guest operation.

For each proxy, window and direction, the record includes the median
and p95 of the empty interval, operation and corrected operation time.
P95 uses observation 243 of 256 sorted samples. Pair the two proxies'
first windows, then their second, third and fourth. Within each pair,
subtract fixed lookup from full evaluation. Take the median of those
four differences for each round, then the median across rounds. Windows
on the same proxy share workers and fixture. The order comparisons each
use four rounds.

The 16 proxies handled **16,640 exchanges**, including 256 warmups.
The 64 timed windows contributed **32,768 directional timing samples**.
The collector separately verified 512 warmup samples. The run validated
**33,280 redaction events** across both directions and confirmed one full
downstream handshake and one fresh upstream connection per exchange.

An initial attempt stopped in round six. A client failed to receive a
valid HTTP response, and the proxy logs for that round contained one
response-side timeout denial. The underlying timing cause is unknown.
The runner discarded the entire attempt. All reported measurements come
from a fresh run of the eight rounds with the same settings.

## Reproduce locally

Read the stored measurements with

```sh
python3 scripts/summarize-rate-sweep.py tests/host/warmed-evaluation.json
```

For a fresh run, start Docker and prepare the
[host-test Python environment](phase1.md#reproduce-locally). Run from
the repository root.

```sh
set -e
study="$PWD/tmp/warmed-evaluation-replay"
mkdir -p "$study/baseline" "$study/fault" "$study/runner"
git archive 8ba0af4 | tar -x -C "$study/baseline"
git archive bb54709 | tar -x -C "$study/fault"
git archive e7fd6f1 | tar -x -C "$study/runner"
(cd "$study/baseline" && bash scripts/build-wasm.sh --wakeup)
(cd "$study/fault" && bash scripts/build-wasm.sh --fixed-body-faults)
(cd "$study/runner" && bash scripts/build-wasm.sh --fixed-body-timing)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-fixed-evaluation.py" \
  --warmed --retained "$study/baseline/dist/veilguard-wakeup.wasm" \
  --fault "$study/fault/dist/veilguard-fixed-body-fault.wasm" \
  --control "$study/runner/dist/veilguard-fixed-body-timing.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
