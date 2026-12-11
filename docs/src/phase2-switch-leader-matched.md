# Does traffic order explain VeilGuard’s added latency?

In this local benchmark VeilGuard added a median **8.44 ms** to client
p95 over a plain Envoy router. After subtracting the gap between two
plain routers measured at the same window position and traffic order,
the median gap was **+8.70 ms**. It was positive in **all eight rounds**.
Changing which proxy received traffic first had a much less consistent
effect on that difference.

| Same-session comparison | Median p95 gap across rounds | Median change in gap when the baseline router led | Rounds with a positive change |
| --- | ---: | ---: | ---: |
| Plain router B minus plain router A | −0.94 ms | +2.56 ms | 6/8 |
| VeilGuard minus its plain router | +8.44 ms | +1.79 ms | 5/8 |
| Enforcing gap minus plain-router gap, matched at each position | +8.70 ms | −0.48 ms | 4/8 |

The four rounds that ran the plain pair first had a median matched gap
of **+9.08 ms**. The four that ran the enforcing pair first had a median
of **+8.31 ms**. Both groups showed added latency. Each group is small,
and the two pairs ran at different times within their round.

![Left panel shows a positive matched p95 gap in all eight rounds. Right panel shows that changing the traffic leader increased the matched gap in four rounds and reduced it in four.](assets/switch-leader-matched.svg)

## Where does the release gate stand?

Six of 32 direct VeilGuard comparisons met the **+2 ms** target. By
window position, the counts were **1/8, 2/8, 2/8 and 1/8**. The existing
release reference uses a different schedule and stands at **7/16**
first-window pairs within target. The Phase 2 latency gate remains open.
[Release reference](phase2-release-windows.md)

The next measurement will record time that runnable Envoy workers spend
waiting for a CPU and time that the proxy spends throttled by its CPU
quota. Reading counters at window boundaries will let us check whether
either quantity rises with the matched p95 gap at the same position.
Earlier whole-round measurements found that both increased under
enforcement. [Earlier scheduler measurements](phase2-worker-cpu.md#does-worker-runnable-wait-track-added-p95)

## How did the pairs share a session?

Every round ran both comparisons in sequence. One pair contained two
plain routers, A and B. The other contained a plain router and the
digest-pinned retained VeilGuard filters. Each pair used fresh proxy
instances and its own local upstream fixture. The second pair began
after the first completed. This matches the session and schedule while
leaving some time between observations.

The plain pair ran first in odd-numbered rounds, and the enforcing
pair ran first in even-numbered rounds. A and the enforcing pair's
plain router had corresponding roles in the schedule. B corresponded
to VeilGuard. Both pairs used the same relative startup and initial
traffic order within each round. Each of the eight combinations of
pair order, startup order and initial traffic order occurred once.

Both proxies were live before warmup. Each received 16 warmups followed
by four timed windows of 256 exchanges. The proxy leading the first
matched position led again in the fourth. Its partner led in the second
and third positions. Each exchange used a fresh downstream HTTP/1.1
connection with a full mutual TLS 1.3 handshake, and a fresh upstream
connection. Four clients drove each active proxy. Each proxy ran two
Envoy workers with a one-CPU quota, 100 ms quota period and 128 MiB
memory limit.

The 8 KiB synthetic fixture verified the forwarded request and each
client checked its response. The three plain routers per round forwarded
the original bytes. VeilGuard delivered the expected edit in each
direction. A preflight verified redaction, denial and final-byte holds.
Across all eight rounds the run checked **33,280 full handshakes**,
including 512 warmups, **32,768 timed exchanges**, and **16,640
redaction events**. The 24 plain routers emitted zero VeilGuard events.
Verification of events and proxy counters took place after timing.

## How were the two differences calculated?

For each proxy window, client p95 is observation 243 of 256 sorted
end-to-end latencies. The calculations use milliseconds.

1. At each position, compute VeilGuard minus its plain router and B
   minus A. Subtract the second signed gap from the first. Both
   measurements have the same relative leader and window position.
2. Take the median of those four matched differences in each round,
   then the median across the eight rounds. This estimates the gap
   remaining after accounting for the matched plain-router comparison.
3. For the order analysis, take the two matched differences where the
   baseline router led and the two where its partner led. Within each
   round, subtract the latter median from the former. Summarize these
   eight contrasts by their median. A positive contrast means the
   baseline-led increase was larger in the enforcing pair.

The +2 ms counts use the direct VeilGuard-minus-router gap at each
position. The control-adjusted differences serve as diagnostics. Windows
on the same pair share proxy processes and are grouped by round.

## Reproduce locally

Read the stored measurements with

```sh
python3 scripts/summarize-rate-sweep.py tests/host/switch-leader-matched.json
```

For a fresh run, start Docker and prepare the
[host-test Python environment](phase1.md#reproduce-locally). Run from
the repository root.

```sh
set -e
study="$PWD/tmp/switch-leader-matched-replay"
mkdir -p "$study/retained" "$study/runner"
git archive 557ae48 | tar -x -C "$study/retained"
git archive b80b107 | tar -x -C "$study/runner"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-alternating-windows.py" \
  --matched-switch --retained "$study/retained/dist/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
