# Architectural decisions

Each record states a decision, its reason, and the cost. Accepted design decisions
are not claims that implementation exists. Revisit through a new record rather
than silently editing the meaning of an old one.

## ADR-001 · Rust and a shared engine

**Status:** accepted; initial scaffold implemented. **Date:** 2026-11-26.

Use Rust 1.100.0 / edition 2024 with a small shared decision/inspection engine and
thin adapters. Pin compiler and dependencies. Forbid unsafe code in first-party
crates. The native CLI is a developer tool; the primary runtime is Wasm.

This keeps policy semantics testable without a cluster and avoids duplicating
logic across native and proxy environments. Dependencies may still contain unsafe
code or non-Rust transitive implementations; review rather than claiming universal
memory safety. Wasm target restrictions limit library choices.

## ADR-002 · Istio WasmPlugin is the integration surface

**Status:** accepted; experimental adapter implemented, host gate open. **Date:** 2026-11-26.

Target `extensions.istio.io/v1alpha1`, `kind: WasmPlugin`, using the Proxy-Wasm Rust
SDK and an OCI-delivered HTTP module. Do not introduce a custom Kubernetes CRD
or a remote DLP service for the first implementation.

This follows the requested platform and keeps raw inspection in the proxy. It
creates a hard dependency on callback, identity, and buffering behavior in the
chosen host. The 0.1 compatibility spike must prove those assumptions before
feature work can claim traffic protection.

## ADR-003 · Bounded whole-message enforcement

**Status:** accepted design. **Date:** 2026-11-26.

Start with complete, bounded JSON inspection and block unsupported inputs on
protected routes. Do not release partial bodies before deciding. Streaming and
compression need separate designs.

The benefit is a comprehensible no-early-release invariant. The costs are latency,
memory, rejection of large/streaming content, and host buffer coordination. Limits
and backpressure are part of the security boundary.

## ADR-004 · Metadata-only observation

**Status:** accepted design; decision types implemented. **Date:** 2026-11-26.

Telemetry uses a closed schema and never contains payloads or arbitrary input
strings. Observe mode forwards unchanged traffic and records the hypothetical
enforcement action. It is explicitly not protective.

This reduces the chance that a DLP system becomes a second data store. Debugging
must rely on synthetic reproductions, revision IDs, and bounded categories.

## ADR-005 · Policy snapshots and explicit failure

**Status:** accepted design. **Date:** 2026-11-26.

Compile strict versioned policy once, atomically activate it, and pin each stream
to one revision. Invalid startup blocks; invalid reload retains only a still-valid
last-known-good revision. Unknown formats and incomplete inspection block in
enforce mode. Redaction failure never falls back to the original body.

This gives deterministic behavior across reloads. Operators need a policy validity
and rollback procedure, and availability must not silently override enforcement.

## ADR-006 · Documentation ships with code

**Status:** accepted; foundation implemented. **Date:** 2026-11-26.

Use mdBook, local SVG diagrams, local art, and Markdown that remains readable in
GitHub. Keep planned and implemented behavior visibly distinct. Version policy,
events, app releases, and host compatibility independently.

The book has no added analytics, external font dependency, or remote diagram
renderer. Static SVGs render without a Mermaid plugin and include text alternatives;
diagram edits must be reviewed alongside the corresponding prose.


## ADR-007 · Fail closed at the host compatibility boundary

**Status:** accepted; experimental implementation. **Date:** 2026-11-26.

Keep request and response headers held until a whole-body decision exists. Local
Envoy tests enable `allow_on_headers_stop_iteration`; the tested WasmPlugin
integration cannot set it. The experiment times out closed when it is absent.
The Phase 1 release gate stays open until a supported integration is proven for
sidecars, ingress/egress gateways, and ambient waypoints. Ztunnel alone cannot host
this HTTP filter. See [the evidence](phase1.md).

**Resolution:** the paired implementation and the mandatory identity/maintenance
contracts in ADR-011 through ADR-014 passed the experimental four-attachment
acceptance gate. The single-filter limitation remains archived evidence.

For this phase, invalid configuration installs a deny guard for new streams;
it does not return a configuration failure that might retain a filter-free
listener. Existing contexts keep their immutable snapshot. This is a deliberate
Phase 1 refinement of ADR-005: retaining a last-known-good policy with explicit
validity windows remains future policy-engine work. Availability is reduced when
configuration is invalid, but traffic does not silently bypass the adapter.

The OCI compatibility image has one layer containing the module and licenses.
Only that minimal context reaches the builder. Experimental artifacts are not
signed releases and do not establish a vendor support contract.


## ADR-008 · Explicit host identity sources and resumption evidence

**Status:** implemented experimentally; production profile pending. **Date:** 2026-11-26.

