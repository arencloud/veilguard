# How large is the traffic-order difference on two plain routers?

Reversing traffic order on two identically configured plain Envoy routers
shifted the signed client p95 gap by a median **+3.67 ms**. The shift was
positive in **all eight rounds**. The earlier VeilGuard comparison
measured **+2.42 ms** in the same direction. The control demonstrates
that the local setup can produce an order difference of that size with
plain routing alone.

| Separate benchmark sessions | Median signed gap across rounds | Median within-round change with A leading instead of B | Positive rounds |
| --- | ---: | ---: | ---: |
| A and B both plain routers | −0.09 ms | +3.67 ms | 8/8 |
| A plain router, B VeilGuard | +5.13 ms | +2.42 ms | 7/8 |

The signed gap is always B's p95 minus A's. Across the two-router
rounds, the median B-minus-A gap was **+1.30 ms** when A led and
**−1.26 ms** when B led. The +3.67 ms figure comes from subtracting
the two leader-specific gaps **within each round** before taking the
median. It also equals the median absolute order difference here, since
all eight changes had the same sign.

![Round-level changes in the signed p95 gap for two plain routers and the earlier VeilGuard comparison. All eight plain-router changes are positive, with their median above the VeilGuard session median.](assets/switch-leader-routers.svg)

Across 32 matched positions the median **absolute** gap between the
identical routers was **2.46 ms**. Nine signed gaps exceeded +2 ms
and ten fell below −2 ms. The signed round median near zero therefore
coexists with frequent threshold crossings in either direction.

The studies ran in separate sessions, so the contribution of enforcement
to the earlier order difference remains uncertain. The next comparison
will run both pairs in each round, counterbalance which pair runs first,
and compare the VeilGuard-minus-router gap with the B-minus-A control gap
at the same position and traffic order. The Phase 2 latency gate remains
open. Its release reference is **7 of 16** first-window enforcement pairs
within +2 ms. [VeilGuard order comparison](phase2-switch-leader-client.md) ·
[Release reference](phase2-release-windows.md)

## What did the control hold constant?

Each round started two instances of the same pinned Envoy image with a
plain HTTP router and the same upstream fixture. A and B label the two
instances. A occupies the plain-router position in the earlier enforcing
study and B occupies VeilGuard's position. The retained Wasm digest
identifies the separate preflight, which checked enforcement and held
headers. Both scored proxies ran the plain configuration.

Four clients sent an 8 KiB synthetic JSON body over fresh HTTP/1.1
connections with full downstream mutual TLS 1.3 handshakes. Each router
had two workers, a one-CPU quota with a 100 ms period, and a 128 MiB
memory limit. Both were live before warmup. The fixture checked the
original request and the client checked the original response on each
exchange.

## How was the order difference calculated?

Each router received 16 warmup exchanges in startup order. Each of four
matched positions then gave each router one 256-exchange window. For
example, when A led first the schedule followed this sequence.

| Position 1 | Position 2 | Position 3 | Position 4 |
| --- | --- | --- | --- |
| A → B | B → A | B → A | A → B |

The other sequence swapped A and B throughout. Startup order and the
initial traffic leader varied independently. All four combinations ran
once per four-round block, and the second block reversed their order.
Changing leaders across a boundary can give one proxy consecutive
windows, so the measured order difference includes recent traffic.

1. For each window, take observation 243 of 256 sorted end-to-end client
   latencies. Subtract A's p95 from B's in every matched position.
2. Within each round, summarize the two A-led gaps by their median and
   the two B-led gaps by theirs.
3. Subtract the B-led median from the A-led median on those same instances.
   A positive result means the B-minus-A gap grew when A led.
4. Take the median across the eight rounds. For the magnitude of the
   variation, take each round's absolute difference before the median.

Decision logs and proxy connection counts were verified after the timed
windows. The run covered **16,640 full handshakes**, including 256
warmups. The 64 timed windows contained **16,384 exchanges**, and
all 16 scored routers emitted **zero VeilGuard decision events**.
Only aggregate counters, per-window p95 and relative offsets enter the
stored measurement record.

## Reproduce locally

Read the two stored measurements with

```sh
python3 scripts/summarize-rate-sweep.py tests/host/switch-leader-routers.json
python3 scripts/summarize-rate-sweep.py tests/host/switch-leader-client.json
```

For a fresh control run, start Docker and prepare the
[host-test Python environment](phase1.md#reproduce-locally). Run from
the repository root.

```sh
set -e
study="$PWD/tmp/switch-leader-routers-replay"
mkdir -p "$study/retained" "$study/runner"
git archive 557ae48 | tar -x -C "$study/retained"
git archive ef2a44d | tar -x -C "$study/runner"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-alternating-windows.py" \
  --switch-leader --router-control --retained "$study/retained/dist/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
