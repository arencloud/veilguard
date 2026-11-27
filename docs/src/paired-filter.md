# Paired filters · inspect before either boundary opens

**Experimental implementation · Phase 1 remains open · `0.1.0-dev.0`**

VeilGuard now has an experimental Rust adapter mode that composes **two ordinary
WasmPlugin instances**. The local host receives no `allow_on_headers_stop_iteration`
field. No Istio or Red Hat Service Mesh CRD, control-plane code, or proxy binary
is changed. This advances the [stock-host investigation](stock-host.md) beyond
the limitation of a single filter.

![One Rust module serves two ordered roles: front inspects requests and holds responses; back holds requests and inspects responses. Verdicts stay in per-stream host state.](assets/paired-filter.svg)

## Why composition works

Requests visit front, back, then the router. Responses visit back, then front.
The inspector continues headers to its companion **inside the same proxy**.
The companion pauses headers while the inspector receives body callbacks earlier
in that direction's filter chain. Only a complete accepted body permits the
companion to resume. The [Envoy filter manager](https://github.com/envoyproxy/envoy/blob/v1.40.2/source/common/http/filter_manager.cc)
iterates data through earlier filters before reaching a filter that stopped all
iteration; the local wire tests establish the behavior used here.

| Instance | Requests | Responses |
| --- | --- | --- |
| Front, higher priority | Inspect and buffer | Hold headers until approval |
| Back, lower priority | Hold headers until approval | Inspect and buffer |

Istio already provides `phase`, `priority`, `pluginName`, `pluginConfig`,
`failStrategy`, and attachment fields. Higher priority runs first within the same
phase. Use identical workload/traffic targeting for both instances and verify the
actual order and adjacency on every affected listener. Waypoints require
`targetRefs`; selectors are not a waypoint attachment mechanism. These are
[existing WasmPlugin capabilities](https://istio.io/latest/docs/reference/config/proxy_extensions/wasm-plugin/),
not new CRD properties. Availability of an API does not certify our custom module
or its composed behavior on a particular Service Mesh distribution.

## The Rust coordination contract

Each stream retains its own immutable configuration binding. Records contain a
protocol version, fixed state, mode, protected direction, identity requirements,
body/stream/time limits, and a bounded compatibility revision. Role is excluded
because the peers have complementary roles; fault injection is excluded only to
permit isolated failure tests. This is an equality check between trusted filters,
not a cryptographic attestation of the module or policy owner.

The inspector writes an inspecting record; the holder verifies that record and
acknowledges that it is holding headers. The inspector checks that acknowledgment
before processing body bytes. It writes approval only after the complete fixture
matches. The holder's 10 ms tick checks the matching approval and resumes its own
context. Deadline expiration wins over approval. This adds polling latency and
requires performance measurements before a performance claim.

Pair configuration is checked on **every request**, including response-only
profiles. This prevents a direction mismatch from silently skipping the request
holder. Duplicate front roles and reverse ordering deny. Peer identity stays
mandatory by default, and both instances enforce the selected source.

Coordination uses Proxy-Wasm properties backed by Envoy's stream filter state,
not HTTP headers or VM-global approval flags. Separate and shared VM arrangements
are tested. Only one pair is supported per HTTP filter chain. All other Wasm
modules that can write this state are inside the trust boundary; this is not
isolation against a malicious co-installed module.

Denials use a fixed response or reset when a safe local response is unavailable.
The response inspector resets its own stream after passing headers to the holder;
it must not mutate a header map it no longer owns. The SDK can panic on that
invalid host call and disable other streams in the VM. Regression cases require
valid traffic to continue after an ordinary rejection. Header inspection also
uses byte accessors so non-UTF-8 field values cannot trigger SDK string conversion
panics.
A fixed local-denial marker prevents the pair from inspecting its own denial.
No payload or identity value is recorded in coordination state or guest logs.

## Build and reproduce

```sh
bash scripts/build-wasm.sh
bash scripts/build-wasm.sh --paired
bash scripts/build-wasm.sh --paired-faults
python3 scripts/inspect-wasm.py dist/veilguard-paired.wasm
python3 -m venv .tools/host-tests
.tools/host-tests/bin/python -m pip install --require-hashes --only-binary=:all: -r tests/host/requirements.txt
.tools/host-tests/bin/python scripts/test-paired-host.py \
  --image envoyproxy/envoy@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb
```

The `paired-filter` feature produces `dist/veilguard-paired.wasm`; it never replaces
the default packaging input. The fault build additionally enables `lab-faults`.
All application code remains Rust. Python, OpenSSL, and Docker are local test tools.
The runner uses synthetic traffic, loopback ports, private ignored diagnostics,
and automatic cleanup. It stops completed groups' proxy containers before the
next group to avoid accumulating unrelated idle VMs during timing tests.

The new guest schema is `phase1.v1alpha2`: the existing fields plus
`pair: { role: front | back, revision: lab-1 }`. Revision is 1–32 lowercase ASCII
letters, digits, dots, underscores, or hyphens. Both peers must match on every
bound setting. A paired build and `acknowledge_lab_only: true` are required.
Normal builds reject this schema. `phase1.v1alpha1` retains its single-filter
behavior, including timeout denial on the default host.

## Local evidence and its limits

The suite covers fixed and chunked request/response bodies, last-byte rejection,
pending request headers, unsupported sizes, empty content, timeout, direction
profiles, validated mutual TLS, wrong/missing certificate identity, configuration
skew, role/order errors, and forged approval headers. It also exercises HTTP/2
isolation, overload, cancellation, trailers, and independent responses.

Either instance can reload through ECDS: old buffered streams keep their original
configuration, new streams deny during revision skew, and a matching rollback
restores acceptance. Missing ECDS resources block; rejected missing-module updates
retain the prior policy. Fatal traps and guest memory exhaustion in either
instance deny subsequent traffic. The paired runner now requires fresh fixed
fault counters and host runtime errors to attribute those failures. Its portable
HTTP/2 scenarios are shared with the [mesh runtime tests](mesh-runtime.md).
The HTTP/2 listener uses two workers, but a
single HTTP/2 connection is not a cross-worker load test.

These are local Envoy 1.40.2 results, not a Service Mesh certification. A published
paired artifact now also passes a first [four-attachment body matrix](paired-mesh.md).
The separate runtime follow-up adds attributed faults and HTTP/2 probes at each
application attachment. Identity and lifecycle acceptance have separate gates.
The existing `host-check` CLI checks the **single-filter** host option; it will
reject a normal paired host configuration. Do not add the option to make that
check pass. Use the new `pair-check` for bounded static preflight of a selected
chain, then prove behavior on the wire; it is not an activation certificate.

## A missing resource is different from a removed holder

When the listener references a missing ECDS extension, the host's blocking
fallback is exercised. When the back instance is removed from the chain entirely,
the remaining front instance can forward request headers before its body-time
companion check fails. The suite deliberately reproduces that with synthetic
traffic. A later denial cannot undo those headers. This installation is unsafe.

Therefore, **pair installation, removal, targeting and active-chain verification
are release gates**, not optional housekeeping. `FAIL_CLOSE` does not protect
traffic from a filter that is no longer in its chain. A pair cannot certify its
own correct listener enrollment from its guest policy alone.

The [mesh validation procedure](paired-mesh.md) uses this sequence:

1. Use an isolated synthetic workload with an independently verified deny barrier
   before changing enrollment. A narrowly scoped existing `AuthorizationPolicy`
   DENY is a candidate; validate its effective attachment on the chosen topology.
2. Install the back instance, then the front, with identical targeting and pinned
   artifacts. Verify the active ordered pair on every relevant listener; successful
   Kubernetes writes or ECDS metadata alone are insufficient.
3. Keep the barrier for application traffic while testing the pair on an isolated
   synthetic route/workload. Remove the barrier only after positive and negative
   probes establish the intended policy at the real attachment.
4. For updates, use matching revisioned snapshots and expect denial during skew.
   For removal, restore and verify the deny barrier before changing either filter.

This uses existing [AuthorizationPolicy functionality](https://istio.io/latest/docs/reference/config/security/authorization-policy/)
but is **an operator procedure, not an implemented atomic installer**. Continuous
traffic during enrollment, drift/deletion handling, response-header protection
through failed rollouts, and recovery still need mesh proof. Do not enable paired
synthetic acceptance on ordinary application traffic.

## Reviewable manifest and next gate

The deny-only example contains two standard WasmPlugin resources. Its artifact
digest is deliberately a placeholder; use the published paired pin recorded in
`deploy/istio/phase1-paired-artifact.json` only for isolated laboratory work.
For Gateway API ingress/egress, replace both selectors with matching Gateway
`targetRefs`. The tested waypoint profile uses matching Service `targetRefs`;
select waypoint identity only after verifying HBONE provenance.
For sidecar outbound or gateway traffic, review both `match` settings together.

```yaml
{{#include ../../deploy/istio/paired.yaml.example}}
```

The next gate extends the first mesh body matrix into complete authenticated
installation, rollout, and fault acceptance using released APIs.
TLS resumption, filter ordering with other extensions, bypass paths, host pressure,
artifact provenance, performance and the complete [Phase 1 ledger](phase1.md)
remain open. The prototype is still an exact-fixture host experiment, not DLP.
