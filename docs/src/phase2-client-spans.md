# Where do slow clients wait for response headers?

**At the 100 ms CPU quota period, slow clients waited 11.80 ms on average
for VeilGuard response headers and 7.98 ms for router response headers.**
On those same exchanges, Envoy took 5.61 ms and 2.24 ms respectively from
receiving the first request byte to sending the first response byte.
VeilGuard's Envoy interval was longer in all eight rounds.

![Client header waits and Envoy intervals on the slowest exchanges. At 100 ms, the largest Envoy interval for both proxies was from the first request byte sent upstream to the first response byte received.](assets/client-spans.svg)

## Which interval grew?

Each mean below covers 104 exchanges per profile, the longest 13 by total
client time in each of eight rounds. The paired column compares group
means within each round before taking the median. It answers whether an
increase persisted across rounds with different overall latency.

| Slowest clients at 100 ms | Router mean | VeilGuard mean | Median paired difference | Rounds higher with VeilGuard |
| --- | ---: | ---: | ---: | ---: |
| Client wait for headers | 7.983 ms | 11.800 ms | +5.464 ms | 7/8 |
| Envoy before forwarding the request | 0.812 ms | 1.753 ms | +0.985 ms | 7/8 |
| First request byte sent upstream to first response byte received | 1.415 ms | 3.077 ms | +1.80 ms | 6/8 |
| First upstream response byte to first downstream byte | 0.015 ms | 0.779 ms | +0.265 ms | 8/8 |
| Envoy total through first downstream byte | 2.243 ms | 5.610 ms | +3.204 ms | 8/8 |

The largest paired increase was **1.80 ms in the upstream interval**.
The increase in response forwarding was smaller and appeared in every
round. Of VeilGuard's 0.779 ms mean response-forwarding time, 0.388 ms
elapsed during upstream response receipt and 0.390 ms after the final
byte. Rounded components can differ slightly from their displayed total.

Among the other 1,944 exchanges per profile at 100 ms, the upstream
interval averaged 0.625 ms with VeilGuard and 0.611 ms on the router.
At the shorter 10 ms quota period, even the slow group showed a smaller
upstream difference, averaging 1.297 ms and 1.235 ms respectively.

## Did the ordinary client meet the release target?

| Original-client score and observation controls | 100 ms period | 10 ms period |
| --- | ---: | ---: |
| Median added client p95, retained filter minus router | +7.49 ms | +0.30 ms |
| Rounds within +2 ms | 1 of 8 | 8 of 8 |
| Median router p95 change with observation enabled | −0.83 ms | +0.13 ms |
| Median VeilGuard p95 change with observation enabled | +0.91 ms | +0.69 ms |

**The 100 ms release gate remains open.** Observation shifted p95 in
opposite directions for the two profiles at that period. The instrumented
cohort means locate a delay worth investigating. The ordinary client's
p95 difference is a separate measurement.

All 16,384 timed exchanges passed request and response byte checks.
The runner matched all 8,192 observed exchanges to exactly one Envoy
record. Before timing, VeilGuard blocked the synthetic forbidden request
before it reached the upstream and held response headers while the fixture
withheld the final body byte at both quota periods.

