# How repeatable is the latency gate on an arm64 Linux runner?

**The four-vCPU Linux VM did not resolve differences as small as the +2 ms
release margin reliably.** The median absolute p95 gap between two copies of the
retained filter was **18.61 ms**, close to the earlier duplicate-control
session’s 18.99 ms. Only one of the eight filter pairs on this VM finished
within 2 ms of each other.

| Pair of identical configurations | Earlier median gap | 4-vCPU VM median gap | Largest 4-vCPU VM gap | 4-vCPU VM pairs within 2 ms |
| --- | ---: | ---: | ---: | ---: |
| Plain routers | 9.68 ms | 10.46 ms | 15.94 ms | 3 / 8 |
| Retained filters | 18.99 ms | 18.61 ms | 82.02 ms | 1 / 8 |

The within-round gap above measures repeatability. To score enforcement,
compare each filter with its assigned plain router in the same round. Filter
A met +2 ms in **5/8** rounds (median +0.95 ms). Filter B met it in **4/8**
(median +2.70 ms). Substituting the other same-round router changed **3 of
16** verdicts. The Phase 2 latency gate remains open.

The guest averaged **99.90–99.94% idle** during the pre-round pauses.
In the round with the 82.02 ms filter gap, the slower copy also accumulated
1,922 ms more Envoy worker CPU and 747 ms more runnable wait over its batch.
Those totals include warmups and cannot establish the cause of an individual
slow exchange. All 8,192 timed exchanges, 8,704 full handshakes including
warmups, and 8,704 expected redaction events passed verification.

## What happened on the two-vCPU VMware guest?

**The retained-filter gap narrowed to 10.14 ms.** Three of eight identical
filter pairs finished within 2 ms of each other. The duplicate routers had a
median gap of 3.81 ms. Their largest gap, 91.11 ms, occurred in the first
round. All eight rounds count toward the result.

| VMware comparison | Median p95 difference | Rounds meeting the 2 ms criterion |
| --- | ---: | ---: |
| Two identical plain routers, absolute gap | 3.81 ms | 3 / 8 |
| Two identical retained filters, absolute gap | 10.14 ms | 3 / 8 |
| Filter A minus its assigned router | +1.18 ms | 4 / 8 |
| Filter B minus its assigned router | +1.43 ms | 5 / 8 |

Both matched medians fell below +2 ms, yet only **9 of 16** individual
filter/router comparisons passed. Switching only the router changed four
verdicts. The retained build stays in place and the latency gate remains open.
The fixture and clients verified 8,192 timed exchanges, 8,704 full handshakes
including warmups, and 8,704 redaction events.

