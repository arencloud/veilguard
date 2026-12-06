# What does it cost to cross from Wasm into Envoy?

The [worker CPU study](phase2-worker-cpu.md) found a gap between plain Envoy and
the paired filters after optimizing email detection. We measured four groups of
Proxy-Wasm SDK calls on the same sustained 8 KiB JSON workload and tested one
change to header validation.

## What the timers cover

| Group | Operations measured |
| --- | --- |
| Header and identity reads | Fetch a header map, fetch a field, read the peer identity or mutual-TLS connection properties. |
| Header writes | Set cache control and remove stale length and validator fields before an edit. |
| Body buffers | Read the input, write the approved representation and read it back in both directions. The subsequent byte comparison runs in guest code. |
| Approval state and queues | Read and write stream-local pairing properties and wake-up addresses. Register, resolve, enqueue and dequeue wake-up hints. |

Only the diagnostic build times these calls. Each timer brackets one SDK
operation, including any copying done inside it. Each VM periodically emits
four counts, four accumulated durations and a count of invalid intervals.
The runner accepts complete batches with both decisions for every exchange,
six body calls per exchange and valid clocks. The diagnostic records contain
no field values, identities, payloads or stream IDs.

Elapsed time can include scheduling delays and clock overhead. The worker CPU
counter measures both proxy workers across the entire batch. Subtracting these
two measurements would mix different clocks and different scopes.

## One header snapshot per filter and direction

Both the inspector and the holder already needed the full header map. Each
also looked up content type, encoding and length individually. The JSON
removal path now validates those fields from the same header snapshot as
the signature, range, trailer and response-status checks. It denies encoded
representations, missing or duplicate media types, and malformed, over-limit
or conflicting lengths. Equal repeated lengths agree. Each filter still
checks peer identity at request admission.

## Results on the sustained profile

Each cell below is the median of four batch averages per exchange. Counts and
elapsed time include all 272 exchanges per proxy, including 16 warmups. Each
round used a new local fixture, four fresh-mTLS clients, two workers, 128 MiB
and the original one-CPU limit with a 100 ms quota period.

| SDK operations | Previous calls | Trial calls | Previous elapsed | Trial elapsed |
| --- | ---: | ---: | ---: | ---: |
| Header and identity reads | 24 | 12 | 45.19 µs | 35.60 µs |
| Header writes | 13 | 13 | 8.51 µs | 9.02 µs |
| Body buffers | 6 | 6 | 9.82 µs | 10.09 µs |
| Approval state and queues | 32.10 | 32.11 | 44.92 µs | 43.74 µs |

For the release comparison, the ordinary binaries ran alongside the plain
router in the same four rounds, one fresh proxy at a time. Values below are
added p95 over that round's router for the 256 timed exchanges.

| Ordinary build | Round 1 | Round 2 | Round 3 | Round 4 | Within 2 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Previous JSON header checks | 11.680 ms | 11.117 ms | 6.670 ms | 0.163 ms | 1 / 4 |
| Single header snapshot | 2.017 ms | 10.653 ms | 0.335 ms | 7.600 ms | 1 / 4 |

The trial used less worker CPU than the previous build in two rounds and
more in two. Removing twelve calls saved about 9.6 µs of measured header
read time on this fixture. A consistent reduction in whole-worker CPU remains
unproven. Approval-state and queue operations now have the largest measured
elapsed total of the four groups.

All 8,192 timed exchanges passed across the before and after studies. Module
digests, per-round worker CPU, p95 and diagnostic counters are recorded in
`tests/host/hostcall-baseline.json` and `tests/host/hostcall-comparison.json`.
The four-attachment mesh qualification applies to its earlier pinned build.

On authenticated local Envoy the trial passed request and response redaction.
Six rejected requests delivered zero upstream headers. Concurrent HTTP/2
editing, split-input denial and recovery after cancellation also passed.

The [approval study](phase2-approval.md) separates live state reads and
writes, abort checks, queue work and guest record preparation.

## Reproduce locally

