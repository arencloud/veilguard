# Phase 2 · Remove a field before forwarding JSON

**Implementation plan from v0.1.0 · target 0.2.0**

The first user-visible result is a synthetic API response whose permitted fields reach the caller and whose protected field never does. For an authenticated request to the exact path `/demo`, configure a response rule that removes `/customer/email`. The recipient should see the following JSON values. Whitespace and object member order are immaterial.

| Input | Expected recipient body |
| --- | --- |
| `{"customer":{"name":"Example","email":"demo@example.invalid"},"count":2}` | `{"customer":{"name":"Example"},"count":2}` |
| Same response with a second decoded `email` key | Fixed denial or reset before original headers or bytes reach the caller |
| Same response with a prohibited marker in the field selected for removal | Denial, because block rules inspect the original message and take precedence |

The roadmap calls for the same engine to process requests and responses. This response example is the first slice. The release gate covers both directions. See the [policy contract](policy.md), [inspection lifecycle](inspection.md), and [Phase 1 evidence](phase1.md).

## First engineering question

In v0.1.0, `Stream::progress` checks the final fixture length, `Stream::finish` compares its bytes, and the paired adapter publishes approval after a match. A redaction needs a stronger condition. Approval must mean that the host buffer already contains the complete validated output and the outgoing headers can safely describe it. The inspector has already passed headers to the holder when its body callback runs. Header edits must occur in a callback that owns the relevant header map. See ADR-003, ADR-007 and ADR-011 in the [decision record](decisions.md).

Start on the pinned local Envoy host with a fixed synthetic replacement shorter than the input. Use the existing pair and a recipient that records header arrival separately from body completion. Check the actual body and HTTP framing for fixed-length and chunked HTTP/1 and for HTTP/2 in both directions. Exercise stale Content-Length, ETag and digest headers, a failed replacement, and a deadline reached just before approval. The holder may release once all edits succeed. If either direction cannot meet that condition, record the failing case and keep that direction closed. This experiment needs only stock host APIs.

## Local replacement result · 2026-11-29

Step 1 passed on the pinned stock Envoy 1.40.2 host. The opt-in Rust build accepts
the exact synthetic input in the table and writes the shorter output to the host
buffer. The inspector removes Content-Length, ETag and digest fields during its
header callback. At end of body it checks the original bytes, writes the
replacement, reads it back, and checks the deadline before publishing approval.
The companion holds headers through this sequence.

The upstream fixture reads the forwarded request using its actual HTTP framing.
It produces the expected response only when it receives the exact edited request
and the stale validators are absent. The client independently checks the edited
response. Fixed-length and chunked HTTP/1 passed in both directions, as did
HTTP/2 from the client through the filter (the fixture speaks HTTP/1). A
separate HTTP/1 run used mandatory client mutual TLS.

On HTTP/2, pending and rejected requests left the recipient header counter
unchanged. The probe also observed denial on an invalid response and recovery
on a subsequent stream. A separate fault build withheld the buffer write or
expired the deadline immediately after write verification. In each direction
the failed edit denied before any protected headers or body reached that
direction's recipient.

