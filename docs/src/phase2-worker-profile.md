# Where do Envoy workers spend CPU time?

**TLS and cryptography accounted for the largest share of user-space
samples on both proxies.** With a full mutual TLS handshake for every
exchange, these functions accounted for **52.1%** of plain-router
samples and **41.7%** of VeilGuard samples. VeilGuard recorded more
TLS samples in seven of eight rounds. Its lower percentage reflects a
larger total sample count.

| Sampled instruction location | Plain router | VeilGuard | Median extra samples per round | Rounds higher with VeilGuard |
| --- | ---: | ---: | ---: | ---: |
| TLS and cryptography | 1,245 | 1,471 | +41.5 | 7/8 |
| Other named Envoy functions | 753 | 1,084 | +47 | 6/8 |
| Shared libraries | 83 | 311 | +29 | 8/8 |
| HTTP and routing | 143 | 208 | +10 | 6/8 |
| Network, buffers and events | 121 | 181 | +9 | 7/8 |
| Named Wasm runtime and host functions | 0 | 135 | +16 | 8/8 |
| Allocator | 36 | 106 | +7 | 8/8 |
| Logging | 1 | 23 | +3 | 7/8 |
| Unresolved mappings | 8 | 5 | −0.5 | 1/8 |
| **Total samples** | **2,390** | **3,524** | | |

![Shares of worker CPU samples by instruction location. TLS leads both profiles. Shared libraries rise from 3.5 percent on the router to 8.8 percent with VeilGuard.](assets/worker-profile.svg)

Shared libraries rose from **3.5% to 8.8%** of samples and had a higher
count under enforcement in all eight rounds. The next profile will
resolve those libraries and group samples by caller to distinguish work
initiated by the filter, HTTP stack, and TLS stack. The current profile
identifies the executing instruction and leaves its caller unknown.

## What did sampling change?

| Client or worker measurement | Plain router | VeilGuard |
| --- | ---: | ---: |
| Median on-minus-off client p95, within each proxy | +0.39 ms | +1.79 ms |
| Median on-minus-off worker CPU per exchange | −150.5 µs | +521.4 µs |

The negative router CPU difference illustrates the variation between
windows. These figures describe the observed on/off differences on this
workload. They include ordinary variation in addition to sampler cost.

With sampling **off**, VeilGuard added a median **12.64 ms** at client
p95, and **5 of 16** direct comparisons met +2 ms. With sampling **on**,
the median gap was **17.34 ms**, with **2 of 16** within target. The
Phase 2 latency gate remains open. Its uninstrumented release reference
stands at **7 of 16** first-window pairs. [Release reference](phase2-release-windows.md)

All **16,384 timed exchanges** passed request and response byte checks.
Including warmups, the runner verified **16,640 full handshakes** and
**16,640** expected request and response redaction events. The pilot
and preflight traffic is excluded from all counts above.

## How did the on/off comparison work?

Eight rounds each started a fresh plain router and a fresh enforcing
proxy in a local Docker lab. Each had two Envoy workers, one CPU of
quota per 100 ms and a 128 MiB memory limit. Four clients sent synthetic
8 KiB JSON over fresh HTTP/1.1 connections using full mutual TLS 1.3
handshakes. The upstream fixture checked each forwarded request, and the
clients checked each response.

After 16 warmups each proxy served four windows of 256 exchanges. In
half of the rounds the windows ran **off → on → on → off** and in the
other half **on → off → off → on**. Both proxies followed the same
sequence in each round. Proxy order and initial sampling state varied
independently. The windows shared workers, so each proxy served as its
own overhead control.

The helper attached a disabled Linux perf event to each worker. It
acknowledged the requested state before each client window and disabled
collection immediately afterward. The off windows measure traffic with
the collector attached and sampling disabled. Helper startup, symbol
lookup and profile decoding took place outside the client windows.
Worker CPU deltas bracketed the control acknowledgments as well as the
traffic. [Linux per-thread CPU events](https://man7.org/linux/man-pages/man2/perf_event_open.2.html)

The pilot checked that both workers supplied samples and that the
release binary resolved to expected HTTP or TLS functions. The scored
run checked both conditions again on every proxy. The profiler build
compared the release and debug binaries’ build ID, instruction-section
contents, file offset and load address. Envoy executed the pinned
release binary throughout.

## What does one sample mean?

At a target frequency of 199 Hz, the kernel recorded the instruction
pointer for a worker running in user space. The helper assigned each
sample to one component using the mapped binary and function name.
For example, recognized BoringSSL and TLS transport functions count
toward TLS, and recognized Proxy-Wasm and V8 functions count toward
the Wasm host/runtime. Only the instruction being executed receives
credit. Its caller and any requester waiting on another thread are
outside the measurement. Anonymous or unidentified executable mappings
have their own bucket. A small named Wasm share therefore leaves guest
work, allocator activity and work delegated to other libraries uncertain.

Each configuration received 4,096 sampled exchanges. The percentages
use the total sample count for that configuration. For the component
comparison, subtract the router count from the VeilGuard count within
each round and then take the median across rounds. Sample counts depend
on the kernel’s sampling cadence and are approximate measures of CPU
activity.

For overhead, subtract the median of a proxy’s two off-window p95s from
the median of its two on-window p95s. Report the median of those eight
round differences. For enforcement latency, subtract router p95 from
VeilGuard p95 at the same window position and sampling state. Count
direct gaps of at most +2 ms. The release gate uses the existing
first-window reference. [Release reference](phase2-release-windows.md)

## Reproduce locally

Read the checked-in aggregate record with

```sh
python3 scripts/summarize-rate-sweep.py tests/host/worker-profile.json
```

A fresh run needs an arm64 Linux Docker engine with per-thread
`cpu-clock:u` sampling and the
[host-test Python environment](phase1.md#reproduce-locally). The helper
shares only the target lab proxy’s PID namespace, uses a read-only root
filesystem and has networking disabled. It receives `PERFMON` and
`SYS_PTRACE` to sample the workers and read their mappings. Raw profiles
live in a private temporary filesystem inside the disposable helper.
The only profile data it returns are counts per component and the two
worker totals.

```sh
set -e
study="$PWD/tmp/worker-profile-replay"
mkdir -p "$study/retained" "$study/runner"
git archive 557ae48 | tar -x -C "$study/retained"
git archive 6fecfb1 | tar -x -C "$study/runner"
(cd "$study/retained" && bash scripts/build-wasm.sh --wakeup)
docker build --platform linux/arm64 -t veilguard-lab-cpu-profiler:matched \
  "$study/runner/tests/host/cpu-profile"
mkdir -p "$study/runner/tmp"
.tools/host-tests/bin/python "$study/runner/scripts/benchmark-worker-profile.py" \
  --retained "$study/retained/dist/veilguard-wakeup.wasm" >"$study/results.json"
python3 "$study/runner/scripts/summarize-rate-sweep.py" "$study/results.json"
```