Use the [local Docker setup](phase2-latency.md#reproduce-the-router-control).
Build the previous ordinary module and its instrumented counterpart from the
revisions below, then build the header-snapshot trial from its measured revision.

```sh
set -e
mkdir -p tmp/hostcall-study/ordinary tmp/hostcall-study/instrumented tmp/hostcall-study/header-trial
git archive 28287ca | tar -x -C tmp/hostcall-study/ordinary
git archive 0d90a17 | tar -x -C tmp/hostcall-study/instrumented
git archive f175b55 | tar -x -C tmp/hostcall-study/header-trial
(cd tmp/hostcall-study/ordinary && bash scripts/build-wasm.sh --wakeup)
(cd tmp/hostcall-study/instrumented && bash scripts/build-wasm.sh --hostcalls)
(cd tmp/hostcall-study/header-trial && bash scripts/build-wasm.sh --wakeup && bash scripts/build-wasm.sh --hostcalls)
trial=tmp/hostcall-study/header-trial/dist
baseline=tmp/hostcall-study/ordinary/dist/veilguard-wakeup.wasm
runner=scripts/benchmark-hostcalls.py
.tools/host-tests/bin/python "$runner" --baseline "$baseline" \
  --diagnostic tmp/hostcall-study/instrumented/dist/veilguard-hostcalls.wasm
.tools/host-tests/bin/python "$runner" --baseline "$baseline" \
  --diagnostic "$trial/veilguard-hostcalls.wasm" --trial "$trial/veilguard-wakeup.wasm"
```

## Can the inspector skip writes for absent headers?

The retained build issued six removal calls in each direction and set
`Cache-Control: no-store` on the response. The trial uses the validated
header snapshot to record which of those six names are present. The inspector
removes each present name once while it owns the map. A map read failure or
an unsupported representation still denies the message. The inspector sets
response cache control before evaluating the body, even when the original
map has no stale validators.

The local mutual-TLS test sent two differently cased copies of each of
`ETag`, `Digest`, `Content-Digest`, `Repr-Digest` and `Content-MD5` in
both directions. The recipients checked that every copy disappeared, an
unrelated field survived, and the edited body arrived with valid framing.
A pre-existing public cache directive became a single `no-store`. Six
rejected requests delivered zero upstream headers. HTTP/2 isolation and
cancellation recovery, failed edits, deadline checks, and single-role binary
rollback also passed locally.

### Results and decision

The diagnostic build issued **three header writes per exchange** on the
8 KiB fixture. It removed the length in each direction and set the response
cache directive. The retained build issued 13. Measured header-write time fell
from 8.97 µs to 4.03 µs per exchange. These figures are medians of batch
averages including warmup. The retained diagnostic comes from the earlier
`approval-retained.json` study. Both ordinary builds ran alongside a fresh
router in each of the eight new rounds.

| Ordinary build | Added p95 over the same round's router (ms), in run order | Median added p95 | Rounds within 2 ms |
| --- | --- | ---: | ---: |
| Retained | 0.120, 8.064, 7.052, 8.990, 4.943, 3.633, 11.188, 5.580 | 6.32 ms | 1 / 8 |
| Selective removal | 7.666, 10.333, 6.456, 10.567, 5.005, 6.564, 7.522, 5.335 | 7.04 ms | 0 / 8 |

The trial used more worker CPU in six rounds and less in two. Its median
within-round increase was 3.41 ms per batch of 272 exchanges. It lowered
p95 in three rounds. We retained the original removal path. The trial is
available at `3aea713`, and the repeated-validator wire test stays in the
host suite. The original two-worker release gate remains open.

All 8,192 timed exchanges passed across the router, two ordinary modules
and diagnostic module. Each proxy had two workers, the default CPU placement,
a one-CPU quota with a 100 ms period, and 128 MiB of memory. Each profile
occupied every run position twice. The fixture and client checked the
request and response bytes on fresh mutual-TLS connections. Per-round CPU,
latency, throughput, throttling and diagnostic counters are recorded in
`tests/host/header-writes.json`.

### Reproduce the header-write trial

Use the [local Docker setup](phase2.md#integrated-build-benchmark). The
ordinary baseline comes from the revision used in the dispatch comparison.
The benchmark verifies its digest against the retained-build record.

```sh
set -e
study="$PWD/tmp/header-write-replay"
mkdir -p "$study/baseline" "$study/trial/tmp"
git archive d7577eb | tar -x -C "$study/baseline"
git archive 3aea713 | tar -x -C "$study/trial"
(cd "$study/baseline" && bash scripts/build-wasm.sh --wakeup)
for variant in wakeup hostcalls wakeup-faults; do
  (cd "$study/trial" && bash scripts/build-wasm.sh "--$variant")
done
baseline="$study/baseline/dist/veilguard-wakeup.wasm"
trial="$study/trial/dist"
envoy=$(python3 -c 'import json; print(json.load(open("tests/host/approval-retained.json"))["envoy_image"])')
.tools/host-tests/bin/python "$study/trial/scripts/test-policy-host.py" \
  --variant wakeup --rollback-module "$baseline" --image "$envoy"
.tools/host-tests/bin/python "$study/trial/scripts/benchmark-hostcalls.py" --header-writes \
  --baseline "$baseline" --trial "$trial/veilguard-wakeup.wasm" \
  --diagnostic "$trial/veilguard-hostcalls.wasm" >"$study/results.json"
```

## Which body-buffer operation takes the most time?

On the retained JSON path the inspector makes three SDK calls per direction.
It reads the original buffer at end of stream, writes the approved edit, then
reads up to the original length so it can detect trailing bytes. The byte
comparison, deadline check and approval come after the verification read.
The diagnostic times each call at its call site, so the two reads can be
distinguished even when their SDK arguments match.

Each VM keeps separate fixed counters and elapsed nanoseconds for requests
and responses. A fourth measurement in each direction reads the clock twice
around an empty operation. This gives a reference for the cost and resolution
of timing short calls. The table uses the observed intervals without
subtracting that reference. The timers cover the SDK operation, including
buffer allocation or copying inside it. JSON evaluation, the comparison
of the returned bytes, and resuming the stream are outside the intervals.

The study ran all six orders of three profiles on fresh proxies. Each used
two workers, one CPU with a 100 ms quota period, 128 MiB of memory and four
clients establishing fresh mutual TLS. The upstream checked the request
body and the client checked the response body. The runner required exactly
272 successful redaction decisions per direction on the diagnostic proxy
and 272 intervals in every timing group, including warmup. It rejected
invalid clock intervals and incomplete counts. Only the ordinary retained
build and the plain router contributed to the release comparison.

### Results on the 8 KiB JSON fixture

The original read was the slowest of the three operations in both directions
in **all six rounds**. The verification read had the lowest median time
in both directions. Values below are medians of the six batch averages.
For the exchange column we summed the request and response times within each
round before taking the median.

| Elapsed time per operation | Request | Response | Both directions per exchange |
| --- | ---: | ---: | ---: |
| Read original body | 2.18 µs | 2.25 µs | 4.59 µs |
| Write edited body | 1.32 µs | 1.33 µs | 2.62 µs |
| Read back edited body | 1.09 µs | 1.12 µs | 2.21 µs |
| All three operations | 4.57 µs | 4.71 µs | **9.41 µs** |
| Empty clock interval, measured separately | 0.125 µs | 0.112 µs | 0.244 µs |

Across rounds, the six body calls together ranged from 9.19 to 9.72 µs
per exchange on average. These batch averages cannot identify how much
time a particular slow exchange spent inside a call.

All **4,608 timed exchanges** passed. The ordinary retained build added
1.278, 12.360, 1.190, 5.495, 6.835 and −0.079 ms at p95 relative to the
same round's router. Its median added p95 was **3.39 ms**, with **3 of 6
rounds** within the 2 ms target. Its median extra worker CPU was 79.26 ms
per 272-exchange batch. Worker CPU and the diagnostic's elapsed times use
different clocks.

VeilGuard keeps all three buffer operations. Read-back verifies the bytes
that Envoy will forward, and it had the smallest measured cost here. The
next study will collect the worker scheduler's runnable wait time alongside
worker CPU and cgroup throttling for the ordinary build and router under
the same quota.

### Reproduce the body-buffer study

From the repository root, with the local Docker and Python setup used above:

```sh
set -e
study="$PWD/tmp/body-timing-replay"
mkdir -p "$study/source/tmp"
git archive f43ba3c | tar -x -C "$study/source"
(cd "$study/source" && bash scripts/build-wasm.sh --wakeup && bash scripts/build-wasm.sh --body-timing)
.tools/host-tests/bin/python "$study/source/scripts/benchmark-hostcalls.py" --body-buffers \
  --baseline "$study/source/dist/veilguard-wakeup.wasm" \
  --diagnostic "$study/source/dist/veilguard-body-timing.wasm" >"$study/results.json"
```

The runner verifies the retained module against the preceding header-hold
study. The aggregate record in `tests/host/body-timing.json` includes the
image and module digests, the order of the proxies, and each round's timing
totals and call counts. Clean builds from the benchmark commit reproduced
both measured binaries byte for byte.