CPU idle time over the guest’s pre-round pauses ranged from **56.51% to
98.65%**, with a median of **91.13%**. The fifth round had the lowest idle
percentage. The last three pauses were at least 98.50% idle, and their
identical-filter gaps were 0.65, 19.56 and 0.58 ms. To see which work
varied while requests were in flight, we repeated the eight rounds with
guest and worker CPU counters around each scored window.
[Scored-window results](#how-did-cpu-vary-between-identical-proxies)

![Absolute client p95 differences between identical routers and between identical retained filters for eight rounds on Docker Desktop, the four-vCPU Linux VM and the two-vCPU VMware guest. The dashed line marks 2 ms.](assets/linux-release-controls.svg)

The second Linux session used a Fedora 40 arm64 guest with two vCPUs,
Python 3.12.6 and Moby Engine 24.0.5. The client, fixture and proxy ran
inside the guest. Differences between sessions include the hypervisor, CPU
allocation, operating system and engine version. This comparison cannot
isolate the effect of any one of them.

## What moved into Linux?

The earlier duplicate-control study used a macOS client and a Docker Desktop
engine. For the four-vCPU repeat the client, Docker Engine, fixture and Envoy all ran
in one fresh Ubuntu 24.04 arm64 VM. The VM used four virtual CPUs, 6 GiB of
memory and Apple hardware virtualization on the developer Mac. The
runner verified that the Docker fixture and client shared a kernel. The engine
had zero running containers before setup. Synthetic traffic used Linux
loopback and the guest’s Docker network. [Lima VM drivers](https://lima-vm.io/docs/config/vmtype/)

Each of eight rounds ran two fresh plain routers and two fresh copies of the
same retained filter. The pinned Envoy image, filter digest, one-CPU quota,
two workers, 128 MiB proxy memory limit, four clients, 8 KiB request body,
full mutual TLS handshakes, warmups and run order matched the earlier
duplicate-control study. The scored window contained 256 exchanges. Both
ends checked the bytes. [Original protocol](phase2-release-controls.md#how-did-we-measure-the-release-gate)

The runner read the aggregate Linux CPU counters at both ends of each existing
20-second pre-round pause. Idle percentage is the change in idle ticks divided
by the change in all CPU ticks, counting guest time once. I/O wait is counted
separately from idle. These observations describe the guest during the pauses.
Physical-host scheduling and activity during the timed windows were outside
this measurement.

## Which CPU time belongs to the scored window?

Pass `--window-cpu` to the Linux duplicate-control benchmark to collect two
snapshots around each 256-exchange window. Collection starts after all 16
warmups and finishes before event verification. The existing batch counters
still include warmups. The sampler reads the local Linux kernel directly and
keeps handles to the same two Envoy worker threads across each window.

| Report field | How to read one proxy’s window |
| --- | --- |
| `guest_busy_percent` | Share of aggregate vCPU time spent executing user, nice, kernel, IRQ and softirq work. Idle, I/O wait and steal time contribute only to the denominator. |
| `guest_busy_ms` | Busy ticks across all vCPUs converted to milliseconds with the guest’s recorded clock tick rate. |
| `workers_ms` | Sum of the two Envoy workers’ scheduler runtime deltas in milliseconds. |
| `outside_workers_ms` | Guest busy time minus the two workers’ runtime. This estimate includes client, fixture, other Envoy threads, kernel work and other guest workloads. |

The summary shows each lane in round order, then subtracts A from B for each
duplicate pair. Compare the signed p95 gap with the worker and outside-worker
gaps in the same round. The busy-percentage difference is in percentage
points and helps interpret batches of different durations. Kernel ticks have coarser resolution than worker runtime and the
snapshots are sequential. The report preserves small negative residuals.
Attribution to a particular process or to physical-host scheduling requires
separate evidence. [Linux CPU counters](https://man7.org/linux/man-pages/man5/proc_stat.5.html)
[Scheduler runtime counters](https://docs.kernel.org/scheduler/sched-stats.html#proc-pid-schedstat)

A local Docker Desktop check exercised one router and one retained filter with
512 timed exchanges in total. Both verified the bytes, and the enforcing proxy
emitted 272 expected redaction events in each direction including warmups.
This check validates collection. The release verdict uses the eight-round
comparison on the designated runner.

## How did CPU vary between identical proxies?

On the two-vCPU VMware guest, the copy with higher client p95 used more
Envoy worker CPU in **all 16 duplicate pairs**. This held for plain routers
as well as for the retained filter. CPU use elsewhere in the guest moved
in the same direction in 11 pairs.

| Within-round comparison | Median absolute p95 gap | Largest p95 gap | Slower copy used more worker CPU | Slower copy used more CPU outside workers |
| --- | ---: | ---: | ---: | ---: |
| Identical plain routers | 0.25 ms | 2.48 ms | 8 / 8 | 5 / 8 |
| Identical retained filters | 0.70 ms | 20.51 ms | 8 / 8 | 6 / 8 |

![Signed differences between copies B and A over eight rounds. The largest filter gap in client p95, worker CPU and outside-worker CPU occurred in round seven.](assets/vmware-window-cpu.svg)

In round seven, filter B had a p95 of 32.194 ms against filter A’s
11.681 ms. Across the same 256 exchanges, B accumulated **542 ms more
worker CPU** and an estimated **1,018 ms more CPU outside those workers**.
Its throughput fell from A’s 492 to 183 exchanges per second. The longer
batch accumulated more busy time, while the share of guest CPU busy rose
by just 1.54 percentage points. At 100 ticks per second, one guest tick
represents 10 ms. Outside-worker differences smaller than a tick are
particularly sensitive to rounding at the sampling boundaries.

Against their assigned routers, filter A met +2 ms in **7/8** rounds
(median +1.084 ms) and filter B in **5/8** (median +1.448 ms). Changing
only the router flipped three verdicts. The session verified 8,192 timed
exchanges, 8,704 full TLS handshakes including warmups, and 4,352 redaction
events in each direction. The earlier session without the counters passed
9/16 comparisons. The two sessions cannot isolate the effect of sampling.
The Phase 2 latency gate remains open.

The next session measured the load generator and fixture separately over
the same 256-exchange windows. The earlier session only recorded their
combined contribution with other guest work.
[Client and fixture measurements](#where-did-the-client-and-fixture-spend-cpu)

## Where did the client and fixture spend CPU?

**In the widest gap between identical filters, the load generator and
fixture together accounted for 64% of the extra busy CPU outside Envoy’s
workers.** Round four’s slower copy had a client p95 of 41.835 ms against
10.917 ms for the faster copy. Its batch accumulated 1,439 ms more busy
CPU outside the workers. The client accounted for 730 ms, the fixture
for 191 ms, and the estimated remainder was 519 ms. Values are rounded
independently. These counters describe the full batch of 256 exchanges.
They cannot assign CPU to a particular slow request or retrospectively
split the 1,018 ms difference from the previous session.

![CPU milliseconds in the faster and slower filter windows of round four. The slower batch accumulated 771 ms more Envoy worker CPU, 730 ms more client CPU, and 191 ms more fixture CPU.](assets/vmware-component-cpu.svg)

| Within-round comparison | Median absolute p95 gap | Slower copy used more worker CPU | Slower copy used more client CPU | Slower copy used more fixture CPU |
| --- | ---: | ---: | ---: | ---: |
| Identical plain routers | 3.14 ms | 8 / 8 | 8 / 8 | 8 / 8 |
| Identical retained filters | 3.34 ms | 7 / 8 | 7 / 8 | 6 / 8 |

Filter A met the +2 ms target against router A in **6/8** rounds (median
+1.30 ms). Filter B met it in **5/8** against router B (median +1.16 ms).
Swapping the router changed four of the 16 verdicts. All 8,192 timed
exchanges passed byte checks, with 8,704 full handshakes including warmups
and 4,352 verified redaction events in each direction. The gate remains open.

The client used more CPU in the slower batch of every plain-router pair.
That observation motivated a controlled comparison of where the client runs.
[Client placement study](#does-client-placement-change-router-repeatability)

### How to read the component counters

The client process clock covers the four load-generating threads and the
benchmark’s main thread. The fixture counter covers all tasks in its Docker
cgroup, including the short-lived threads that serve individual connections.
The runner opens the fixture’s own cgroup v2 `cpu.stat` before the scored
window. It reads `usage_usec` and the process clock immediately around the
256 timed exchanges. Docker inspection, warmups and event verification take
place outside the window.

The summary reports `client_ms`, `fixture_ms` and `remaining_busy_ms`.
The last value subtracts client, fixture and Envoy worker CPU from guest
busy time. This estimate includes other processes, other Envoy threads,
kernel activity charged separately, and differences between the counters’
sampling boundaries. It can be negative at the guest clock’s tick resolution.

## Does client placement change router repeatability?

Moving the client from the router’s vCPU to the fixture’s vCPU lowered the
round’s router p95 midpoint in six of eight rounds. The median paired
reduction was **3.38 ms**. Repeatability was mixed. The typical gap between
identical routers narrowed, while the largest gap grew to **17.75 ms**.

| Where the client ran | Median absolute duplicate gap | Largest gap | Pairs within 2 ms | Median round p95 midpoint | Median exchanges/s |
| --- | ---: | ---: | ---: | ---: | ---: |
| Router’s vCPU | 0.504 ms | 8.958 ms | 7 / 8 | 13.35 ms | 441 |
| Fixture’s vCPU | 0.258 ms | 17.750 ms | 6 / 8 | 9.74 ms | 586 |

![Absolute duplicate-router gaps and p95 midpoints by round and client placement. The largest duplicate gap occurred in round four with the client on the fixture’s vCPU.](assets/vmware-client-placement.svg)

All 8,192 timed exchanges passed byte checks, with 8,704 full handshakes
including warmups. The proxy reported zero throttled quota periods across
the 32 batches. These results establish that placement can move the plain
router baseline on this guest. The following session measured how placement
affects the added cost of enforcement. [Matched filter and router results](#how-much-p95-did-enforcement-add-at-each-placement)

### How was placement controlled?

The router’s two Envoy workers shared the first vCPU. The upstream fixture
had the second vCPU. In each of eight rounds, we ran two fresh plain routers
with the load generator on the router’s vCPU and two with it on the fixture’s
vCPU. On this two-vCPU guest the client always shared with one of them.
Every configuration occupied each run position once per four-round block.

The runner checked the proxy’s effective CPU set and both worker masks
before warmup and after traffic. It checked the fixture’s effective CPU
set and main thread before and after each batch, and the main client thread
and four load-generating threads immediately around the timed window.
Both ends checked the synthetic 8 KiB messages. Every connection used
a full mutual TLS handshake. The plain-router configuration loaded no
VeilGuard filter.

Within each round, the absolute p95 gap between two copies measures
repeatability at a given placement. The midpoint of the two p95 values
measures its latency level. The 2 ms margin gives the duplicate gaps a
scale. The release score still comes from filter/router pairs with
default placement.

## How much p95 did enforcement add at each placement?

**The retained filter met +2 ms in seven of eight rounds with the client
on the proxy’s vCPU, and five of eight with the client on the fixture’s
vCPU.** Each placement had the lower added p95 in four rounds. The
median paired difference (proxy-sharing minus fixture-sharing) was
−23.93 ms. The result varied too widely to select a release placement.

| Where the client ran | Median added p95 | Range across eight rounds | Pairs at or below +2 ms |
| --- | ---: | ---: | ---: |
| Proxy’s vCPU | −9.35 ms | −106.31 to +2.12 ms | 7 / 8 |
| Fixture’s vCPU | −0.98 ms | −21.97 to +128.38 ms | 5 / 8 |

![Signed filter-minus-router p95 by placement in all eight rounds. The largest positive score was on the fixture’s vCPU in round six. The largest negative score was on the proxy’s vCPU in round eight.](assets/vmware-matched-placement.svg)

In round eight, the proxy-sharing router recorded a p95 of 125.34 ms
and its matched filter recorded 19.03 ms. In round six, the fixture-sharing
router recorded 24.05 ms and its filter reached 152.43 ms. Separate router
and filter batches can both contribute to a large difference. The proxy
reported zero throttled quota periods across the 32 batches.

The complete session verified 8,192 timed exchanges, 8,704 full handshakes
including warmups, and 4,352 redaction events in each direction. **The
default-placement release gate remains open.** The next session compared
default placement and proxy-sharing directly, with identical bounded
logging. [Default versus pinned placement](#does-pinning-beat-default-placement)

### How was added latency scored?

Each round used four fresh proxies. The client shared the proxy’s vCPU for
one plain router and one retained filter, and shared the fixture’s vCPU
for another router and filter. The balanced schedule varied the order of
these four runs. Proxy and fixture placement, one-CPU proxy quota, two
Envoy workers, full mutual TLS handshakes and the synthetic 8 KiB messages
matched the duplicate-router study.

For each placement, subtract the router’s client p95 from the filter’s
client p95 **in the same round**. A negative value means the filter
finished faster in that comparison. To compare placements, subtract the
fixture-sharing score from the proxy-sharing score in each round and take
the median of those eight differences. Each p95 comes from 256 timed
exchanges after 16 warmups.

The first attempt stopped during round seven. With the guest’s default
journal log driver, the verifier read 262 of the 544 expected decision
events for one retained proxy. The cause of the missing records was
undetermined. The complete rerun started from round one and used Docker’s
`json-file` driver for every proxy, with one 4 MiB file per container.
The runner checks every event, including its direction and multiplicity.
Changing the log driver limits comparisons with earlier sessions.

## Does pinning beat default placement?

**Default placement met the +2 ms target in all eight rounds.** Its largest
added p95 was +1.723 ms. With the proxy and client pinned together, six of
eight rounds met the target. Default placement had the lower added p95 in
five rounds. The median paired difference (pinned minus default) was
+0.512 ms.

| Placement | Median added p95 | Range across eight rounds | Pairs at or below +2 ms |
| --- | ---: | ---: | ---: |
| Default | +0.10 ms | −40.202 to +1.723 ms | 8 / 8 |
| Client pinned with proxy | +1.30 ms | −21.936 to +38.670 ms | 6 / 8 |

![Added client p95 at default and pinned placement. Every default score fell below +2 ms. Pinned placement exceeded the target in rounds four and six.](assets/vmware-default-vs-shared.svg)

The raw p95s help interpret the large differences. In round six at default
placement, the router took 57.971 ms and the filter took 17.769 ms at p95.
The −40.202 ms score reflects two separately timed batches. At pinned
placement in that round, the router took 12.164 ms and the filter took
24.167 ms. The proxy reported zero throttled quota periods across the
32 batches.

All 8,192 timed exchanges passed byte verification. The runner verified
8,704 full handshakes including warmups and 4,352 redaction events in each
direction. We kept default placement for the release confirmation and
repeated the comparison with two independent filter/router pairs.
[Duplicate-control confirmation](#did-default-placement-repeat-with-two-release-controls)

### What changed between placements?

Under default placement the proxy, fixture and load generator inherited
access to both vCPUs. Under proxy-sharing, the proxy and client shared one
vCPU and the fixture had the other. The benchmark checked the effective
CPU sets and thread masks in both configurations. The one-CPU proxy quota
and two Envoy workers applied to both. This comparison measures the effect
of the three placement choices together.

Each round ran a fresh plain router and a fresh retained filter at each
placement. All four used the same bounded `json-file` logging, images,
warmups, and traffic. For each placement the score is the filter’s p95 minus
its router’s p95 in the same round. Subtract the default score from the
proxy-sharing score to get the paired effect of pinning.

## Did default placement repeat with two release controls?

**The earlier 8/8 result did not repeat.** Each filter met +2 ms in five
of eight rounds against its assigned router. Both passed together in three
rounds. The Phase 2 latency gate remains open.

| Assigned pair | Median added p95 | Range across eight rounds | At or below +2 ms |
| --- | ---: | ---: | ---: |
| Filter A minus router A | +0.457 ms | −7.798 to +57.630 ms | 5 / 8 |
| Filter B minus router B | +1.297 ms | −5.418 to +37.730 ms | 5 / 8 |

![Assigned and alternate router baselines for both filters in each of eight rounds. Only filter A in rounds one and eight crosses the +2 ms line when the router changes.](assets/vmware-release-confirmation.svg)

Swapping only the router changed two of the 16 verdicts. Four of the six
misses persisted against either router. The clearest was filter A in round
four. Its client p95 was 68.566 ms, while routers A and B recorded 10.936
and 10.057 ms. Across all rounds, the median absolute gap between the
two identical routers was 0.815 ms. For the identical filters it was
4.517 ms.

In the four misses that persisted against both routers, the filter used
a median 559 ms more worker CPU and spent a median 668 ms longer runnable
and waiting for CPU than its assigned router. Those are sums across both
workers for a batch including warmups. All 32 proxies recorded zero
throttled quota periods. The next session kept the two worker deltas
separately. [Individual worker comparison](#did-one-worker-account-for-the-excess)

All 8,192 timed exchanges passed byte verification. The runner verified
8,704 full handshakes including warmups and 4,352 redaction events in each
direction. The change in pass rate from the preceding session cannot be
attributed to CPU sampling alone. Both the schedule and session changed.

### How was the confirmation scored?

Each of eight rounds ran two fresh plain routers and two fresh copies of the
same retained filter. Pair A used router A throughout, and pair B used router B.
All four inherited default CPU placement and used the same bounded log driver
as the preceding placement session. The benchmark collected worker and cgroup
counters around each whole batch. It disabled the extra CPU snapshots around
the 256 timed exchanges. The client measured p95 and both ends verified the bytes.

## Did one worker account for the excess?

**Both filter workers contributed in the two misses that exceeded +2 ms
against either router.** In each case, even the lower filter value was
higher than the largest value on its assigned router, for both CPU time
and runnable wait. The busier worker accounted for 54.1% of the filter’s
CPU time in round 1B and 52.1% in round 3A.

| Round and filter | Added client p95 | Extra CPU, lower / higher rank | Extra runnable wait, lower / higher rank |
| --- | ---: | ---: | ---: |
| 1B | +2.051 ms | +27.1 / +50.6 ms | +55.9 / +50.2 ms |
| 3A | +6.022 ms | +72.3 / +66.8 ms | +61.6 / +72.4 ms |

![Ranked differences in worker CPU and runnable wait for all 16 filter/router pairs. In rounds 1B and 3A both worker ranks show excess CPU and wait.](assets/vmware-worker-balance.svg)

Filter A met the +2 ms target in **6/8** rounds (median +1.030 ms), and
filter B in **7/8** (median +0.441 ms). Only filter A in round five changed
verdict when the router was swapped. Higher CPU on both workers also
occurred in 11 of the 13 comparisons that passed against both routers.
Batch totals alone cannot identify what delayed an individual exchange.

All 8,192 timed exchanges passed byte verification. The runner verified
8,704 full handshakes including warmups, 4,352 redaction events in each
direction and zero throttled quota periods. The latency gate remains open.
A follow-up counted the fresh connections accepted by each worker.
[Cost per connection](#what-did-each-connection-cost)

### How to read the worker differences

The previous record kept only the sum across two workers. To measure the
split, we repeated the eight rounds with the same retained module, bounded
logs and default placement. For each proxy, the runner saved CPU time and
runnable wait for Envoy worker 0 and worker 1 from the existing start and
end snapshots. The counters cover 16 warmups and 256 timed exchanges. The
client p95 covers only the timed exchanges.

The raw record preserves each worker’s ordinal. New proxies receive fresh
connections, so we compare the higher filter value with the higher value on
its assigned router, and likewise for the lower values. We rank CPU time
and runnable wait separately. The two differences add up to the total
excess for that metric. A negative difference means the filter worker
accumulated less than the router worker at the same rank.

## What did each connection cost?

**All three filter runs that missed +2 ms against both routers still showed
extra CPU time and runnable wait after accounting for connection counts.**
In each run, even the lower filter value per connection exceeded the higher
value on its assigned router for both metrics. The busiest worker on any
proxy accepted at most 149 of 272 connections (54.8%).

| Filter run | Added client p95 | Filter connections, fewer / more | Router connections, fewer / more | Added CPU per connection, lower / higher rank | Added runnable wait per connection, lower / higher rank |
| --- | ---: | ---: | ---: | ---: | ---: |
| 4A | +5.684 ms | 132 / 140 | 125 / 147 | +0.69 / +0.70 ms | +0.65 / +0.67 ms |
| 5A | +7.411 ms | 130 / 142 | 133 / 139 | +1.31 / +1.38 ms | +1.28 / +1.33 ms |
| 7A | +167.035 ms | 127 / 145 | 132 / 140 | +1.87 / +2.81 ms | +6.81 / +7.01 ms |

![Ranked CPU and runnable-wait differences per connection for all 16 comparisons. Round 7A had the largest excess on both workers.](assets/vmware-worker-connections.svg)

Filter A met the +2 ms target against its assigned router in **5/8**
rounds (median +0.910 ms), and B in **6/8** (median +1.374 ms). Eleven
filter runs passed against both routers and two changed verdict when the
router was swapped. Nine of those eleven passes also showed extra CPU and
wait at both worker ranks. Higher average cost alone therefore does not
explain which runs missed. In 7A, the filter reached 195.479 ms client
p95, compared with 28.444 ms on its assigned router and 18.521 ms on the
other router. We observed zero throttled quota periods across the session.

### How to read cost per connection

Each of the 32 proxies served 16 warmups and 256 timed exchanges. The
runner read the traffic listener’s per-worker accept counters before the
first scheduler snapshot and after the last. Each worker had to accept at
least one connection, and their deltas had to sum to all 272 exchanges.
The independent HTTP and TLS counters confirmed 8,704 fresh connections.
All 8,192 timed exchanges passed byte verification, and the filters emitted
4,352 verified request decisions and 4,352 verified response decisions.

For each worker, divide its batch CPU time and runnable wait by its own
connection count. Then rank the two averages separately for each metric
and subtract the assigned router value at the same rank. Connection counts
in the table are sorted by volume, so their order can differ from either
cost ranking. The averages include warmups. Client p95 covers only the
256 timed exchanges, and a batch average cannot identify which connection
was delayed. The Phase 2 latency gate remains open. The next session measured worker costs
over the 256 timed exchanges. [Scored worker results](#how-much-did-warmup-affect-the-worker-comparison)

## How much did warmup affect the worker comparison?

**The two filter runs that missed the +2 ms target against both routers
still showed excess CPU and runnable wait after warmup was excluded.** Both
misses occurred in round one. The table compares each filter with its
assigned router. Each value is the difference in milliseconds per connection
at the lower and higher worker ranks, respectively.

| Filter run | Added client p95 | CPU, whole batch | CPU, timed only | Runnable wait, whole batch | Runnable wait, timed only |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1A | +14.890 ms | +1.72 / +1.70 | +1.73 / +1.72 | +1.67 / +1.70 | +1.70 / +1.65 |
| 1B | +11.003 ms | +1.41 / +1.41 | +1.43 / +1.43 | +1.12 / +1.37 | +1.03 / +1.43 |

Across all 16 comparisons, the largest change from excluding warmup was
0.254 ms per connection, for the higher runnable-wait rank in round 2B.
Filter A and filter B each passed **7/8** rounds, with median added p95 of
+0.385 ms and +1.089 ms respectively. Swapping the router changed zero
verdicts. Twelve of the fourteen passing comparisons also had higher scored
CPU and wait at both ranks. A positive worker average alone does not
distinguish a tail-latency miss. The Phase 2 latency gate remains open.

![Change in each ranked filter–router cost difference after excluding warmup. Round 2B has the largest change in runnable wait.](assets/vmware-scored-workers.svg)

The four clients finished their warmups before the runner sampled the traffic
listener. The runner read CPU and runnable wait from the same open Linux
scheduler counter for each worker immediately around the timed workload,
then read the listener again. Both listener queries were outside the client
timer. Each scored worker’s deltas fit inside its whole-batch deltas, and
the two worker CPU values summed exactly to the scored CPU total.

All 32 proxies accounted for 256 timed connections each. All **8,192** timed
exchanges passed byte verification. The full batches accounted for 8,704
fresh TLS handshakes and 4,352 verified redaction decisions in each
direction, with zero throttled quota periods. The whole-batch figures in
the table come from this same instrumented session and include time around
the measurement boundaries. The previous session’s +167.035 ms miss has
only whole-batch measurements.

The following session measured client time in TCP setup, TLS and HTTP for
the slowest 5% of exchanges. [Client tail phases](#where-did-the-slowest-exchanges-spend-time)

## Where did the slowest exchanges spend time?

**The largest measured filter–router difference was in HTTP after the TLS
handshake.** Across 104 tail exchanges per instrumented role, that interval
averaged **7.10 ms** on the filter and **5.48 ms** on the router. HTTP took
longer on the filter in seven of eight rounds. TLS accounted for a further
0.13 ms of the pooled difference.

| Client phase | Router mean per tail exchange | Filter mean per tail exchange | Filter minus router |
| --- | ---: | ---: | ---: |
| TCP and setup | 0.344 ms | 0.334 ms | −0.011 ms |
| TLS | 5.934 ms | 6.060 ms | +0.125 ms |
| HTTP and close | 5.483 ms | 7.102 ms | +1.619 ms |

Each difference uses the original nanosecond sums before rounding. These
are means for the slowest exchanges selected independently on each proxy.
HTTP accounted for 52.63% of the measured filter tail time. It includes
client scheduling, proxy and upstream processing, and delivery of the response.

![TCP, TLS and HTTP means for the slowest exchanges in each round alongside ordinary and instrumented added p95. The timing modes cross the release threshold in different rounds.](assets/vmware-client-tail-phases.svg)

**The ordinary client met the +2 ms target in 7/8 rounds** with median
added p95 of +1.009 ms. The instrumented client also passed 7/8, with a
median of +1.074 ms. Two verdicts changed. In round five, ordinary timing
measured +1.073 ms and phase timing measured +2.236 ms. In round eight,
ordinary timing measured **+11.855 ms** and phase timing measured −0.717 ms.
The phase durations from the instrumented proxy cannot explain the ordinary
proxy’s round-eight miss.

Enabling phase timing shifted the router’s p95 by a paired median of
+0.052 ms and the filter’s by +0.386 ms. The largest absolute shifts were
7.616 ms and 4.956 ms respectively. Each pair ran on separate fresh
proxies, so these observed shifts include run-to-run variation as well as
instrumentation overhead. The Phase 2 latency gate remains open.

All 8,192 timed exchanges passed byte verification. The runner verified
8,704 full handshakes including warmups, 4,352 redaction decisions in each
direction and zero throttled quota periods. A follow-up measured each part
of the post-handshake interval. [HTTP tail breakdown](#which-part-of-http-took-longest)

### How the phases were measured

Each of eight rounds ran two fresh filter/router pairs in balanced order.
Pair A used ordinary client timing. Pair B used the same HTTPS request
and full TLS 1.3 handshake verification with two additional clock reads
around the TLS wrapper on each scored exchange. All four clients used
ordinary timing for their warmups.

| Client interval | Work included |
| --- | --- |
| TCP and setup | Construct the connection, prepare the HTTP request and establish TCP, up to the call that wraps the socket in TLS. |
| TLS | Wrap the connected socket, complete the handshake and verify its version and resumption status. |
| HTTP and close | Send over TLS, read the response headers and body, verify the session ticket and close the connection. |

The runner ranked all 256 scored exchanges on each instrumented proxy by
their end-to-end duration. Rank 243 supplied the existing p95. Ranks
244–256 supplied the 13 tail exchanges used for **all three** phase sums.
This kept each exchange intact when calculating its contribution. The
record contains aggregate durations in nanoseconds. The chart divides
each sum by 13 to show mean milliseconds per tail exchange.

## Which part of HTTP took longest?

**Waiting for complete response headers accounted for the extra
post-handshake time.** On the 13 slowest exchanges per instrumented proxy,
the filter’s header wait exceeded its paired router’s in all eight rounds.
Across 104 tail exchanges per role, the wait averaged **6.262 ms** with
VeilGuard and **4.570 ms** on the router. It took 92.5% of the filter’s
post-handshake HTTP time and 87.3% of the router’s.

| Mean per tail exchange | Router | VeilGuard | VeilGuard minus router |
| --- | ---: | ---: | ---: |
| Request write | 0.160 ms | 0.129 ms | −0.032 ms |
| Wait for response headers | 4.570 ms | 6.262 ms | +1.692 ms |
| Body read and close | 0.503 ms | 0.376 ms | −0.127 ms |
| Post-handshake HTTP total | 5.233 ms | 6.767 ms | +1.534 ms |

Differences use unrounded durations. The largest paired header-wait
difference occurred in round seven (+4.254 ms). That round also had the
only instrumented miss, at +3.006 ms added p95. The ordinary client
measured −1.486 ms in the same round.

![Mean write, header wait and body read times on the slowest exchanges, with ordinary and instrumented added p95 for each round. Header wait dominates on both proxies.](assets/vmware-http-tail-phases.svg)

**The ordinary release control met +2 ms in 7/8 rounds** with median
added p95 of +0.962 ms. Its miss was +9.971 ms in round two. The
instrumented pair passed that round (+0.776 ms), and passed 7/8 overall
with median +0.810 ms. The two pairs used separate fresh proxies.
The instrumented data locates a repeatable header-wait difference and
leaves the cause of the ordinary miss unresolved.

All 8,192 timed exchanges passed byte verification. The runner verified
8,704 full handshakes including warmups, 4,352 redaction decisions in each
direction and zero throttled quota periods. The Phase 2 latency gate remains
open. The next session matched Envoy intervals to each client exchange.
[Matched header waits](#where-did-envoy-spend-time-on-those-exchanges)

### What the client measured

The ordinary A pair and instrumented B pair each ran on fresh proxies in
every round, using the same filter build and full TLS handshake checks.
Only the B clients recorded the two additional HTTP timestamps during their
256 scored exchanges. The 16 warmups used ordinary timing throughout.

| Interval | Starts | Ends |
| --- | --- | --- |
| Request write | The verified TLS wrap returns | The client finishes writing the request |
| Wait for headers | The request write returns | The client has parsed the status and complete response headers |
| Body read and close | Response headers are available | The client has collected the headers, read the body, checked the TLS session ticket and closed the connection |

Each instrumented proxy contributed the 13 slowest exchanges ranked by
end-to-end time, including TCP and TLS. For those same exchanges, the
runner saved aggregate durations only. The three HTTP durations sum to the
post-handshake interval, and adding TCP setup and TLS recovers the full
client duration. The header wait includes transport, scheduling, proxy and
upstream work. Its boundaries alone cannot attribute time to the Rust filter.

## Where did Envoy spend time on those exchanges?

**The largest average increase occurred before Envoy sent the first
upstream request byte.** On the 13 slowest client exchanges per
instrumented proxy, this interval averaged **1.528 ms with VeilGuard**
and **0.460 ms on the plain router**. The increase appeared in every round.
Response forwarding also took longer in every round. The upstream
first-byte interval took less time with VeilGuard in seven of eight.

| Mean duration on matched tail exchanges | Router | VeilGuard | VeilGuard minus router | Rounds higher with VeilGuard |
| --- | ---: | ---: | ---: | ---: |
| Envoy before forwarding the request | 0.460 ms | 1.528 ms | +1.068 ms | 8/8 |
| Envoy upstream request to first response byte | 2.037 ms | 1.646 ms | −0.392 ms | 1/8 |
| Envoy forwarding the response | 0.009 ms | 0.714 ms | +0.706 ms | 8/8 |
| Envoy total through first downstream response byte | 2.507 ms | 3.889 ms | +1.382 ms | 8/8 |
| Client wait for complete response headers | 5.055 ms | 6.186 ms | +1.131 ms | 8/8 |

Each mean covers 104 tail exchanges per role. Among the remaining 1,944
scored exchanges per role, the time before forwarding averaged 0.757 ms
with VeilGuard and 0.393 ms on the router. The difference was present
outside the tail and larger within it.

![Mean Envoy request-forwarding, upstream and response-forwarding durations on each round’s slowest exchanges, alongside client header wait for the same requests.](assets/vmware-header-spans.svg)

**The ordinary release control met +2 ms in 4/8 rounds**, with median
added p95 of +1.662 ms. Its largest miss was +6.106 ms in round two.
The instrumented pair met the target in 8/8 rounds, with a median of
+0.991 ms. Each of the four ordinary misses therefore occurred on a
different proxy from the one providing the Envoy measurements. These
intervals identify where to investigate, while the Phase 2 latency gate
remains open.

All 8,192 timed exchanges passed byte verification. The runner verified
8,704 full handshakes including warmups, matched 4,096 scored client
exchanges to Envoy records, verified 4,352 redaction decisions in each
direction, and observed zero throttled quota periods. The following run
compared receipt of the final downstream byte with the first upstream
write. [Request receipt and forwarding](#when-did-envoy-start-forwarding-the-request)

### How the client and Envoy records were matched

Each of the four instrumented clients used a distinct range of 64
synthetic request numbers. The client ranked its proxy’s 256 scored
exchanges by full end-to-end duration. Envoy recorded the request number
and elapsed durations in a temporary local log. After traffic completed,
the runner checked for exactly one Envoy record per scored request and
16 unnumbered warmups. It used the client’s ranking to sum the Envoy
intervals for the slowest 13 exchanges and the remaining 243 separately.
Only the aggregate durations and counts are retained in the benchmark record.
The ordinary pair used untagged traffic and had the Envoy timing log off.
The comparison between timing modes includes the extra header, logging
and the fixture’s processing of numbered requests, as well as variation
between fresh proxies.

| Interval | Starts | Ends |
| --- | --- | --- |
| Before forwarding | Envoy receives the first downstream request byte | Envoy sends the first upstream request byte |
| Upstream to first byte | Envoy sends the first upstream request byte | Envoy receives the first upstream response byte |
| Response forwarding | Envoy receives the first upstream response byte | Envoy sends the first downstream response byte |
| Client header wait | The client returns from its request write | The client finishes parsing the response headers |

The three Envoy intervals sum to its time through the first downstream
response byte, within the log formatter’s microsecond precision. The
client and Envoy use different start and end events. Subtracting these
durations cannot isolate network transit time.
[Envoy interval definitions](phase2-client-spans.md)

## When did Envoy start forwarding the request?

**The extra time came after Envoy received the final downstream request
byte.** Across the 104 slowest client exchanges per instrumented role,
time from completed receipt to first upstream write averaged **1.351 ms
with VeilGuard and 0.536 ms on the plain router**. The difference was
positive in all eight rounds. Exchanges that began forwarding early
contributed zero to this average.

| Mean per tail exchange | Plain router | VeilGuard | VeilGuard minus router |
| --- | ---: | ---: | ---: |
| Time before the first upstream write spent receiving the request | 0.277 ms | 0.211 ms | −0.067 ms |
| Time before the first upstream write after receipt finished | 0.536 ms | 1.351 ms | +0.816 ms |

**All 2,048 instrumented filter exchanges started forwarding after
receipt completed.** The router started early on 7 of its 104 tail
exchanges and 113 of its remaining 1,944 exchanges. Neither role recorded
any ties. Across the remaining exchanges, VeilGuard’s mean post-receipt
interval was also higher, at 0.650 ms versus 0.208 ms. These measurements
describe the synthetic 8 KiB workload.

![Time before the first upstream write split into receipt and post-receipt intervals. The post-receipt component is larger with VeilGuard in every round.](assets/vmware-request-receipt.svg)

The ordinary release control met the +2 ms added-p95 target in **7/8**
rounds, with a median of +0.963 ms. Its miss was +8.476 ms in round eight.
The instrumented pair passed **6/8**, missing in rounds six (+3.229 ms)
and eight (+5.105 ms). The Phase 2 latency gate remains open. The
post-receipt measurement includes all work before the first upstream
write and cannot attribute the gap to a particular Rust callback.

All 8,192 timed exchanges passed byte verification. The runner verified
8,704 full handshakes including warmups, matched 4,096 scored client
exchanges to Envoy records, verified 4,352 redaction decisions in each
direction and observed zero throttled quota periods. The following run
measured fresh upstream connection setup on each exchange.
[Upstream TCP setup](#how-much-of-the-post-receipt-wait-overlapped-tcp-setup)

### How receipt and forwarding were measured

The B pair used Envoy’s `COMMON_DURATION` formatter to measure two elapsed
times from the first downstream request byte (`DS_RX_BEG`), both in
nanoseconds. One ended when Envoy finished receiving the request
(`DS_RX_END`), the other when it began sending the request upstream
(`US_TX_BEG`). The A pair used ordinary client timing. [Envoy access log
formatter](https://www.envoyproxy.io/docs/envoy/v1.40.2/configuration/advanced/substitution_formatter)

For each exchange, the earlier endpoint determines how much time before
forwarding elapsed during receipt. When receipt finished first, the
remaining time before the write is the post-receipt interval. When the
write started first, that interval is zero and the exchange counts as an
early write. Equal recorded timestamps count separately. The runner
checks the sum against the existing microsecond forwarding counter before
grouping exchanges by client latency.

## How much of the post-receipt wait overlapped TCP setup?

**Upstream TCP setup occupied 31% of VeilGuard’s post-receipt wait on
the slowest exchanges, compared with 97% on the plain router.** Most of
the difference accumulated before setup began. From the final downstream
request byte until Envoy started connecting upstream, the filter averaged
2.385 ms and the router averaged zero. This interval accounted for 75%
of the additional post-receipt time across the eight rounds.

| Mean per tail exchange | Plain router | VeilGuard | VeilGuard minus router |
| --- | ---: | ---: | ---: |
| Before upstream TCP setup | 0.000 ms | 2.385 ms | +2.385 ms |
| During upstream TCP setup | 0.299 ms | 1.066 ms | +0.767 ms |
| After setup until the first upstream write | 0.011 ms | 0.024 ms | +0.013 ms |
| Entire post-receipt wait | 0.310 ms | 3.476 ms | +3.166 ms |

The table pools the 13 slowest client exchanges per proxy per round,
104 per role. One unusually slow instrumented filter in round three
raised the pooled averages. Its pre-setup gap was 14.910 ms. Across
rounds, the median pre-setup gap was **+0.557 ms**, and it was positive
in all eight. Pre-setup time was also higher for the remaining 1,944
filter exchanges, averaging 0.378 ms against zero on the router.

![Post-receipt wait before, during and after TCP setup by round. The plain router spent zero time before setup. Round three had the longest pre-setup wait on VeilGuard.](assets/vmware-upstream-connect.svg)

The **ordinary release control passed 7/8** rounds at the +2 ms added-p95
target (median +1.371 ms). Round six missed at +2.172 ms. The instrumented
pair passed 6/8 and missed in rounds three (+27.237 ms) and five
(+2.224 ms). All 8,192 timed exchanges passed byte checks, all 4,096
instrumented exchanges matched an Envoy record, and the runner verified
4,352 redaction decisions in each direction including warmups.

The Phase 2 latency gate remains open. Next, measure how much of the
pre-setup interval the Rust request-body callback and approval wait occupy
on the same exchanges. The TCP timestamps alone cannot attribute that
time to either operation.

### How to read the timing intervals

The instrumented pair measured the beginning (`US_CX_BEG`) and end
(`US_CX_END`) of upstream TCP connection setup on the same Envoy clock as
final downstream receipt and the first upstream write. It checked the
difference against Envoy’s independently formatted connection duration.
The HTTP counters also had to show one fresh upstream connection per
exchange. The measured connection is between Envoy and the synthetic
upstream fixture. [Envoy timing definitions](https://www.envoyproxy.io/docs/envoy/v1.40.2/configuration/advanced/substitution_formatter)

For each request, the runner split the interval from completed receipt
to the first upstream write into time before, during and after TCP setup.
Only the intersection of the two intervals contributes to **during**.
A write at or before completed receipt contributes zero to all three
parts. The runner preserved the entire TCP setup duration separately,
including any portion outside the forwarding wait. It then grouped the
results using the client’s end-to-end latency ranks. All cohort means
include exchanges with zero overlap.

## Reproduce the comparison

Read the checked-in records on any development machine. The final command
reports upstream TCP setup, its overlap with the post-receipt forwarding
wait in each client group, and ordinary and instrumented p95 scores.

```sh
python3 scripts/summarize-rate-sweep.py tests/host/release-controls.json
python3 scripts/summarize-rate-sweep.py tests/host/arm64-linux-release-controls.json
python3 scripts/summarize-rate-sweep.py tests/host/vmware-linux-release-controls.json
python3 scripts/summarize-rate-sweep.py tests/host/vmware-window-cpu.json
python3 scripts/summarize-rate-sweep.py tests/host/vmware-component-cpu.json
python3 scripts/summarize-rate-sweep.py tests/host/vmware-client-placement.json
python3 scripts/summarize-rate-sweep.py tests/host/vmware-matched-placement.json
python3 scripts/summarize-rate-sweep.py tests/host/vmware-default-vs-shared.json
python3 scripts/summarize-rate-sweep.py tests/host/vmware-release-confirmation.json
python3 scripts/summarize-rate-sweep.py tests/host/vmware-worker-balance.json
python3 scripts/summarize-rate-sweep.py tests/host/vmware-worker-connections.json
python3 scripts/summarize-rate-sweep.py tests/host/vmware-scored-workers.json
python3 scripts/summarize-rate-sweep.py tests/host/vmware-client-tail-phases.json
python3 scripts/summarize-rate-sweep.py tests/host/vmware-http-tail-phases.json
python3 scripts/summarize-rate-sweep.py tests/host/vmware-header-spans.json
python3 scripts/summarize-rate-sweep.py tests/host/vmware-request-receipt.json
python3 scripts/summarize-rate-sweep.py tests/host/vmware-upstream-connect.json
```

For a fresh measurement, run the client directly on arm64 Linux with a local
Docker Engine and the [host-test Python environment](phase1.md#reproduce-locally).
The four-vCPU runner used Python 3.12.3 and Docker Engine 29.1.3. Give this
benchmark an idle runner, pre-pull the two pinned images, and use the exact
retained Wasm module. The commands below rebuild it from the historical source.

```sh
set -e
mkdir -p tmp
study=$(mktemp -d "$PWD/tmp/arm64-release.XXXXXX")
mkdir "$study/retained"
git archive 557ae48 | tar -x -C "$study/retained"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
docker pull --platform=linux/arm64 python:3.13-alpine@sha256:9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e
docker pull --platform=linux/arm64 envoyproxy/envoy@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb
.tools/host-tests/bin/python scripts/benchmark-sustained-release.py \
  --repeat-both --linux-runner vm --retained "$study/retained/dist/veilguard-wakeup.wasm" \
  > "$study/result.json"
python3 scripts/summarize-rate-sweep.py "$study/result.json"
```

Runner commit `aeff2b2` introduced `--linux-runner`. The operator supplies
`vm` or `physical` to record the environment. The runner checks Linux, arm64
and the shared kernel before collecting measurements. The record contains
aggregate timing and traffic counters, image and module digests, and guest
CPU idle percentages.

For the instrumented run, use the same local Linux client, Docker Engine,
retained module and synthetic traffic as above. The client needs read access
to the proxy’s worker scheduler counters in the engine host’s PID namespace.
The output contains aggregate counter deltas and uses a separate record format.

```sh
.tools/host-tests/bin/python scripts/benchmark-sustained-release.py \
  --repeat-both --linux-runner vm --window-cpu \
  --retained "$study/retained/dist/veilguard-wakeup.wasm" > "$study/window-cpu.json"
python3 scripts/summarize-rate-sweep.py "$study/window-cpu.json"
```

For the client and fixture breakdown, use `--component-cpu` in place of
`--window-cpu` and choose a fresh output file. This mode also needs read
access to the fixture cgroup from the Docker Engine host. It checks that
the cgroup belongs to the inspected fixture before sampling. The resulting
`veilguard.phase2.linux-component-cpu/1` record contains aggregate CPU
deltas for each scored window.

To reproduce the placement comparison, use a two-vCPU arm64 Linux runner
with both vCPUs eligible for the benchmark and Docker containers. The
plain-router harness mounts the pinned retained artifact in every container.

```sh
.tools/host-tests/bin/python scripts/benchmark-client-placement.py \
  --linux-runner vm --retained "$study/retained/dist/veilguard-wakeup.wasm" \
  > "$study/client-placement.json"
python3 scripts/summarize-rate-sweep.py "$study/client-placement.json"
```

For matched enforcement, use the same runner and retained module. The
benchmark checks the module digest, enforcement and final bytes before
the eight rounds, then verifies each proxy’s expected decision events.

```sh
.tools/host-tests/bin/python scripts/benchmark-client-placement.py \
  --matched --linux-runner vm --retained "$study/retained/dist/veilguard-wakeup.wasm" \
  > "$study/matched-placement.json"
python3 scripts/summarize-rate-sweep.py "$study/matched-placement.json"
```

To pair default placement with proxy-sharing under the same logging and
traffic checks, use the same two-vCPU runner and retained module.

```sh
.tools/host-tests/bin/python scripts/benchmark-client-placement.py \
  --default-vs-shared --linux-runner vm --retained "$study/retained/dist/veilguard-wakeup.wasm" \
  > "$study/default-vs-shared.json"
python3 scripts/summarize-rate-sweep.py "$study/default-vs-shared.json"
```

For the release confirmation, run the duplicate-control benchmark at default
placement with the bounded proxy log enabled. This command uses ordinary
client timing and verifies decision events after each batch.

```sh
.tools/host-tests/bin/python scripts/benchmark-sustained-release.py \
  --repeat-both --linux-runner vm --bounded-proxy-log \
  --retained "$study/retained/dist/veilguard-wakeup.wasm" > "$study/confirmation.json"
python3 scripts/summarize-rate-sweep.py "$study/confirmation.json"
```

Add `--per-worker` to retain the individual scheduler deltas. This uses
the same whole-batch snapshots and leaves scored-window CPU sampling off.

```sh
.tools/host-tests/bin/python scripts/benchmark-sustained-release.py \
  --repeat-both --linux-runner vm --bounded-proxy-log --per-worker \
  --retained "$study/retained/dist/veilguard-wakeup.wasm" > "$study/worker-balance.json"
python3 scripts/summarize-rate-sweep.py "$study/worker-balance.json"
```

To include the downstream connection count for each worker, run the same
profile with `--worker-connections`. This also enables `--per-worker`.

```sh
.tools/host-tests/bin/python scripts/benchmark-sustained-release.py \
  --repeat-both --linux-runner vm --bounded-proxy-log --worker-connections \
  --retained "$study/retained/dist/veilguard-wakeup.wasm" > "$study/worker-connections.json"
python3 scripts/summarize-rate-sweep.py "$study/worker-connections.json"
```

To compare worker costs with and without warmup in the same run, use
`--scored-workers` on an arm64 Linux runner. It includes the batch counters
and the existing scored-window CPU measurements.

```sh
.tools/host-tests/bin/python scripts/benchmark-sustained-release.py \
  --repeat-both --linux-runner vm --bounded-proxy-log --scored-workers \
  --retained "$study/retained/dist/veilguard-wakeup.wasm" > "$study/scored-workers.json"
python3 scripts/summarize-rate-sweep.py "$study/scored-workers.json"
```

To compare ordinary and instrumented clients on fresh proxies in the same
round, run the duplicate-control benchmark with `--tail-phases`.

```sh
.tools/host-tests/bin/python scripts/benchmark-sustained-release.py \
  --repeat-both --linux-runner vm --bounded-proxy-log --tail-phases \
  --retained "$study/retained/dist/veilguard-wakeup.wasm" > "$study/client-tail-phases.json"
python3 scripts/summarize-rate-sweep.py "$study/client-tail-phases.json"
```

To split the instrumented HTTP interval while keeping the ordinary client
as the release control, run the same comparison with `--http-tail-phases`.

```sh
.tools/host-tests/bin/python scripts/benchmark-sustained-release.py \
  --repeat-both --linux-runner vm --bounded-proxy-log --http-tail-phases \
  --retained "$study/retained/dist/veilguard-wakeup.wasm" > "$study/http-tail-phases.json"
python3 scripts/summarize-rate-sweep.py "$study/http-tail-phases.json"
```

To match client waits with Envoy intervals, run the duplicate-control
comparison with `--header-spans`. The A pair uses ordinary client timing.

```sh
.tools/host-tests/bin/python scripts/benchmark-sustained-release.py \
  --repeat-both --linux-runner vm --bounded-proxy-log --header-spans \
  --retained "$study/retained/dist/veilguard-wakeup.wasm" > "$study/header-spans.json"
python3 scripts/summarize-rate-sweep.py "$study/header-spans.json"
```

To divide the time before forwarding at receipt of the final request byte,
add the request-receipt measurements to the instrumented pair.

```sh
.tools/host-tests/bin/python scripts/benchmark-sustained-release.py \
  --repeat-both --linux-runner vm --bounded-proxy-log --request-receipt \
  --retained "$study/retained/dist/veilguard-wakeup.wasm" > "$study/request-receipt.json"
python3 scripts/summarize-rate-sweep.py "$study/request-receipt.json"
```

To match the post-receipt forwarding wait to the fresh upstream
connection on each instrumented exchange, use `--upstream-connect`.

```sh
.tools/host-tests/bin/python scripts/benchmark-sustained-release.py \
  --repeat-both --linux-runner vm --bounded-proxy-log --upstream-connect \
  --retained "$study/retained/dist/veilguard-wakeup.wasm" > "$study/upstream-connect.json"
python3 scripts/summarize-rate-sweep.py "$study/upstream-connect.json"
```
