# What does a pair of minimal Wasm filters cost?

A plain Envoy router and VeilGuard both terminate TLS. VeilGuard also invokes
two Wasm filters, checks identity and policy, holds headers, verifies body edits
and emits decisions. A third configuration helps measure how much extra worker
CPU appears when Envoy invokes two filters that immediately continue.

| Proxy | Filter work | Bytes expected at the upstream and client |
| --- | --- | --- |
| Plain router | Route the request | Original JSON |
| Minimal pair | Create an HTTP context per filter and continue request and response callbacks | Original JSON |
| VeilGuard | Run the retained enforcing pair with both detectors and decision logging | Exact redacted JSON |

The minimal pair is a Rust example in the local callback-probe package. It
uses the same two filter positions, distinct VM IDs and Proxy-Wasm SDK as
the enforcing pair. Each role increments a fixed counter when configured.
The benchmark checks both activation counters after each minimal-pair run.
Its request and response callbacks use no host calls to read or edit traffic.
The enforcing binary uses the application release profile. The controls use
the isolated probe's release profile with the same compiler and 16 MiB Wasm
memory ceiling.

## What the comparison measures

Each round used fresh proxies in default CPU placement, two workers, one CPU
with a 100 ms quota period, and 128 MiB of memory. Four clients sent 8 KiB JSON
on fresh HTTP/1.1 mutual-TLS connections. Each of the six possible orders of
the three proxies ran once. Worker CPU sums the scheduler runtime of the same
two worker threads over 16 warmups and 256 timed exchanges. End-to-end p95
and throughput use only the timed exchanges. The upstream checked the request
bytes and the client checked the response bytes for every profile.

A separate proxy ran the same minimal source compiled with per-callback
counters. Both roles received request and response headers and the final
body callback in each direction for all 272 exchanges. The ordinary minimal
module compiles out these counters. The runner checks the diagnostic and
ordinary module digests are distinct and that both scored roles activated.
Each role saw 544 request body callbacks and 551 response body callbacks.
These counts include the 272 final callbacks in each direction.

## What did the two filters add?

| Compared with the same round's plain router | Minimal pair | Enforcing pair |
| --- | ---: | ---: |
| Median extra worker CPU per 272-exchange batch | 10.3 ms | 71.2 ms |
| Range of extra worker CPU per batch | 0.5–23.4 ms | 66.9–76.0 ms |
| Median added p95 | 1.11 ms | 8.84 ms |
| Range of added p95 | 0.420–1.519 ms | 6.191–12.008 ms |
| Rounds within the 2 ms target | 6 / 6 | 0 / 6 |

Compared directly with the minimal pair in each round, VeilGuard used
52.6–71.0 ms more worker CPU per batch, with a median difference of
**58.7 ms** (about 216 µs per exchange). Each comparison takes the
within-round difference before calculating its median.

| Median across six rounds | Plain router | Minimal pair | Enforcing pair |
| --- | ---: | ---: | ---: |
| Worker CPU per batch | 380.0 ms | 390.7 ms | 450.7 ms |
| Cgroup throttled time per batch | 42.4 ms | 52.0 ms | 110.4 ms |
| Timed exchanges per second | 732 | 703 | 610 |

All **4,608 scored exchanges** passed, plus 256 timed exchanges on the
separate diagnostic proxy. The enforcing pair missed the release target
in every round. Invoking two filters accounts for a smaller CPU difference
on this fixture than running the complete enforcement path. That path also
changes buffering, callback scheduling and the bytes sent on the wire, so
the 58.7 ms difference cannot be assigned solely to Rust policy evaluation.

## Reproduce locally

Use the [local Docker setup](phase2.md#integrated-build-benchmark) with
cgroup v2. The revision below rebuilds all three measured binaries from a
fresh source tree, including the two probes in their isolated workspace.

```sh
set -e
study="$PWD/tmp/dispatch"
mkdir -p "$study/source/tmp"
git archive 02b4056 | tar -x -C "$study/source"
(cd "$study/source" && bash scripts/build-wasm.sh --wakeup && bash scripts/build-callback-probe.sh --dispatch)
.tools/host-tests/bin/python "$study/source/scripts/benchmark-dispatch.py" \
  --queue-module "$study/source/dist/veilguard-wakeup.wasm" >"$study/results.json"
```

The aggregate record in `tests/host/dispatch.json` contains module digests,
diagnostic callback counts for each role and direction, and the scored proxies
in measurement order.
