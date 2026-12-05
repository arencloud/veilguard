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

## What remains when the edit is known in advance?

The fixed-body control keeps the paired VeilGuard filters and changes how
the inspector obtains the replacement bytes. At configuration load, the
control evaluates the same compiled JSON policy on the 8 KiB synthetic
fixture in both directions. Both decisions must produce the expected edit.
The control keeps that input and output in the immutable configuration.
During traffic it accepts only the exact fixture on the benchmark route and
borrows the prepared output. The full evaluator parses each arriving body,
runs the detectors, applies the removal and validates the resulting JSON.

Both settings use identical route and identity checks, validate headers,
hold the recipient's headers, write the edited body, read it back, check
the deadline and pair approval, and emit the normal decision events. The
queue and watchdog run in both settings. A distinct pair-state value keeps
a fixed-body inspector from approving a full-policy holder at the same
revision. The fixed schema is opt-in in the local benchmark build.

### Wire checks before timing

On authenticated HTTP/2, each mode held a partial request while a second
stream completed. Only the complete request's headers reached the upstream.
Completing the first stream delivered its exact edited request and response.
Changing the removed value from `true` to `null` preserved the 8 KiB
length and the expected redacted output. The full policy accepted that
variation independently in both directions. The fixed control denied it.

With the replacement write withheld in a separate fault build, read-back
verification prevented release in both modes. A failed request write
delivered zero upstream headers. A failed response write allowed the
edited request to reach the upstream and withheld the original response
from the client. The retained ordinary binary also denied the lab-only schema.
The repeat run checked mixed pairs in both role orders. Although the policy
and revision matched, each mixed pair denied the request before any headers
reached the upstream.

### How to read the comparison

We ran the eight-round comparison twice, using the same binaries. Each round
started four fresh proxies under the original sustained profile. The two-worker
proxy had default CPU placement, a one-CPU quota
with a 100 ms period, and 128 MiB of memory. Four clients used fresh HTTP/1.1
mutual TLS. Each profile occupied each run position twice per study. Worker
CPU covers the 16 warmups and 256 timed exchanges per proxy. Added p95 is
the difference between a profile's timed p95 and the plain router's timed
p95 in the same round.

The experimental binary ran with the fixed schema in one proxy and normal
full policy in another. This same-binary comparison controls for compiler
and code layout differences between artifacts. The retained full-policy
binary was measured separately for the release criterion.

### Did precomputing the edit meet the latency target?

All **16,384 timed exchanges** delivered the expected request and response.
The retained build met the **2 ms added-p95 target in 1 of 16 rounds**.
Even with the replacement ready before traffic arrived, the fixed control
exceeded the target in 11 rounds.

| Compared with the same round's plain router | Rounds within 2 ms, first run | Rounds within 2 ms, repeat | Median added p95, all rounds | Median extra worker CPU per batch, all rounds |
| --- | ---: | ---: | ---: | ---: |
| Retained full policy | 0 / 8 | 1 / 8 | 4.19 ms | 79.0 ms |
| Same-binary full policy | 0 / 8 | 2 / 8 | 7.96 ms | 77.8 ms |
| Same-binary fixed edit | 2 / 8 | 3 / 8 | 7.10 ms | 71.2 ms |

Comparing the **full and fixed modes directly** within each round, the full
policy used more worker CPU in 11 of 16 rounds. The median difference per
272-exchange batch was 5.0 ms in the first run, 19.9 ms in the repeat and
12.2 ms across both. The median p95 difference changed sign between runs
(+2.61 ms and −0.53 ms). These figures combine JSON processing with the
other work and scheduling of each proxy.

The plain router itself used 380–410 ms of worker CPU per batch in the
first seven rounds and 975 ms in the eighth. Its repeat measurements
ranged from 379 to 1,144 ms. Both records retain every round. The next
experiment will measure how much worker time the pair spends holding and
releasing headers under the same traffic and quota. The fixed edit remains
a local diagnostic, and the Phase 2 latency gate stays open.

### Reproduce the fixed-body comparison

From the repository root, use the same local Docker and Python setup as
above. The runner checks the retained module against the earlier dispatch
record and performs the wire checks before scoring.

```sh
set -e
study="$PWD/tmp/fixed-body-replay"
mkdir -p "$study/baseline" "$study/source/tmp"
git archive 8ba0af4 | tar -x -C "$study/baseline"
git archive bb54709 | tar -x -C "$study/source"
(cd "$study/baseline" && bash scripts/build-wasm.sh --wakeup)
(cd "$study/source" && bash scripts/build-wasm.sh --fixed-body && bash scripts/build-wasm.sh --fixed-body-faults)
.tools/host-tests/bin/python "$study/source/scripts/benchmark-fixed-body.py" \
  --retained "$study/baseline/dist/veilguard-wakeup.wasm" \
  --control "$study/source/dist/veilguard-fixed-body.wasm" \
  --fault "$study/source/dist/veilguard-fixed-body-fault.wasm" >"$study/results.json"
```

