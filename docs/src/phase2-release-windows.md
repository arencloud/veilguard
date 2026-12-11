# Does client p95 settle on a running proxy?

**The +2 ms added client p95 gate remains open.** In the first window,
7 of 16 matched VeilGuard/router pairs met the target. In the fourth
window, one pair did. Seven pairs changed verdict at least once. The
later measurements show what happened as traffic continued and carry
no weight in the release verdict.

| Consecutive window | Pair A median added p95 | A rounds within +2 ms | Pair B median added p95 | B rounds within +2 ms |
| --- | ---: | ---: | ---: | ---: |
| 1 · release reference | +2.32 ms | 4/8 | +3.66 ms | 3/8 |
| 2 | +7.46 ms | 1/8 | +7.04 ms | 3/8 |
| 3 | +8.89 ms | 0/8 | +7.54 ms | 1/8 |
| 4 | +8.58 ms | 0/8 | +10.01 ms | 1/8 |

![Matched added client p95 for each window in eight rounds. Pair B in round four was the only pair within target in all four windows.](assets/release-windows.svg)

## How much variation remains on the same proxy?

| Configuration | Median absolute gap between adjacent windows | Median four-window range per proxy | Median absolute first-window gap between fresh duplicates |
| --- | ---: | ---: | ---: |
| Plain router | 2.61 ms | 8.26 ms | 17.73 ms |
| Retained VeilGuard | 2.19 ms | 4.97 ms | 6.84 ms |

Both configurations varied less across adjacent windows than across fresh
duplicates in this run. Even within a running proxy, the typical p95 change
was as large as the release margin. These are descriptive comparisons.
Adjacent windows were also closer together in time.

Both configurations usually ended faster than they started. From the
first to the fourth window, router p95 fell on **14/16** proxies, with a
median change of **−3.88 ms**. VeilGuard p95 fell on **11/16**, with a
median change of **−2.69 ms**. A lower absolute filter p95 can therefore
coexist with a larger added p95 as its matched router gets faster.

**Next measurement.** Alternate 256-exchange windows between an already
warmed router and VeilGuard proxy. Reverse which serves first in matched
rounds, with only one receiving benchmark traffic at a time. This brings
the measurements closer together in time and tests whether the order of
the two runs influences the added p95. Preserve the existing release
reference for comparison.

## What stays alive between windows?

Each proxy serves 16 warmups followed by four groups of 256 timed
exchanges. The proxy, fixture, TLS client contexts and client thread pool
stay alive throughout. Each of four clients sends 64 requests in a window.
All four finish before the next window begins. There is no second warmup,
deliberate sleep, proxy restart or worker-counter read between windows.

Every exchange still uses fresh HTTP/1.1 connections and a full downstream
TLS 1.3 handshake with mutual authentication. The local Envoy proxy has
two workers, a 100 ms CPU quota per 100 ms period and 128 MiB of memory.
The clients send 8 KiB synthetic JSON. The fixture checks the forwarded
request and the client checks the response. Both retained runs use the
same digest-pinned, uninstrumented Wasm artifact.

Eight rounds each contain two fresh routers and two fresh VeilGuard
proxies. Each lane occupies every position once per block of four rounds.
The release comparison pairs A with A and B with B inside the same round.
The paired router and filter serve their traffic sequentially. Windows
are matched by position, so contemporaneous host load can still differ.

## What do the numbers measure?

Within each window, sort the 256 client latencies and take observation
243, using the existing release calculation. Subtract the matched router
p95 from the filter p95. Only window 1 supplies the release score. A
difference of +2.000 ms or less meets the target. Each later window uses
the same calculation for diagnosis.

For a given proxy, take the absolute change from window 1 to 2, from 2
to 3, and from 3 to 4. Each family contributes 48 such changes from 16
proxy runs. The fresh-proxy comparison uses the absolute gap between the
first windows of A and B in each of eight rounds. The four-window range
is the largest minus the smallest p95 on a single proxy. The table
reports the median of each of these three sets.

Worker CPU, run-queue wait and CPU throttling counters span the entire
1,040-exchange run. They cannot assign a cost to an individual window.
The release reference concerns client p95.

## What did we verify?

The retained module passed synthetic redaction, denial and final-byte
hold checks before scoring. The 32 proxies served 32,768 timed exchanges
and 512 warmups. Each proxy required 1,040 full downstream handshakes
and 1,040 fresh upstream and downstream connections. Each retained run
emitted exactly 1,040 successful request decisions and 1,040 successful
response decisions. The routers emitted zero VeilGuard events.

## Reproduce locally

Read the stored measurements with

```sh
python3 scripts/summarize-rate-sweep.py tests/host/release-windows.json
```

For a fresh run, start Docker and prepare the
[host-test Python environment](phase1.md#reproduce-locally). Run from the
repository root.

```sh
set -e
study="$PWD/tmp/release-windows-replay"
mkdir -p "$study/retained" "$study/runner"
git archive 557ae48 | tar -x -C "$study/retained"
git archive 7370778 | tar -x -C "$study/runner"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-sustained-release.py" \
  --four-windows --retained "$study/retained/dist/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
