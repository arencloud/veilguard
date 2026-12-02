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
compiler and the removal mode. This evidence covers synthetic stock-Envoy
traffic. The four mesh attachment profiles still need Phase 2 acceptance.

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
defines each reason and the event's delivery boundary. The release acceptance
matrix below still requires per-attachment wire tests and measurements.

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
