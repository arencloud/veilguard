# Where do the proxy workers spend the extra CPU?

On the sustained 8 KiB benchmark, the two Envoy workers together used a median
**80.7 ms more CPU per batch** with the mesh-qualified queue build than with
the plain router. Skipping email tokenization for decoded strings without an
`@` roughly halved the time spent evaluating the fixture's policy. The local
trial still exceeded the 2 ms added-p95 target in all four scored rounds.

## Measuring the workers

The pinned Envoy image returned HTTP 500 when asked to start its CPU profiler.
The local Docker runtime also denied a per-thread Linux performance event.
We read the scheduler runtime of each Envoy worker from its `schedstat`
before and after each batch, verifying both thread identities and positive CPU
deltas. These observations measure worker CPU directly. They give no function
stacks or separate TLS cost.

A batch included 16 warmups followed by 256 timed exchanges. The proxy had two
workers, one CPU with the original 100 ms quota period, and 128 MiB of memory.
Four clients established fresh mutual TLS for every exchange. The upstream
verified the request bytes and the client verified the response bytes. Each
round used fresh proxies and rotated run order. CPU totals include warmup.
End-to-end p95 excludes warmup.

| Change from the pinned queue build | Median worker CPU saved per batch | Range across four rounds |
| --- | ---: | ---: |
| Plain router | 80.7 ms | 71.4 to 88.1 ms |
| Omit the email detector from the synthetic policy | 6.7 ms | −3.2 to 16.7 ms |
| Suppress the host's Wasm info-level log output | 11.9 ms | −60.7 to 17.7 ms |

Each diagnostic changed one setting. The marker-only policy still removed the
field in both directions. The quiet host still executed the guest's event
formatting and logging call. Its wide range makes the cost of writing logs
uncertain. The table cannot assign the remaining worker CPU to individual
functions.

## A faster check for strings without an at sign

An ASCII mailbox requires an `@`. The detector now checks for that character
after JSON decoding, before splitting a string into candidate tokens. A string
containing an at sign goes through the full mailbox check. This also covers
an at sign encoded as `\u0040` deep inside a field selected for removal.

The timing builds measured elapsed policy evaluation inside the guest. The
large synthetic padding string contains no at sign. The table gives the range
of per-round medians over four runs with both detectors and logging enabled.

| Direction | Previous evaluation | Optimized evaluation |
| --- | ---: | ---: |
| Request | 23–24 µs | 10–11 µs |
| Response | 22–23 µs | 10 µs |

The ordinary binaries ran separately under the original sustained profile.
Each value below is the build's p95 minus its reference router's p95, in ms.

| Build | Round 1 | Round 2 | Round 3 | Round 4 |
| --- | ---: | ---: | ---: | ---: |
| Mesh-qualified queue | 7.508 | 8.338 | 5.096 | 4.906 |
| Local optimized queue | 9.140 | 2.379 | 10.858 | 2.136 |
| Second plain router | 1.678 | 0.826 | 2.746 | −0.650 |

The trial used less worker CPU than the pinned build in two rounds and more
in two. The isolated evaluation improvement was repeatable. A whole-proxy
CPU or latency improvement remains unproven. The four-attachment mesh record
still applies to the earlier module digest.

On local authenticated Envoy, the trial passed request and response redaction.
Native and Wasm decisions agreed on all 16 detector cases. Denials held across
split input and failed edits. The HTTP/2 tests passed concurrent editing,
cancellation and recovery.

The [hostcall study](phase2-hostcalls.md) follows this result through header
validation, body copies, and the approval protocol.

## Reproduce locally