To reproduce from the repository root, use the Python environment from the
[local host setup](phase1.md#reproduce-locally) and a running Docker engine.

```sh
bash scripts/build-wasm.sh --replacement-probe
bash scripts/build-wasm.sh --replacement-probe-faults
.tools/host-tests/bin/python scripts/test-replacement-host.py \
  --image envoyproxy/envoy@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb
```

The test-only guest schema is `phase2.replacement-probe`. Its exact-byte match
isolates the host operation. The policy-driven mode below uses the same verified host operations.

## Compile and compare policies

Both roles now compile the [same removal policy format](policy.md) when the
paired module loads its configuration. Each stream retains a reference to the
configuration it started with. The request inspector places the policy fingerprint
in the existing stream-local pair binding. The holder compares the binding
before making a release decision.

For this rehearsal, use the existing WasmPlugin `spec.pluginConfig` with guest
schema `phase2.compiler-alpha1`, `mode: compile_only`, `direction: both` and
`acknowledge_lab_only: true`. Supply the JSON policy as the nested `policy`
object, configure the existing required pair settings for each role, and require
the trusted peer identity appropriate to the listener. The outer and inner
`max_body_bytes` must match. The complete serialized guest configuration,
including the nested policy, must fit within 4,096 bytes.

| Authenticated request on stock Envoy | Client observation | Synthetic upstream |
| --- | --- | --- |
| Front and back compiled matching rules | Denied with `policy-compiled` | Zero request headers |
| Back selected a different field under the same revision | Denied with `pair-mismatch` | Zero request headers |
| Back received overlapping removal pointers | Denied | Zero request headers |

Run the experiment with the [local host setup](phase1.md#reproduce-locally)
and a running Docker engine.

```sh
bash scripts/build-wasm.sh --paired
bash scripts/build-wasm.sh --paired-faults
.tools/host-tests/bin/python scripts/test-policy-host.py \
  --image envoyproxy/envoy@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb
```

## JSON field removal on stock Envoy · 2026-12-02

The paired module accepts `schema_version: phase2.removal-alpha1` with
`mode: json_removal` inside the existing WasmPlugin configuration. For the
book's sample policy, set `direction: response`. A GET to `/demo` then goes
upstream normally. The response inspector applies the compiled selectors and
the holder releases the response after the edited buffer passes read-back
verification and the deadline check. Both roles require the same policy and
authenticated peer contract as the compiler rehearsal.

Choose `direction: request` for request rules, or `both` for rules in both
directions. The declared directions must agree with the policy. Each protected
direction needs a rule on the requested path. Scope uses the path visible to
Envoy at the filter, with the query discarded. This alpha profile accepts GET
and POST and requires a complete JSON body in each protected direction.
Protected responses require HTTP 200. The filter rejects encoded bodies, HTTP
signature fields, partial representations and trailers on protected messages.
It removes the old length and digest validators and sets edited responses to
`Cache-Control: no-store`. The [policy chapter](policy.md) defines parser limits
and offline simulation.

| Synthetic case on a mandatory mutual-TLS listener | Observed result |
| --- | --- |
| GET `/demo` with an escaped spelling of the selected field | Client received the surviving name and the exact integer `9007199254740993`. |
| GET `/demo` with duplicate decoded keys in the response | A wire reader retained bytes received before closure. Neither original protected headers nor body arrived. |
| POST with request and response rules, fixed-length and chunked request inputs | The upstream verified the edited request and absent stale validators. The client verified the edited response. |
| Duplicate key inside a removed request field, missing field, unmatched path, signature header, encoding or range | All six requests returned 403. The upstream header count stayed unchanged. |

Run the same `scripts/test-policy-host.py` command above to exercise both the
compiler and removal modes on synthetic stock-Envoy traffic. The mesh run
below exercises the same guest through the platform's WasmPlugin API.

## Detector acceptance on stock Envoy

The same 16 synthetic cases ran through the Rust body engine, native CLI and a
mandatory mutual-TLS proxy. For each permitted request, the upstream checked
the exact edited bytes. For each denied request, its header counter stayed
unchanged. Cases cover decoded escapes, member names, nested removed values,
retained values, length boundaries and near misses.

A separate chunked request split a mailbox immediately after its `@`. The
upstream saw zero headers before the second chunk and after the final 403.
For a response containing a PKCS #8 opening marker in the field selected for
removal, the client saw neither protected headers nor body bytes before close.
A subsequent clean response succeeded. Simulation output contained only its
fixed decision and the synthetic canary was absent from captured proxy logs.
Peers with different detector lists under the same revision denied the request
before it reached the upstream. The [policy chapter](policy.md#block-a-match-before-removal) describes the
supported patterns and how to enable them.

## Decision events on stock Envoy

The 16-case corpus also compared each native simulation event with the event
captured from the paired filters. A successful request and response produced
one `fields_removed` record per direction. A detector hit, duplicate decoded
key or peer mismatch produced a single block with the corresponding reason.
The fault build withheld a buffer write and expired the deadline immediately
after write verification. In each direction the protected recipient saw no
original headers or bytes, and the proxy emitted only the block decision.
An incomplete request that stalled between chunks also produced a single
`timeout` event and left the upstream header count unchanged. Captured guest
records matched the four-field schema. Synthetic body, header,
policy and identity canaries were absent from the proxy diagnostics.

The [operations chapter](operations.md#useful-telemetry-without-payloads)
defines each reason and the event's delivery boundary.

## Authenticated mesh qualification · 2026-12-03

The same digest-pinned candidate ran through two standard
`extensions.istio.io/v1alpha1` WasmPlugins on each attachment. The table counts
successful exchanges in three consecutive proxy generations. In the middle
generation, the upstream checked the edited request before returning a response,
and the client checked the edited response.

| Attachment | v0.1.0 before upgrade | Edited by candidate | v0.1.0 after rollback |
| --- | ---: | ---: | ---: |
| Inbound sidecar | 32/32 | 32/32 | 32/32 |
| Mutual-TLS ingress gateway | 32/32 | 32/32 | 32/32 |
| Egress gateway hop | 32/32 | 32/32 | 32/32 |
| Service-targeted ambient waypoint | 32/32 | 32/32 | 32/32 |

Both proxy workers saw traffic in every generation. Each candidate batch
included 31 resumed TLS 1.3 sessions. On every attachment, two rejected requests
delivered zero headers to the upstream, and two rejected responses delivered
zero protected headers or body bytes to the client. The egress result covers
the inspected gateway hop. The ambient result covers traffic enrolled at a
waypoint with authenticated HBONE.

On each attachment, a single HTTP/2 connection kept a partial request open while
a second stream received its edited response. Completing the first stream with
a detector match split across DATA frames caused a denial. A response-side
match was also withheld. After cancellation of another partial request, the
next stream succeeded. The runner verified HTTP/2 at the application listener
and reconciled the upstream header count for the entire sequence.

Cleanup removed the owned lab resources and verified the recorded WasmPlugin
CRD and control-plane specifications. The aggregate below identifies the OCI
image and both Wasm modules by digest.

<details>
<summary>View the synthetic acceptance record</summary>

```json
{{#include ../../tests/mesh/phase2-acceptance.json}}
```

</details>

## Reproduce the mesh qualification

Use the [authenticated lab prerequisites and private settings](mesh-acceptance.md).
The `phase2_auth` stage uses the public module pins in
`tests/mesh/phase2-candidate.json` and `deploy/istio/phase1-paired-artifact.json`.
Use a fresh private directory for each run. Setup creates isolated resources
behind deny policies, including a two-worker proxy for each attachment.

```sh
set -e
cargo build --locked -p veilguard-cli
python3 scripts/test-mesh.py --private-dir tmp/my-phase2-lab \
  --settings tmp/my-settings.local.json --stage prepare
cleanup() {
  python3 scripts/test-mesh.py --private-dir tmp/my-phase2-lab \
    --stage cleanup --acknowledge-isolated-lab
}
trap cleanup EXIT
for stage in setup raw_client admission_setup phase2_auth phase2_http2; do
  python3 scripts/test-mesh.py --private-dir tmp/my-phase2-lab \
    --stage "$stage" --acknowledge-isolated-lab
done
cleanup
trap - EXIT
python3 scripts/phase2-results.py --private-dir tmp/my-phase2-lab
```

The runner installs the released pair, upgrades to the candidate, then rolls
back to the pinned release. At each change it verifies the independent network
barrier, replaces the proxy process, checks both cached modules and both active
guest configurations, seals admission, and reopens the authenticated path.
Thirty-two new connections test each active generation. Application-listener
counters establish activity on both workers, and the client checks TLS session
resumption. In the candidate generation, the fixture returns a successful
response only after receiving the expected edited request. The client then
compares the complete edited response. The negative cases exercise a detector
hit and a duplicate key on requests, and a detector hit and a missing required
selector on responses. Full settings, identities and proxy dumps stay in the
ignored private directory.

## Integrated build benchmark

The pinned local Envoy host ran four clients on fresh HTTP/1.1 mutual-TLS
connections, with two proxy workers, one CPU and a 128 MiB container limit.
Each row used a fresh proxy, 16 warmup requests and 256 timed requests. The
upstream checked the exact request representation and the client checked the
response. All 1,792 measured requests succeeded. Both directions used the
candidate's email and private-key-marker detectors, required field removal
and local decision logging. The larger cases retained a long synthetic string.

| Original body | Proxy | Median | p95 | Requests/s | Envoy peak RSS | Container peak |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 30 B | Router | 5.21 ms | 8.07 ms | 667.2 | 67.5 MiB | 27.1 MiB |
| 30 B | Phase 1 release | 21.74 ms | 24.53 ms | 181.4 | 108.4 MiB | 55.7 MiB |
| 30 B | Phase 2 candidate | 21.35 ms | 24.16 ms | 184.4 | 128.7 MiB | 76.5 MiB |
| 8 KiB | Router | 4.92 ms | 8.44 ms | 698.5 | 65.4 MiB | 25.6 MiB |
| 8 KiB | Phase 2 candidate | 21.18 ms | 24.61 ms | 185.3 | 123.2 MiB | 70.8 MiB |
| 64 KiB | Router | 6.58 ms | 11.95 ms | 547.3 | 69.6 MiB | 31.7 MiB |
| 64 KiB | Phase 2 candidate | 21.57 ms | 25.36 ms | 182.1 | 126.4 MiB | 75.4 MiB |

At 30 bytes the candidate's p95 was within 0.4 ms of the released Phase 1
pair in this run. Its container peak increased by 20.9 MiB. Phase 1 measured
only latency and throughput in its original report, so the memory comparison
uses a fresh run of the digest-verified release. At 8 KiB the candidate added
16.17 ms over the same-size router, exceeding the project's 2 ms p95 target.
The comparison includes scheduling, the paired holder's polling interval,
parsing, editing and logging. It does not isolate parser cost.

The 64 KiB candidate required a 64 KiB listener buffer. The original host
profile's 8 KiB buffer denied this workload. Both sides of the 64 KiB comparison
used the larger buffer. Envoy RSS is the process high-water mark, while the
container peak comes from the kernel's cgroup memory counter. Shared pages
can appear in process RSS without being charged to that cgroup. These are local
measurements under a declared load. The machine-readable results, including
p99 and the exact module digests, are in `tests/mesh/phase2-benchmark.json`.

Reproduce from the repository root with the Phase 1 paired Wasm downloaded
from the v0.1.0 release and the Phase 2 guest extracted from the qualified OCI
image. The commands below copy the module out of a disposable container. The
runner checks both module hashes before measuring.

```sh
mkdir -p tmp/holder-bench
image=$(python3 -c 'import json; print(json.load(open("tests/mesh/phase2-candidate.json"))["image"])')
container=$(docker create --platform linux/amd64 "$image" /plugin.wasm)
docker cp "$container:/plugin.wasm" tmp/holder-bench/qualified.wasm
docker rm "$container"
.tools/host-tests/bin/python scripts/benchmark-phase2.py \
  --phase2-module tmp/holder-bench/qualified.wasm \
  --phase1-module path/to/v0.1.0/veilguard-paired.wasm \
  --image envoyproxy/envoy@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb
```

## Where the holder spends time

This local experiment uses the 8 KiB profile above. Four fresh proxy starts
per variant rotate the run order. Each start processes 16 warmups and 256 timed
requests. The fixture checks the edited request before returning a response,
and the client checks the edited response. For the idle CPU estimate, the harness samples cgroup CPU usage around a
two-second sleep. Counter reads add some overhead. A separate counter covers
the warmups and timed load.

Separate instrumented binaries time the Rust policy evaluation call and the
interval from just before publishing approval to just before calling resume.
The second interval includes host calls and worker scheduling. Each direction
contributes 256 post-warmup samples. The log contains the direction, the two
durations and whether the timer or queue triggered the check. The checked-in
report contains aggregates.

With the 10 ms timer, the p95 request took 36 µs in policy evaluation and
9.44 ms waiting for release. The response took 30 µs and 11.12 ms respectively.

| Release mechanism | Request wait p95 | Response wait p95 | Added end-to-end p95 by round (ms) | Idle CPU | Peak container memory |
| --- | ---: | ---: | --- | ---: | ---: |
| Qualified pair, 10 ms timer | 9.44 ms | 11.12 ms | 16.02 / 24.10 / 21.88 / 17.75 | 5.7% | 76.0 MiB |
| Local pair, 1 ms timer | 1.32 ms | 1.70 ms | 2.68 / 0.91 / 2.74 / 1.87 | 10.0% | 75.0 MiB |
| Local pair, queue and 10 ms fallback | 0.14–0.19 ms | 0.21–0.30 ms | 0.12 / 6.84 / 0.11 / 2.64 | 5.0% | 71.9 MiB |

End-to-end columns compare uninstrumented pairs with the router in the same
round. The wait columns use separate timing builds of each mechanism. CPU and
memory are medians over four starts. Across 22 runs all 5,632 timed requests
succeeded. Both prototypes met the 2 ms target in two of four rounds. The queue
showed a short release interval across four instrumented starts. Those starts
do not identify the cause of the slower end-to-end rounds. Raw per-run
aggregates and module digests are in `tests/host/holder-benchmark.json`.

The queue prototype posts a holder context ID after a successful edit. On
delivery, the holder selects the live context, checks the stream-local approval
against its own policy binding, and checks abort state and its deadline.
The ordinary 10 ms timer still enforces timeouts and picks up missed hints.
Each worker's root registers lazily on its first live holder. A host-provided
connection counter selects a starting slot in a pool of 64 queue names per
role and VM ID. The guest discards the counter after registration. An unavailable
counter or a full pool leaves that root on the normal timer. Concurrent
registration can redirect hints to a different worker. The receiver can only
release a locally held, independently approved stream. Queue ownership through
hot reload remains a qualification question.
[Proxy-Wasm host queue implementation](https://github.com/proxy-wasm/proxy-wasm-cpp-host/blob/main/src/shared_queue.cc)

Both prototypes passed local request and response denial, failed edits, expired
deadlines, HTTP/2 stream isolation and cancellation recovery. In a separate
fault run the queue holder observed two premature callbacks while a request
body was incomplete. The recipient got zero headers. After the valid edit,
the regular timer released the request despite the missing final notification.

The mesh record above covers the original 10 ms polling build. The queue build
has its own [four-attachment qualification record](phase2-latency.md#mesh-qualification-of-the-queue-build).
The local [latency study](phase2-latency.md) explains how the two builds spent
their time on fresh TLS connections.
The [approval study](phase2-approval.md) records the local decision to retain
per-stream record construction and the single-role binary rollback checks.

To reproduce, extract the qualified module as shown above and use the same local Docker setup.

```sh
set -e
for variant in timing fast-poll fast-poll-timing wakeup wakeup-timing; do
  bash scripts/build-wasm.sh "--$variant"
done
envoy=envoyproxy/envoy@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb
.tools/host-tests/bin/python scripts/benchmark-holder.py \
  --qualified-module tmp/holder-bench/qualified.wasm --image "$envoy"
for variant in fast-poll wakeup; do
  bash scripts/build-wasm.sh "--$variant-faults"
  .tools/host-tests/bin/python scripts/test-policy-host.py --variant "$variant" --image "$envoy"
done
```

## Development sequence

| Step | Implementation | Evidence before proceeding |
| --- | --- | --- |
| 1. Prove replacement | Run the host experiment above before generalizing the Wasm fixture state machine. Preserve the v0.1.0 lab schemas as explicit compatibility cases. | An independent recipient sees the exact approved representation. Failed changes expose zero original headers or bytes to the protected recipient. |
| 2. Compile policy | Define the first versioned guest policy inside the existing WasmPlugin `spec.pluginConfig`. Compile exact path, direction, media type, default block, limits and JSON Pointer edits into an immutable snapshot. Bind both roles to the complete effective policy including rule contents. | Reject unknown fields, unsupported versions, conflicting edits and invalid limits. Changing a rule while reusing a revision must cause mismatched peers to deny. Pin in-flight streams across reloads. |
| 3. Inspect and edit in Rust | Share one pure engine across the CLI and Wasm. Check byte, depth, node, finding, work and output limits during processing. Reject duplicate decoded keys at every depth before inserting into a map. Evaluate block rules on decoded original data, apply removals against original positions, then serialize and validate bounded output. | Test escaped keys and pointer segments, overlapping paths, missing required members, descending array removals, malformed UTF-8, trailing input and limits at and beyond the boundary. Preserve permitted values and types, including supported numeric precision. Deny unsupported numbers without rounding. |
| 4. Add detection and simulation | Implement a bounded private-key marker rule and a first identifier detector. Start with a documented ASCII email subset and reserved synthetic domains. Add offline policy validation and simulation to the CLI. Emit a closed event with fixed action, direction and reason categories. | Publish positive, negative and near-match synthetic cases with expected outcomes and coverage limits. Assert native/Wasm decision and transformed-output parity. Capture CLI output, guest diagnostics and events on success and failure and check for synthetic canaries. |
| 5. Accept the integrated build | Exercise the new guest policy through both authenticated filters. Reuse the v0.1.0 enrollment, identity, maintenance and rollback procedures. Measure baseline versus transformation on declared body sizes and concurrency. | Pass the matrix below, record exact module and OCI hashes, update the book and changelog, and publish only reviewed aggregate measurements. |

For the alpha policy, use the existing deny-on-invalid-update behavior for new streams while previously admitted streams finish against their captured snapshot. An operator rolling back restores compatible policy and module pins together under the verified maintenance barrier. A validity window for retaining an older policy would require explicit semantics and tests before adoption. See ADR-005, ADR-007 and ADR-014.

## Acceptance for 0.2.0

- **Semantic parity.** Run the same synthetic corpus through the native engine and the Wasm path. Compare the effective action, fixed reason and permitted JSON values. Include a block match in a field also selected for removal and a match split across incoming chunks.
- **Wire behavior.** Verify request redaction at the upstream recipient and response redaction at the downstream client. Check early headers, temporary body prefixes, final framing, stale validators, timeout, cancellation and recovery on a concurrent stream. Exercise unsupported signed, encoded and streaming bodies with a closed result on protected routes.
- **Mesh coverage.** Repeat transformed positives and failing negatives on the inbound sidecar, mutual-TLS ingress gateway, egress gateway hop and Service-targeted ambient waypoint. Verify active pair order, matched policy, cached bytes, resumed identity and rollout across workers. Use the existing `extensions.istio.io/v1alpha1` WasmPlugin API and the platform's released features exclusively.
- **Privacy.** Use generated fixtures for every check. Simulation should report decisions and bounded counts by default. Keep payloads, identities, dynamic keys, credentials and cluster diagnostics out of logs, events and public artifacts. Verify error paths with the same canary checks as successful requests.
- **Release evidence.** Record synthetic case counts, pass/fail outcomes, hashes, latency and memory under named limits. Treat the Phase 1 fixture benchmark as a baseline for comparison. Record the new parser and transformation costs before setting an operational budget.

The first two detectors have deliberately narrow coverage. Provider-specific egress, the broader identifier catalogue, and tenant-aware MCP enforcement have separate milestones in the [roadmap](roadmap.md).
