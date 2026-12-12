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
identical-filter gaps were 0.65, 19.56 and 0.58 ms. Idle time alone does
not explain the variation. The next repeat on the same guest can
measure guest CPU usage during each timed window alongside the existing
Envoy worker counters to see how much CPU time other work consumes.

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

## Reproduce the comparison

Read the three checked-in records on any development machine.

```sh
python3 scripts/summarize-rate-sweep.py tests/host/release-controls.json
python3 scripts/summarize-rate-sweep.py tests/host/arm64-linux-release-controls.json
python3 scripts/summarize-rate-sweep.py tests/host/vmware-linux-release-controls.json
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