The follow-up split the upstream interval at the last request byte sent
and timed the fixture on the same exchanges.
[Upstream send and fixture handling](#what-happens-after-envoy-sends-the-request)

## How the two clocks line up

A client starts its header timer when its HTTP request call returns and
stops it when it has parsed the response headers. On the same exchange,
Envoy records three consecutive intervals.

| Envoy interval | Start | End |
| --- | --- | --- |
| Before forwarding | First downstream request byte received | First request byte sent upstream |
| To first upstream byte | First request byte sent upstream | First upstream response byte received |
| Response forwarding | First upstream response byte received | First response byte sent downstream |

The middle interval includes the rest of the request transfer and the
fixture's work. The response interval can include receiving the body,
editing it, waiting for approval and sending headers. A second upstream
timestamp, at the last response byte, splits that interval into time
during and after body receipt.

The clocks need no synchronization. The client can finish writing after
Envoy starts receiving the request, and the client finishes parsing after
Envoy starts sending the response. Subtracting the Envoy total from the
client wait therefore cannot isolate network transit or parsing.

Eight rounds use two Envoy workers sharing one CPU, four concurrent
clients, fresh mTLS and 8 KiB JSON. Each round measures the router and
the retained filter at both CPU quota periods, once with the original
client and once with observation enabled. The order balances each
condition's position and immediate predecessor. The original clients
supply the release score. Their paired controls estimate the combined
p95 shift from client timing, the synthetic request field and access logging.

Only the observed client adds a request field containing a number from 0
through 255, reused in each batch. Envoy writes that number and six integer
durations to a local lab file. Log order can differ from request order.
The runner checks for every number exactly once, validates the 16 untagged
warmups separately and deletes the copied file after aggregation. Each
batch contributes the 13 longest **whole-client** exchanges and 243 others.
The book and JSON report contain cohort counts, summed timings and proxy
statistics. The response carries the normal application headers.

## Reproduce locally

To inspect the checked-in measurements, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/client-spans.json
```

For a fresh run, use Docker and the [host-test Python environment](phase1.md#reproduce-locally).
From the repository root, run

```sh
set -e
study="$PWD/tmp/client-spans-replay"
mkdir -p "$study/retained/tmp" "$study/runner/tmp"
git archive 557ae48 | tar -x -C "$study/retained"
git archive 8b56de5 | tar -x -C "$study/runner"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-client-queue.py" \
  --envoy-spans --retained "$study/retained/dist/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```

## What happens after Envoy sends the request?

At the 100 ms quota period, Envoy waited a mean **2.462 ms** from sending
the last upstream request byte to receiving the first response byte on
slow VeilGuard exchanges. The router averaged **1.201 ms**. On the same
exchanges, the fixture's handler averaged **0.062 ms** with VeilGuard and
**0.168 ms** on the router.

| Slowest clients at 100 ms | Router mean | VeilGuard mean | Median paired difference | Rounds higher with VeilGuard |
| --- | ---: | ---: | ---: | ---: |
| Envoy sends upstream request | 0.0337 ms | 0.0015 ms | −0.0006 ms | 4/8 |
| Envoy waits for first upstream response byte after sending | 1.2014 ms | 2.4620 ms | +1.4108 ms | 5/8 |
| Fixture handles request and prepares headers | 0.1681 ms | 0.0620 ms | −0.0101 ms | 2/8 |
| Client waits for parsed response headers | 6.1893 ms | 10.9691 ms | +5.5763 ms | 7/8 |

Each mean covers the 104 slowest whole-client exchanges per profile
across eight rounds. On the other 1,944 exchanges per profile, the
post-send wait averaged 0.636 ms with VeilGuard and 0.629 ms on the
router. At the 10 ms quota period, the median paired increase in the
slow group's post-send wait was 0.606 ms, with a higher VeilGuard mean
in six rounds.

![Within-round differences for three durations at each CPU quota period. The post-send wait varies most, including both positive and negative rounds.](assets/fixture-handling.svg)

### What the fixture timer covers

Envoy splits its upstream interval at the last request byte sent
(`US_TX_END`). Each stream's send time and subsequent wait sum to its
upstream total within one microsecond of rounding. Independently, the
fixture starts a monotonic timer after parsing the headers and selecting
the synthetic slot. It stops just before flushing its prepared response
headers. This covers generating the expected bytes, reading and checking
the body, and preparing the response headers.

The fixture can start reading while Envoy is still sending. Connection
acceptance, thread startup, header parsing, response transmission and
Envoy worker scheduling fall outside the fixture timer. Subtracting the
handler duration from the post-send wait cannot assign time to any one
of those activities. The next controlled comparison will test whether
starting a fixture thread per fresh upstream connection contributes to
the wait by repeating the workload with prestarted workers.

### Release score and measurement controls

| Original client and observation controls | 100 ms quota period | 10 ms quota period |
| --- | ---: | ---: |
| Median added client p95, retained filter minus router | +5.34 ms | +1.20 ms |
| Rounds within +2 ms | 2/8 | 7/8 |
| Median router p95 change with observation enabled | −0.58 ms | +0.67 ms |
| Median VeilGuard p95 change with observation enabled | −0.05 ms | −0.15 ms |

**The 100 ms performance gate remains open.** All 16,384 timed exchanges
passed byte checks at both ends. The preflight verified request denial
and the final-response-byte hold at both quota periods. Each original
client used the ordinary request and proxy configuration. The shared
test fixture checked for the optional timing field and took clock
readings only for tagged requests.

Each of the 8,192 observed exchanges supplied one client sample, one
Envoy record and one fixture duration. The fixture kept a fixed array of
256 durations in memory and cleared it between observed batches. The
runner rejected missing or repeated slots and excluded the 16 warmups
per proxy. A separate local control request collected the durations
after measurement. Timing data stayed out of application responses.

### Reproduce the upstream split

To inspect the stored aggregates, run

```sh
python3 scripts/summarize-rate-sweep.py tests/host/fixture-handling.json
```

For a fresh local Docker run from the repository root, use

```sh
set -e
study="$PWD/tmp/fixture-handling-replay"
mkdir -p "$study/retained/tmp" "$study/runner/tmp"
git archive 557ae48 | tar -x -C "$study/retained"
git archive 509e934 | tar -x -C "$study/runner"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-client-queue.py" \
  --fixture-handling --retained "$study/retained/dist/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