Keep direct validated downstream mutual TLS as the default identity source.
Allow an explicit `istio_peer_principal` source only for a reviewed waypoint
HBONE chain that propagates authenticated certificate identity through filter
state. Never fall back to a caller header when a required property is absent.
URI shape validation is bounded and does not replace authorization.

A reproduced host limitation makes the certificate-valid property unsuitable
for accepting resumed TLS connections in the tested profile. Keep denying those
connections. Disabling resumption was tested as a scoped lab mitigation; it adds
handshake cost and requires operator configuration or an upstream host fix before
production support. The [host integration chapter](host-integration.md) records
positive, negative, repeat-connection, and topology evidence.

The Rust `host-check` command reads bounded local host configuration and emits
only fixed checks. It deliberately cannot certify attachment, live identity,
module provenance, or the complete deployment from a JSON object alone.

## ADR-009 · Require local module configuration in host preflight

**Status:** implemented experimentally. **Date:** 2026-11-27.

The intended WasmPlugin path resolves an OCI artifact through the Istio agent to
a local module file before Envoy uses it. Restrict a passing `host-check` report
to that code-source shape. Reject ambiguous source variants and do not approve
remote, inline, environment-selected, missing, or relative sources. Do not open
the file or print its path; this is a bounded configuration check, not attestation.

A local experiment with direct asynchronous remote ECDS loading forwarded a
synthetic negative request before the module was fetched, despite the VM's
fail-closed setting. Direct remote loading is therefore outside this profile.
The checksum test uses explicit NACK-on-cache-miss and resubmission in an isolated
lab; that mitigation is not a new deployment recommendation. Keep the distinction
between a missing extension, an unloaded filter, a failed VM, and a rejected
update retaining prior policy. See [activation evidence](host-activation.md).

This adds `local_file_code_configured` to the experimental CLI report and changes
previously passing source-less configurations to exit `3`. The Wasm module and
policy schema were unchanged at this decision; its snapshot was `0.1.0-dev.0`.
See [versioning](versioning.md) for the current workspace contract.

## ADR-010 · Unmodified platforms and an explicit feasibility gate

**Status:** accepted constraint; feasibility resolved by the paired lab contract. **Date:** 2026-11-27.

Use released, supported Istio / Service Mesh capabilities through WasmPlugin.
Do not require custom CRD fields, patched Istiod, custom Envoy builds, or a
vendor-unsupported EnvoyFilter dependency to complete Phase 1. The earlier Istio
patch experiment is retained as archived evidence, outside the delivery plan.
No shared control-plane or CRD change was made.

Keep ADR-003 and ADR-007's complete-message boundary: neither original headers
nor body may reach the protected recipient before the decision. The new
[stock-host callback probe](stock-host.md) independently reproduces the current
ABI/SDK blocker and premature headers under early continuation. This fails the
feasibility gate even though the regression test itself passes.

An alternative integration or weaker protection contract requires an explicit
architecture decision. Do not substitute either silently, declare Phase 1 done,
or spend the remaining mesh acceptance effort on a path that cannot meet this
boundary. Existing deny-only behavior stays in place. A future supported
candidate must pass the wire gate before the four-attachment matrix resumes.

## ADR-011 · Compose inspector and header holder with standard WasmPlugin

**Status:** implemented experimentally; enrollment and mesh acceptance open.
**Date:** 2026-11-27.

Use one Rust module with complementary front/back roles in two ordered
WasmPlugin resources. Requests are inspected at front and held at back; responses
reverse the roles. Exchange bounded exact-configuration records through per-stream
host properties. Do not rely on shared VM memory, caller headers, custom CRDs,
EnvoyFilter overrides, or an altered ABI marker. See [implementation and evidence](paired-filter.md).

The paired artifact requires a separate build feature and acknowledged
`phase1.v1alpha2` configuration. Default artifacts retain the single-filter
contract. No DLP feature or supported mesh matrix is implied by local success.

The complete pair passes local body protection. A missing ECDS resource blocks,
but a holder removed from the listener can expose original request headers.
Treat complete enrollment, identical targeting, active ordering, protected rollout,
and deletion/drift handling as explicit release requirements. The existing CLI
single-filter check does not certify this new composed contract.

## ADR-012 · Separate pair preflight, enrollment protection, and wire evidence

**Status:** implemented preflight and scoped mesh procedure; full acceptance open.
**Date:** 2026-11-27.

Use a bounded native Rust check to review a selected ordered pair and its strict
guest configuration without enabling paired runtime features in normal builds.
Resolve references from private ECDS input and emit fixed booleans only. Reject
missing/disabled peers, policy skew, ambiguous configuration, unsafe failure or
loading profiles, and discovery defaults. A full-dump helper checks active/static
chains; it never treats warming listeners as active enforcement.