The two records, `tests/host/fixed-body.json` and
`tests/host/fixed-body-repeat.json`, contain the three module digests,
the pinned Envoy image and the four proxies in run order for each round.
Clean builds from the two source snapshots reproduced all three recorded
module digests. Building the ordinary queue module from the newer snapshot
also reproduced the retained module byte for byte.

## What does holding headers until body approval cost?

The two experimental lanes run the same Wasm binary on the same route.
Both validate the authenticated peer, recognize the exact 8 KiB fixture,
write the same precomputed JSON edit, and read it back before forwarding
body bytes. Each emits one decision per direction. The difference is when
the recipient gets its headers and what the companion filter must do to
release them.

| When | Held headers | Early headers, local control |
| --- | --- | --- |
| Headers arrive | The companion pauses iteration and records where to send its wakeup. | The companion records that it forwarded headers and immediately continues. |
| Final body byte arrives | The inspector verifies the edit, records approval and notifies the companion. | The inspector verifies the same edit, records approval and emits the decision. |
| Recipient receives the message | The companion checks approval, abort state and deadline, resumes the stream and emits the decision. | The body follows the headers that have already crossed the boundary. |

### How we checked the boundary

On one authenticated HTTP/2 connection, a request missing its last byte
ran alongside an independent request that completed. The upstream counted
headers before reading any body. Only the early-header control delivered
the incomplete request's headers. Supplying the final byte completed the
exchange in both modes. Corrupting that byte denied the exchange in both.

For the other direction, the upstream flushed headers and all but the last
byte of the response, then waited for the test client to release that byte.
A second stream completed while the first was pending. The client saw
headers only in the early lane and zero body bytes in either lane. After
release it received the exact edited JSON in both. A separate response
with a different final fixture value failed verification in both modes. The
retained build denied the experimental schema. A mixed pair also denied
the request before upstream headers, in either role order.

### How to interpret the measurements

Each of two eight-round runs started four fresh proxies per round under the
same two-worker, one-CPU quota and default placement as the fixed-body
study. The repeat used binaries rebuilt from clean source snapshots. The
plain router forwarded the original synthetic fixture. The retained full
policy and both experimental modes delivered the edited bytes. Each run balanced
profile position and adjacent profile order. Worker CPU includes
16 warmups and 256 timed exchanges per proxy. Added p95 compares each
profile with the plain router in the same round.

The direct held-minus-early comparison measures the combined effect of
header ordering, queue notification, the companion's approval checks and
stream resumption. It also includes any resulting change to scheduling
and upstream connection timing. Only the retained full-policy lane is
scored against the release criterion. Early headers expose request or
response metadata before inspection finishes, even for a rejected body.

### Did forwarding headers early meet the target?

All **16,384 timed exchanges** delivered the expected bytes to both
recipients. The retained build met the **2 ms added-p95 target in 3 of
16 rounds**. Sending headers early met it in only two.

| Compared with the same round's plain router | Rounds within 2 ms, first run | Rounds within 2 ms, repeat | Median added p95 across 16 rounds | Median extra worker CPU per 272 exchanges |
| --- | ---: | ---: | ---: | ---: |
| Retained full policy | 1 / 8 | 2 / 8 | 4.96 ms | 71.5 ms |
| Fixed edit, held headers | 2 / 8 | 1 / 8 | 6.77 ms | 74.1 ms |
| Fixed edit, early headers | 1 / 8 | 1 / 8 | 6.38 ms | 64.4 ms |

Comparing the two fixed-edit modes directly within each round, the held
mode used more worker CPU in 14 of 16 rounds. Its median extra cost was
3.04 ms per batch in the first run and 12.77 ms in the repeat. Across
both runs it was **7.60 ms per batch**, about **28 µs per exchange**.

The latency difference was less consistent. Held-minus-early p95 ranged
from −11.21 to +10.34 ms. Its median was −0.65 ms in the first run and
+1.96 ms in the repeat. The early lane still added a median 6.38 ms at
p95 over the router. VeilGuard keeps the header hold. The next measurement
will time the original body read, edited body write and verification
read-back separately while preserving the complete enforcement path.

### Reproduce the header comparison

With the local Docker host and Python dependencies from the earlier study,
build the recorded source snapshots. The runner checks the retained digest
and runs the wire checks before scoring.

```sh
set -e
study="$PWD/tmp/header-hold-replay"
mkdir -p "$study/baseline" "$study/source/tmp"
git archive 207cf7b | tar -x -C "$study/baseline"
git archive 134f796 | tar -x -C "$study/source"
(cd "$study/baseline" && bash scripts/build-wasm.sh --wakeup)
(cd "$study/source" && bash scripts/build-wasm.sh --header-control)
.tools/host-tests/bin/python "$study/source/scripts/benchmark-header-hold.py" \
  --retained "$study/baseline/dist/veilguard-wakeup.wasm" \
  --control "$study/source/dist/veilguard-header-control.wasm" >"$study/results.json"
```

The public records in `tests/host/header-hold.json` and
`tests/host/header-hold-repeat.json` contain module digests, the pinned
Envoy image and aggregate measurements in run order. Both clean builds
reproduced the measured digests. The ordinary queue module also rebuilt
byte for byte at the benchmark commit.