Use the [local Docker benchmark setup](phase2-latency.md#reproduce-the-router-control).
The following commands build the baseline from the measured revision in an
ignored directory. The runner checks both baseline hashes against the existing
records. It writes only aggregate measurements to standard output.

```sh
set -e
mkdir -p tmp/worker-cpu/baseline tmp/worker-cpu/email-trial
git archive da87273 | tar -x -C tmp/worker-cpu/baseline
git archive 28287ca | tar -x -C tmp/worker-cpu/email-trial
for variant in wakeup wakeup-timing; do
  (cd tmp/worker-cpu/baseline && bash scripts/build-wasm.sh "--$variant")
  (cd tmp/worker-cpu/email-trial && bash scripts/build-wasm.sh "--$variant")
done
runner=scripts/benchmark-worker-cpu.py
old=tmp/worker-cpu/baseline/dist
trial=tmp/worker-cpu/email-trial/dist
.tools/host-tests/bin/python "$runner" --queue-module "$old/veilguard-wakeup.wasm"
.tools/host-tests/bin/python "$runner" --queue-module "$old/veilguard-wakeup.wasm" \
  --trial-module "$trial/veilguard-wakeup.wasm"
.tools/host-tests/bin/python "$runner" --guest-timing \
  --queue-module "$old/veilguard-wakeup-timing.wasm" \
  --trial-module "$trial/veilguard-wakeup-timing.wasm"
```

All 10,240 timed exchanges passed across the three studies. The digests and
per-round measurements are in `tests/host/worker-cpu.json`,
`tests/host/worker-cpu-trial.json`, and `tests/host/worker-cpu-evaluation.json`.

## Does one worker change latency under the same CPU quota?

The [approval study](phase2-approval.md) retained the ordinary build that
prepares approval records per stream. We ran that exact Wasm with one Envoy
worker and with two. Each had its own plain router with the same worker count.
The question was whether serving the same traffic with a different number
of workers changes the latency added by VeilGuard.

Each of eight rounds started a new local fixture and measured four fresh
proxies, one at a time. The router and VeilGuard runs for each worker count
were adjacent. All eight combinations of worker-count order and router-first
or VeilGuard-first order occurred once. Four clients sent sustained 8 KiB
JSON over fresh HTTP/1.1 mutual-TLS connections. The same policy applied both
detectors, removed the selected field in both directions and logged decisions.
The runner checked the kernel's 100 ms quota per 100 ms period and the actual
worker threads in every proxy. Each proxy had a 128 MiB memory limit.

**One worker met the 2 ms target in all eight rounds. Two workers met it
once.** Each entry is VeilGuard's p95 minus its matching router's p95,
in milliseconds. In round one the two-worker router had the higher p95
(13.133 ms versus 9.893 ms), giving a negative difference.

| Workers | Round 1 | Round 2 | Round 3 | Round 4 | Round 5 | Round 6 | Round 7 | Round 8 | Median added p95 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 0.547 | 1.168 | 1.435 | 0.866 | 1.461 | 0.009 | 0.668 | 0.800 | **0.83 ms** |
| 2 | −3.240 | 7.087 | 4.196 | 5.074 | 11.541 | 6.464 | 10.084 | 11.798 | **6.78 ms** |

| Workers | Proxy | Worker CPU per batch | Throttled time per batch | Throttled periods across eight batches | Requests/s |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | Router | 362.5 ms | 0 ms | 0 / 36 | 662 |
| 1 | VeilGuard | 431.3 ms | 0 ms | 0 / 46 | 572 |
| 2 | Router | 387.0 ms | 40.4 ms | 24 / 37 | 713 |
| 2 | VeilGuard | 455.0 ms | 102.7 ms | 31 / 40 | 602 |

CPU, throttled time and requests/s are medians over eight batches. The
median extra worker CPU over the matched router was 67.8 ms with one
worker and 64.8 ms with two. The one-worker proxy had
lower throughput and steadier latency. The kernel recorded zero throttled
periods in every one-worker run and throttling in every two-worker run.
This pattern is consistent with the workers consuming their shared CPU
allowance earlier in a period. The counters cover whole batches and cannot
locate a particular slow request within a throttled interval.

All 8,192 timed exchanges returned the expected bytes. The two-worker profile
remains the Phase 2 release criterion. The [CPU affinity comparison](#can-two-workers-share-one-logical-cpu)
tests whether placement alone changes this result.

### Reproduce the worker-count comparison

Use the [local Docker setup](phase2.md#integrated-build-benchmark) with cgroup
v2. From the repository root, build the retained module from its measured
revision. The runner verifies its digest against `tests/host/approval-retained.json`
and selects the same pinned Envoy image.

```sh
set -e
study=tmp/worker-count
mkdir -p "$study/source"
git archive bace3af | tar -x -C "$study/source"
(cd "$study/source" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python scripts/benchmark-worker-cpu.py --worker-counts \
  --queue-module "$study/source/dist/veilguard-wakeup.wasm" >"$study/results.json"
```

In `tests/host/worker-count.json`, each round lists the proxies in measurement
order. Worker CPU sums the scheduler runtime over the observed worker threads.
The kernel's throttling counters cover the whole proxy cgroup. Both include
the 16 warmup exchanges. The p95 and throughput use the following 256 exchanges.

## Can two workers share one logical CPU?

Both proxy configurations had two Envoy workers and a budget of 100 ms of CPU
time per 100 ms period. With default placement, the scheduler could run the
workers on different logical CPUs at the same time. In the single-CPU setup,
Docker restricted the entire proxy to the first logical CPU in its default
set. The scheduler could switch between the two workers there. The clients
and upstream fixture used their usual placement.

Before warmup and again after the timed exchanges, the runner checked the
proxy's effective CPU set and each worker's allowed CPU list against the
expected set. It also checked that the same two worker threads accumulated CPU
time. These checks establish where the workers could run. The counters do
not identify which CPU executed an individual request.

Each placement had its own plain-router control. The eight rounds used the
same balanced order, retained Wasm, four clients, fresh mutual TLS, 8 KiB
payload and memory limit as the worker-count study. Throttling and worker
CPU cover warmup and measurement. Latency and throughput cover the 256 timed
exchanges per proxy.

**Two workers sharing one logical CPU met the 2 ms target in seven of eight
rounds. Default placement missed it in all eight.** Each entry is VeilGuard's
p95 minus the matching router's p95, in milliseconds.

| Placement | Round 1 | Round 2 | Round 3 | Round 4 | Round 5 | Round 6 | Round 7 | Round 8 | Median added p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Single CPU | 1.463 | 1.201 | 3.414 | −0.471 | 1.880 | 1.406 | 0.882 | 0.963 | **1.30 ms** |
| Default | 3.557 | 5.579 | 2.490 | 9.748 | 5.458 | 7.747 | 11.823 | 4.488 | **5.52 ms** |

| Placement | Proxy | Worker CPU per batch | Throttled time per batch | Throttled periods across eight batches | Requests/s |
| --- | --- | ---: | ---: | ---: | ---: |
| Single CPU | Router | 400.2 ms | 0 ms | 0 / 44 | 551 |
| Single CPU | VeilGuard | 477.5 ms | 0 ms | 0 / 50 | 483 |
| Default | Router | 384.9 ms | 44.3 ms | 23 / 34 | 713 |
| Default | VeilGuard | 459.1 ms | 102.2 ms | 32 / 40 | 600 |

CPU, throttled time and requests/s are medians over eight batches. Restricting
placement removed observed throttling and lowered added p95 in seven matched
rounds. VeilGuard still consumed a median 79.2 ms of extra worker CPU over its
router per batch on one CPU and 72.8 ms with default placement. The restricted
proxy served about 20% fewer requests per second. Its 3.414 ms miss in round
three occurred without any recorded throttling.

All 8,192 timed exchanges returned the expected bytes. CPU placement helps
explain the latency gap on this fixture. The original two-worker,
default-placement release gate remains open.

### Reproduce the affinity comparison

Use the retained module and Python environment from the
[worker-count reproduction](#reproduce-the-worker-count-comparison).
Local Docker must expose at least two eligible logical CPUs and cgroup v2.

```sh
.tools/host-tests/bin/python scripts/benchmark-worker-cpu.py --cpu-affinity \
  --queue-module tmp/worker-count/source/dist/veilguard-wakeup.wasm \
  >tmp/worker-count/affinity.json
```

The aggregate record in `tests/host/cpu-affinity.json` lists the proxies in
run order. Its `affinity` field uses `single` for one eligible logical CPU
and `default` for the inherited set.

## Does worker runnable wait track added p95?

A worker can be ready to run while another task uses the CPU. We compared
that wait with end-to-end p95 for the retained Wasm and a plain router.
Both ran with two workers, default CPU placement and a 100 ms CPU allowance
per 100 ms period.

| Measurement | Scope | Interval |
| --- | --- | --- |
| Worker CPU and runnable wait | Sum of the two Envoy workers' per-thread scheduler counters | 16 warmups and 256 timed exchanges |
| CPU quota throttling | The whole proxy cgroup's throttled time and period counts | The same batch, with counter reads immediately inside the worker snapshots |
| End-to-end p95 | Four clients, fresh HTTP/1.1 mutual TLS, 8 KiB input | 256 timed exchanges |

The runner reads CPU time, runqueue wait and timeslices from each worker's
`schedstat`. It checks the thread identities across the batch and requires
each worker's CPU and timeslice counters to advance. A short preflight pins
two disposable processes in the fixture to one eligible CPU and checks that
both accrue wait. The scored proxies use default placement. The public
record contains only aggregate counters. [Linux scheduler statistics](https://docs.kernel.org/scheduler/sched-stats.html)
and [cgroup v2 CPU counters](https://docs.kernel.org/admin-guide/cgroup-v2.html#cpu-interface-files).

Each of 16 rounds used a fresh fixture and two fresh proxies. In each block
of eight, the router ran first four times and VeilGuard ran first four
times. The second block reversed the first block's order. Each client
checked the response bytes and the upstream checked the request bytes.

For each round we subtracted the router's p95, worker wait and cgroup
throttled time from the corresponding VeilGuard measurements. Spearman's
rank correlation asks whether the rounds with larger added p95 also had
larger increases in each counter. We report each block separately as well
as all 16 rounds. The worker and cgroup counters span many requests and can
overlap in time. Adding the two counters, or assigning a batch delta to a
particular slow request, would misrepresent the measurement.

### What tracked the slow rounds?

**Cgroup throttling tracked added p95 more consistently than worker runnable
wait.** The retained proxy accumulated more of both in all 16 rounds, even
in the four rounds that met the 2 ms latency target. All **8,192 timed
exchanges** delivered the expected bytes.

| Retained minus same-round router | First 8 rounds | Second 8 rounds | All 16 |
| --- | ---: | ---: | ---: |
| Median added p95 | 5.48 ms | 3.90 ms | **5.23 ms** |
| Rounds within 2 ms | 1 / 8 | 3 / 8 | **4 / 16** |
| Median extra worker runnable wait per batch | 64.11 ms | 56.12 ms | 58.09 ms |
| Median extra cgroup throttled time per batch | 60.80 ms | 54.68 ms | 57.82 ms |
| Rank correlation of added p95 with extra worker wait | 0.476 | 0.000 | **0.247** |
| Rank correlation of added p95 with extra throttled time | 0.476 | 0.690 | **0.568** |

![Paired differences in p95 plotted against worker runnable wait and cgroup throttling. The dashed line marks the 2 ms release target.](assets/scheduler-wait.svg)

The retained build used a median 67.31 ms more worker CPU per 272-exchange
batch. Rounds 11 and 14 illustrate the limit of batch totals. Their extra
worker waits were close (56.43 and 54.08 ms), while their added p95 values
were 1.51 and 9.95 ms. The correlations describe this local workload.
The [individual-request comparison](#do-slow-requests-overlap-throttle-accounting-updates)
aligns changes in the cgroup counters with client request intervals.

### Reproduce the scheduler-wait comparison

Use the [local Docker setup](phase2.md#integrated-build-benchmark). From
the repository root, build and run the benchmark revision:

```sh
set -e
study="$PWD/tmp/scheduler-wait-replay"
mkdir -p "$study/source/tmp"
git archive bd61408 | tar -x -C "$study/source"
(cd "$study/source" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/source/scripts/benchmark-worker-cpu.py" --scheduler-wait \
  --queue-module "$study/source/dist/veilguard-wakeup.wasm" >"$study/results.json"
```

The runner checks the ordinary Wasm against the body-buffer study's retained
digest. The record in `tests/host/scheduler-wait.json` includes the pinned
Envoy image, both proxy measurements in run order and the paired summaries.

## Do slow requests overlap throttle-accounting updates?

A cgroup reports cumulative throttled time. We sampled that counter and
compared the windows in which it advanced with individual client exchanges.
Each window extends from the start of the preceding read to the end of the
read that saw the increase. The counter alone does not give the start or
end of the underlying CPU stall. [Linux cgroup v2 CPU counters](https://docs.kernel.org/admin-guide/cgroup-v2.html#cpu-interface-files).

### Matching the two clocks

A separate, network-isolated container read the proxy's `cpu.stat` with
a target interval of 2 ms. The sampler checked that it belonged to a
different cgroup and that it was reading the one-CPU proxy. It buffered
the trace in memory and sent it to the local runner after measurement.
The four clients recorded the start and end of each timed exchange using
the same clock that measured end-to-end latency.

The runner bracketed 16 sampler clock readings with client timestamps
before the batch and again afterward. It took the narrowest round trip
at each end and used an offset range spanning both, assuming the relative
clock offset stayed within that range during the short batch. It rejected
a range wider than 2 ms, a regressing counter, incomplete coverage of any
timed request, or a sampler counter increase smaller than the independently
observed batch increase. The public record keeps overlap counts, measured
resolution and timing aggregates.

### Comparing the slowest requests fairly

Each sampled proxy contributed its 13 longest exchanges and its other 243.
An exchange counted once if any part overlapped a changed counter window.
The main estimate uses the midpoint clock offset. The record also gives
a conservative count that overlaps a window throughout the offset range,
and an upper count allowing any offset in the range.

Long exchanges have more opportunity to cross a window. For a reference,
we kept every request duration and the spacing and lengths of the observed
windows. We calculated the expected hits if we shifted those windows by a
uniformly random amount around the timed batch, wrapping at its ends.
This reference accounts for request length and the fraction of time
covered by windows. It provides a comparison for the observed timing and
does not establish causation.

### What overlapped, and how often?

On the retained build, **93 of the 104 slowest requests (89.4%)** crossed
a window in which the counter advanced. Only **34 of the other 1,944
requests (1.75%)** did. Both profiles showed higher overlap among their
slowest requests in every round. The plain router also showed the effect,
with a smaller proportion of its slow requests crossing an update.

| Sampled proxy | Request group | Observed overlap | Expected after shifting windows |
| --- | --- | ---: | ---: |
| Plain router | Slowest 5% | 43 / 104 (41.3%) | 9.2% |
| Plain router | Other 95% | 42 / 1,944 (2.16%) | 4.8% |
| Retained Wasm | Slowest 5% | 93 / 104 (89.4%) | 20.8% |
| Retained Wasm | Other 95% | 34 / 1,944 (1.75%) | 7.3% |

![Observed and duration-matched expected overlap for the slowest requests and remaining requests on both proxies.](assets/throttle-windows.svg)

The typical read window was 2.16 ms (median of per-proxy medians).
Per-proxy p95 window widths ranged from 2.38 to 2.85 ms. Clock-offset
bound widths ranged from 0.39 to 0.59 ms. All 93 retained tail hits
persisted across that uncertainty. Its other group ranged from 31 to 40
hits. The widest sampling gap was 22.23 ms in retained round three; all
rounds are included above. In the other seven retained batches, 84 of 91
tail requests and 24 of 1,701 other requests overlapped an update.

### Observer overhead and the release gate

The eight rounds ran four fresh proxies each, balancing both run position
and adjacent profile order. Each proxy had two workers, one CPU with the
original 100 ms quota period and four fresh-mTLS clients. We compared
sampling on and off for each profile within the same round. The overhead
comparison includes client interval collection and the separate sampler.

| Median sampled minus unsampled | Plain router | Retained Wasm |
| --- | ---: | ---: |
| Worker CPU per 272-exchange batch, including warmup | +4.28 ms | +10.47 ms |
| Timed exchanges per second | −8.94 | −16.96 |
| Timed p95 | +0.87 ms | −0.10 ms |

Retained p95 differences varied from −9.03 to +6.03 ms. Its sampled
throughput was lower in all eight rounds. Only the **sampling-off** pairs
score the release gate. The retained build added a median **6.75 ms** at
p95 and met the **2 ms target in 2 of 8 rounds**. The client and upstream
verified the expected bytes for all **8,192 timed exchanges**.

The next local comparison will split each exchange at TLS handshake
completion and measure which phase overlaps counter updates for the slow
cohort. This will narrow the timing evidence before changing the filter.

### Reproduce the throttle-window comparison

Use the [local Docker setup](phase2.md#integrated-build-benchmark) with
cgroup v2. The sampler joins the local proxy's PID namespace, uses the
Docker host cgroup namespace to locate the counter and runs with a
read-only root filesystem and all Linux capabilities dropped.

```sh
set -e
study="$PWD/tmp/throttle-window-replay"
mkdir -p "$study/source/tmp"
git archive 0ef06e4 | tar -x -C "$study/source"
(cd "$study/source" && bash scripts/build-wasm.sh --wakeup)
.tools/host-tests/bin/python "$study/source/scripts/benchmark-throttle-windows.py" \
  --queue-module "$study/source/dist/veilguard-wakeup.wasm" >"$study/results.json"
```

The runner verifies the module against the preceding scheduler-wait study.
The per-proxy aggregates are in `tests/host/throttle-windows.json`.