Keep static review distinct from module attestation, routing coverage, identity,
and worker activation. Verify an independent AuthorizationPolicy barrier before
enrollment/removal. Open only an isolated synthetic workload to prove positive
and negative behavior; require a working network baseline first.

The first four-attachment body matrix passes with guest identity evaluated
separately. Use Service targetRefs for the tested waypoint application profile and
a workload L4 policy to require its waypoint path. Sidecar identity stability,
continuous lifecycle proof, drift control and the remaining Phase 1 requirements
are still open. See [paired mesh validation](paired-mesh.md).

**Follow-up:** ADR-013 and ADR-014 define the final identity and maintenance
contracts. The current [Phase 1 ledger](phase1.md) supersedes this earlier
acceptance status while preserving the original observations.

## ADR-013 · Authenticate resumed connections through a mandatory TLS listener

**Status:** implemented; authenticated four-attachment acceptance passed. **Date:** 2026-11-27.

Add the explicitly selected `validated_mtls_listener` identity source to the
acknowledged paired experiment. The TLS listener must require a client
certificate, validate its chain against the approved CA, and reject untrusted
or expired certificates. VeilGuard then requires the host's mutual-TLS property
and a bounded SPIFFE peer URI. No caller header, certificate cache, automatic
fallback, or resumption-disabling EnvoyFilter participates in this contract.

This changes where authentication is established. The original `downstream_tls`
mode continues requiring `peer_certificate_valid`; the new mode relies on
mandatory TLS authentication before HTTP exists. Presence of a certificate on
an arbitrary listener is insufficient. Selecting this mode on a permissive or
unverified listener is an invalid deployment, just as accepting HBONE filter
state without verifying its authenticated writer is invalid.

The pinned host reproduces a false certificate-validation property on resumed
sessions while retaining the peer certificate. Envoy's
[authenticated RBAC matcher](https://github.com/envoyproxy/envoy/blob/v1.40.2/source/extensions/filters/common/rbac/matchers.cc)
also derives the principal from the TLS peer, relying on listener authentication.
Its [connection attribute implementation](https://github.com/envoyproxy/envoy/blob/v1.40.2/source/extensions/filters/common/expr/context.cc)
distinguishes certificate presence from the validation flag. This profile uses
that established host boundary explicitly; it does not independently verify
certificate signatures inside Wasm.

The bounded Rust `tls-check` reviews a selected downstream TLS socket and its
resolved active validation secret. It rejects optional client certificates,
untrusted/expired-certificate acceptance, alternate pin-only trust, custom
validators/handshakers, ambiguous validation sources, unresolved SDS references,
and unknown validation fields. Its fixed report does not attest CA contents,
listener activation, routing coverage, or every worker. Those require private
configuration review and positive/negative wire tests.

Local tests now accept full and explicitly resumed TLS 1.2 and TLS 1.3 sessions,
reject missing/non-SPIFFE/foreign-CA client certificates and forged identity
headers, and verify recovery. The pair binding includes the new identity source;
mixed old/new identity contracts deny. Older artifacts reject this new enum value,
so artifact and configuration must be rolled back together.


## ADR-014 · Seal enrollment and verify an independent maintenance barrier

**Status:** implemented in the synthetic acceptance runner. **Date:** 2026-11-27.

A removed holder is an absent enforcement boundary, not a VM failure. Keep the
paired data path and make safe enrollment an explicit host contract. Use existing
Kubernetes ValidatingAdmissionPolicy and NetworkPolicy APIs; add no Istio fields,
CRD patches, control-plane changes, or EnvoyFilter requirement.

A uniquely scoped admission binding denies WasmPlugin create/update/delete while
sealed. Its namespace-local parameter is writable only by the trusted maintenance
operator. Before permitting changes, verify an independent ingress barrier using
an otherwise unprotected port, then restart the sidecar proxy container or replace the selected gateway/waypoint
pod to terminate old connections. Preserve the recipient and probe processes
and their counters. A fixed
delay or an AuthorizationPolicy write is not proof of barrier activation.

Install or restore the complete pair under the barrier. Verify active order,
configuration, cached module bytes, and mandatory TLS. Seal admission before
reopening, and establish the desired policy with authenticated probes on both
workers. Continuous synthetic negatives cover maintenance, startup without either
filter, missing holder, policy upgrade, rollback and recovery. Failed checks keep
the barrier; failed artifact or guest behavior never authorizes bypass.

This runner is an executable lab procedure, not an atomic production controller.
Administrators of namespace labels, maintenance parameters, admission, network
policy, and workloads remain trusted. It does not defend against a malicious
cluster administrator. The [acceptance chapter](mesh-acceptance.md) defines the
reproducible scope and evidence; production enrollment automation belongs to the
later hardening milestone.
