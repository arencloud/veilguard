# Phase 1 · Host evidence and remaining gates

**Experimental · 2026-11-27 · workspace `0.1.0-dev.0`**

The adapter runs in real Envoy and loads through Istio `WasmPlugin`. This is a
host experiment, not a DLP release. The Phase 1 exit gate remains open. The single
filter cannot obtain the required host option through stock WasmPlugin, while a
new [paired-filter build](paired-filter.md) passes local body-inspection tests
with that option absent. A first [paired mesh body matrix](paired-mesh.md) now
passes all four attachments. Identity stability, lifecycle automation, and the
complete mesh acceptance gate remain open.
The [runtime follow-up](mesh-runtime.md) adds directly attributed trap/allocation
failures and HTTP/2 isolation, cancellation, capacity, and timeout evidence at
each attachment's application listener.
Follow-up identity tests now pass on explicit lab profiles,
with a TLS-resumption caveat; see [host integration](host-integration.md).
Unmodified Istio / Service Mesh is a project constraint. The
[stock-host experiment](stock-host.md) confirms the current adapter's feasibility
blocker. The [pinned patch experiment](istio-proposal.md) is archived research,
not a required platform change.

![Four attachment points share one Wasm module; full-body protection requires a host buffering gate and verified identity.](assets/phase1-host.svg)

## What you can run

`veilguard-wasm` implements Proxy-Wasm ABI 0.2.1 with SDK 0.2.5. Its default is
immediate denial. An explicitly acknowledged lab mode accepts **only** the exact
30-byte body `{"fixture":"veilguard-phase1"}` on each protected direction. It is
not a JSON parser, detector, redactor, tenant authorization engine, or arbitrary
allow mode. Unprotected directions are forwarded unchanged.

```sh
bash scripts/build-wasm.sh
python3 scripts/inspect-wasm.py dist/veilguard.wasm
bash scripts/build-wasm.sh --lab-faults
python3 scripts/test-host.py \
  --image envoyproxy/envoy@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb \
  --fault-wasm dist/veilguard-fault.wasm
python3 -m venv .tools/host-tests
.tools/host-tests/bin/python -m pip install --require-hashes --only-binary=:all: -r tests/host/requirements.txt
.tools/host-tests/bin/python scripts/test-host-lifecycle.py \
  --image envoyproxy/envoy@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb \
  --fault-wasm dist/veilguard-fault.wasm
python3 scripts/test-host-activation.py \
  --image envoyproxy/envoy@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb
python3 scripts/package-wasm.py
```

Docker, Python 3.10+, and OpenSSL are required for these synthetic test and packaging tools; all
application code is Rust. Test ports bind only to loopback. The runner creates
its own Docker network and removes its containers/network in `finally`. Private
host logs stay under ignored `tmp/`, and are never uploaded by CI. Inspect failed
tests locally. Interrupted processes may require manual removal of their uniquely
named `veilguard-host-*` containers and network.

The host runner checks request and response buffering, chunking, a last-byte
mismatch, empty/oversized content, unsupported content type, response timeout,
stream overload, cancellation, invalid configuration, forged identity headers,
and VM traps. The mock recipient counts **header arrivals**, so a rejected body
cannot hide an earlier forwarded request. Response denials must contain only a
fixed error or an empty body, without the original synthetic response header.
The [lifecycle suite](host-lifecycle.md) adds multiplexed HTTP/2, ECDS policy reloads,
and guest memory exhaustion. Its small HTTP/2 dependency stack is test-only.
The [activation suite](host-activation.md) adds artifact checksum/cache tests and
sampled negative traffic across updates and restart on two workers.

## Evidence matrix

| Profile | Loading / immediate deny | Complete body inspection | Fault behavior |
| --- | --- | --- | --- |
| Local Envoy 1.40.2, V8, host option enabled | Passed | Exact fixture accepted; HTTP/1 and bounded HTTP/2 negative cases blocked | Invalid config, capacity/cancellation, timeout, VM trap, guest OOM and ECDS reload checks passed |
| Local same host, single filter, option disabled | Passed | Fixture times out closed; no upstream headers | Missing option reproduced |
| Local same host, paired build, option omitted | Passed with complete ordered pair | Fixed/chunked bodies and HTTP/2 cases pass | Skew, reloads, missing ECDS resources, trap/OOM checks pass; removing holder entirely exposes headers |
| Paired build through all four isolated mesh attachments | Active order and independent deny barrier checked | First body matrix and bounded HTTP/2 scenarios pass; guest identity checked separately | [Runtime-attributed request faults](mesh-runtime.md) pass; not the complete authenticated acceptance matrix |
| Isolated sidecar attachment | Passed through WasmPlugin | Fixture times out closed | Invalid config, VM trap and missing digest blocked; restore/restart passed |
| Isolated ingress gateway attachment | Passed through WasmPlugin | Fixture times out closed | Invalid config, VM trap and missing digest blocked; restore/restart passed |
| Isolated egress gateway attachment | Passed through WasmPlugin | Fixture times out closed | Invalid config, VM trap and missing digest blocked; restore/restart passed |
| Isolated ambient waypoint attachment | Passed with Gateway `targetRefs` | Fixture times out closed | Invalid config, VM trap and missing digest blocked; restore/restart passed |
| Ambient ztunnel alone | Not applicable | No HTTP Wasm extension point | Requires an L7 waypoint |

