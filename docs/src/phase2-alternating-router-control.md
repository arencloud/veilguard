# How often do identical routers cross the 2 ms margin?

Plain router B had a client p95 more than 2 ms above plain router A in
**5 of 32** paired windows. It was more than 2 ms below A in **11 of
32**. In the same session, VeilGuard exceeded its plain router by more
than 2 ms in **28 of 32** comparisons. **The Phase 2 release gate
remains open.**

| Signed client p95 difference | Median signed | Median absolute | Largest absolute | Above +2 ms | Below −2 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Router B minus router A | −0.638 ms | 2.004 ms | 31.933 ms | 5/32 | 11/32 |
| VeilGuard minus plain router | +7.589 ms | 7.589 ms | 25.091 ms | 28/32 | 2/32 |

Taking absolute values shows how far two measurements moved apart even
when their signed differences nearly cancel. Half of the plain-router
comparisons fell outside the ±2 ms band. The median time between paired
window midpoints was 0.932 s for the two routers and 1.034 s for the
enforcing pair.

![Signed p95 differences in eight rounds. The router control crosses the shaded band in both directions. Most enforcing observations are above its upper edge.](assets/alternating-router-control.svg)

After matching window positions and comparing the enforcing difference
with the signed router-control difference, the median contrast was positive
in **all eight rounds**. The median of those round contrasts was **+9.58 ms**.
The control shows why a single threshold crossing can occur on plain routers.
The repeated positive differences give a reason to investigate the cost of
the enforcing path.

The previous alternating study had **27/32** VeilGuard comparisons above
+2 ms. Both studies are diagnostic. The first-window release reference
remains **7/16** matched pairs within target.
[Previous alternating study](phase2-alternating-windows.md) ·
[Release reference](phase2-release-windows.md)

**Next measurement.** Compare the existing minimal Wasm callback pair
with the retained enforcing pair under the same alternating schedule.
Capture client p95 and worker CPU. This tests how much of the observed
difference remains when both configurations invoke two Wasm filters.
[Earlier minimal-filter comparison](phase2-dispatch.md)

## How did we keep the comparisons matched?

Each round used two independent proxy pairs. The control pair consisted
of plain routers A and B. They used the same Envoy image, an empty HTTP
filter list ahead of the router, the same request path and the same
synthetic body. The second pair consisted of a plain router and the
digest-pinned retained VeilGuard filter. Within each pair, the two
proxies shared one upstream fixture. Each proxy had two workers, a
100 ms CPU quota per 100 ms period and a 128 MiB memory limit.

Both proxies were live before warmup. Each received 16 warmups followed
by four windows of 256 exchanges. Four client threads sent fresh
HTTP/1.1 connections using full downstream TLS 1.3 handshakes with
mutual authentication. The active proxy processed its entire window
before the other received any benchmark traffic. The comparison order,
the lane that served the first timed window, and the lane started and
warmed first formed eight combinations. Each occurred once.

## What counts as crossing the margin?

For each window, take observation 243 of 256 sorted request latencies.
Pair the two proxies by window position. Always subtract router A from
router B in the control, even when B leads. For the enforcing pair,
subtract the plain router from VeilGuard. A signed difference above
+2.000 ms crosses the upper margin. A difference below −2.000 ms crosses
the lower margin. Values exactly on either boundary stay inside the band.

The median absolute difference describes the size of the spread even
when its direction changes. To compare the two pairs within a round,
subtract each control difference from its position-matched enforcing
difference and take the median across those four windows. Eight such
rounds contribute to the reported paired result. Windows on the same
proxy share both a process and a fixture.

## What did we verify?

The retained module passed synthetic redaction, denial and final-byte hold
checks before the run. The client and fixture verified response and
forwarded request bytes on every exchange. All 32 proxies handled 1,040
full downstream handshakes and 1,040 fresh upstream and downstream
connections apiece. Each of the 24 plain routers emitted zero VeilGuard
events. Each of the eight enforcing proxies emitted 1,040 success events
in each direction. The record contains aggregate counters, per-window
p95, and monotonic offsets relative to warmup.

## Reproduce locally

Read the stored measurements with

```sh
python3 scripts/summarize-rate-sweep.py tests/host/alternating-router-control.json
```

For a fresh run, start Docker and prepare the
[host-test Python environment](phase1.md#reproduce-locally). Run from the
repository root.

```sh
set -e
study="$PWD/tmp/alternating-router-control-replay"
mkdir -p "$study/retained" "$study/runner"
git archive 557ae48 | tar -x -C "$study/retained"
git archive 40aef54 | tar -x -C "$study/runner"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-alternating-windows.py" \
  --router-control --retained "$study/retained/dist/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