The four timeout rows above describe the older single-filter baseline. The new
paired row describes separate follow-up tests. Neither is a supported vendor
matrix. The egress case exercised a gateway hop; enforced routing, alternate-path
bypass, TLS origination, and real external destinations were not tested. Gateway
clients used synthetic HTTP inside the isolated lab. No production workload was
a test target. Exact cluster identifiers, topology, proxy metadata and credentials
are deliberately excluded from this public book; raw evidence stays private.

Cluster missing-artifact tests used a nonexistent OCI digest and observed the
proxy's blocking fallback. A wrong module checksum now has local HTTP-fetch
evidence; a valid OCI manifest with a wrong checksum through the Istio agent
remains untested. Cluster restart tests verified denial after readiness. Local
two-worker probes now span updates and restart, but sampled requests do not
exhaustively prove that no startup or rollout bypass window exists.

The initial generic identity checks denied every cluster target. The
[follow-up investigation](host-integration.md) now establishes positive identity
checks on explicit mutual-TLS sidecar/gateway profiles and the waypoint's trusted
HBONE filter state. TLS resumption loses the validation signal on the tested
host; repeated checks passed with a scoped lab mitigation. These profiles remain
experimental. No fallback to request headers was added.

## The buffering gate

For the selected ABI, the default host mapping of a headers callback returning
`Pause` stops **all** iteration. Body callbacks then do not reach the module while
headers remain held. VeilGuard's timer returns a denial rather than releasing an
uninspected message.

Envoy's `PluginConfig.allow_on_headers_stop_iteration: true` changes that behavior:
headers can remain held while the module receives body callbacks. The local test
sets this host option explicitly. The tested Istio-generated ECDS configuration
omits it at all four attachments. Adding this key to `pluginConfig` would send it
to the guest as application JSON; it does **not** set the Envoy option, and the
strict parser rejects it.

The [Envoy API](https://www.envoyproxy.io/docs/envoy/latest/api-v3/extensions/wasm/v3/wasm.proto.html),
[Envoy implementation](https://github.com/envoyproxy/envoy/blob/v1.40.2/source/extensions/common/wasm/context.cc),
and [Istio request for this setting](https://github.com/istio/istio/discussions/60126)
describe the relevant distinction. The conclusion above also comes from the
option-on/option-off wire tests and inspection of the generated lab configuration.

**Feasibility gate:** the [paired implementation](paired-filter.md) now supplies
a locally verified composition using existing WasmPlugin capabilities. Complete
its installation and mesh acceptance gates before claiming platform support.
The [single-filter callback probe](stock-host.md) explains the original failure: default header
pause suppresses body callbacks, while early continuation forwards headers before
inspection. The normal adapter keeps bounded denial. Custom CRDs, patched Istiod,
and a vendor-unsupported EnvoyFilter dependency are outside the completion plan.
An alternative architecture or a weaker protection contract requires an explicit
decision; neither is silently substituted for complete message protection.

## Configuration contract

The current schema is **`phase1.v1alpha1`**, distinct from the proposed DLP policy
schema and Istio's Kubernetes API version. Unknown keys, duplicate fields, invalid
values, oversized configurations, and unsupported versions are rejected.

| Field | Contract |
| --- | --- |
| `schema_version` | Required; exactly `phase1.v1alpha1` |
| `mode` | `deny` by default; `synthetic_probe` only with explicit lab acknowledgment |
| `direction` | Required: `request`, `response`, or `both` |
| `max_body_bytes` | Required; 1–65,536 bytes, checked before copying the host buffer |
| `max_active_streams` | Required; 1–128 per plugin root/worker |
| `buffer_timeout_ms` | Required; 100–30,000 ms per held message, checked on a 100 ms tick |
| `require_peer_identity` | Defaults to `true`; missing/unverified properties deny |
| `identity_source` | `downstream_tls` by default; `istio_peer_principal` only on a reviewed HBONE waypoint profile |
| `acknowledge_lab_only` | Defaults to `false`; must be true for synthetic probe or fault injection |
| `lab_fault` | Omit normally; `trap_on_request` or `exhaust_memory_on_request` requires the separate `lab-faults` build and acknowledgment |

Configuration is at most 4 KiB. Each stream holds an immutable configuration
snapshot. Invalid configuration activates a deny guard for new streams; it does
not fail VM configuration and risk an xDS NACK retaining a filter-free listener.
Existing contexts retain their snapshot; this now passes a local ECDS reload test
with an active buffered stream. A host-rejected update is different: the worker
can retain its earlier policy even when the admin dump reports the new version.
See [reload evidence and rollout requirements](host-lifecycle.md#policy-reloads-have-two-failure-boundaries).

The default peer check requires `connection.mtls`,
`connection.peer_certificate_valid`, and a bounded SPIFFE URI SAN. The explicit
waypoint alternative reads authenticated peer filter state; see
[identity source requirements](host-integration.md). Neither path reads identity
from caller headers. Correct listener configuration remains part of the trusted
boundary. Trust-domain allowlists and tenant authorization are not implemented.
See [Envoy attributes](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/advanced/attributes).

Bodies must have content type `application/json`, no content encoding, and fit the
configured limit. Empty, trailer-only, unsupported, incomplete, and mismatched
messages deny. Original response headers are cleared before a local response.
The plugin emits fixed reason codes, never body fragments or identity strings.
Bounded HTTP/2 multiplexing passes local and sampled mesh isolation, timeout,
cancellation, capacity and trailer-denial tests. The mesh tests require HTTP/2
counter evidence at the application listener, not only at the client or HBONE
transport. They do not constitute the complete authenticated acceptance matrix.
Informational 1xx responses, upgrades, gRPC, compressed bodies, and streaming
protocols have not passed a protection gate and are unsupported.

The build caps guest linear memory at 16 MiB. This is **not** a cap on Envoy buffers,
process memory, connections, or all workers combined. Configure host limits and
idle timeouts separately. The synthetic host uses an 8 KiB connection buffer limit;
guest allocation failure now passes a local fail-closed test. Host/process memory
pressure, production capacity sizing and multi-worker stress remain pending.

First-party contexts disable outgoing HTTP/gRPC helper calls and emit no logs.
The SDK's fallback context still retains outbound ABI imports. The module is not
a capability sandbox, and host access logs or tracing require separate operator
review. The ABI inspection script checks structure/imports/exports/memory limits;
actual Envoy execution supplies the host validation evidence.
Only the agent-resolved local-file loading profile can pass `host-check`.
Fail-closed VM settings alone do not establish enforcement before a filter is
loaded; the [activation investigation](host-activation.md) records this distinction.

## Artifact and publication

Experimental images are available in
[quay.io/arencloud/veilguard](https://quay.io/repository/arencloud/veilguard).
The earlier normal artifact is pinned in `deploy/istio/phase1-artifact.json`;
the tested paired artifact is in `deploy/istio/phase1-paired-artifact.json`.
It is not a signed or promoted release. Experimental tags use
`0.1.0-phase1-<bundle-hash-prefix>`; do not infer support from a tag.

```sh
# Uses existing local registry authentication; never put credentials in arguments.
python3 scripts/package-wasm.py --push
```

Publication is opt-in and is not performed by CI. The packager submits only
`plugin.wasm`, `LICENSE`, and `NOTICE` as build context and verifies the saved image
before upload. All three files must be in **one layer** for the tested Istio
compatibility layout. A separate license layer caused image extraction to fail
in the lab; a generic proxy denial was not accepted as proof that VeilGuard ran.
See the [Istio image fetcher](https://github.com/istio/istio/blob/master/pkg/wasm/imagefetcher.go).

The module checksum identifies Wasm bytes; the OCI digest identifies the container
manifest. Use the latter in `oci://…@sha256:…`. Build paths are remapped before
packaging. Fault-enabled images are laboratory artifacts only; never promote one.
A signed provenance/SBOM/reproducible release pipeline remains future work.

## Close Phase 1 before expanding scope

1. Validate paired installation, listener order, and rollout using released
   WasmPlugin capabilities. Local and first mesh body tests now pass with the
   complete pair; removing the holder exposes headers and remains an enrollment gate.
   The runtime follow-up observed mixed acceptance/denial after a barrier update
   before later probes denied; a fixed delay cannot certify barrier activation.
   The single-filter option remains unavailable. Platform patch adoption is excluded.
2. Complete identity/profile hardening: resolve TLS resumption, validate trusted
   filter-state provenance on upgrades, and prove filter ordering on each topology.
3. Complete the authenticated body/negative/fault matrix through each attachment;
   the first body-only matrix is recorded in the paired mesh chapter.
4. Extend reload evidence and continuous traffic coverage through startup,
   restart and rollback. Sampled mesh HTTP/2 and attributed request trap/guest
   allocation-failure cases now pass. Host memory pressure, agent/OCI digest
   mismatch and proof that the desired policy reached each worker remain open.
5. Publish a reproducible supported host matrix, benchmark profile, and complete
   private evidence review. Keep the current development version until these pass.

Phase 2 adds real JSON policy and transformations only after that boundary is
proven. The [roadmap](roadmap.md) retains this dependency explicitly.
