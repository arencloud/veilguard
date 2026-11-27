# 8. Development phases

## Ship evidence with every capability

Versions below are milestone targets, not release dates or claims of completed
work. The current tree is **0.1.0-dev.0**. Each phase includes code, synthetic
tests, documentation, and an explicit exit gate. A failed security gate delays the
release; the version number does not relax the requirement.

![Roadmap: foundation, host proof, bounded JSON DLP, AI egress, tenant-aware MCP, hardening, and production release.](assets/roadmap.svg)

## Phase 0 — Foundation · implemented

**Deliver:** product boundaries, book, decision contracts, Rust pins, license,
repository checks, architecture decisions, and the WasmPlugin design template.

**Evidence:** native checks and docs build pass; secrets workflow is ready;
documentation distinguishes proposals from implementation. Configure repository
administration controls before accepting external contributions.

**Current implementation:** decision core, help/version/demo CLI, docs, scripts,
and CI definitions. The following phase adds the experimental host adapter.

## Phase 1 — Prove the host · in progress · 0.1.0-alpha.1 → 0.1.0

**Current evidence:** adapter, strict configuration, bounded lifecycle, OCI image,
native tests and real Envoy tests implemented. WasmPlugin loading and denial were
verified at four isolated attachment points. Single-filter inspection remains
blocked by a missing host setting; the new [paired mode](paired-filter.md) passes
local whole-body tests without that setting. Safe enrollment automation and
full mesh validation remain open; the first [paired body matrix](paired-mesh.md)
now passes all four attachments. The [runtime follow-up](mesh-runtime.md) adds
attributed request faults and bounded HTTP/2 evidence at each application listener.
Positive identity profiles pass under explicit test conditions, with a reproduced
TLS-resumption caveat and an archived diagnostic mitigation; see
[host integration](host-integration.md). See [Phase 1 evidence and remaining gates](phase1.md).
Local HTTP/2 isolation, buffered-stream reload snapshots, invalid-policy handling,
and guest memory failure now pass the [lifecycle suite](host-lifecycle.md).
Rejected updates can retain an older policy despite newer admin metadata; rollout
verification remains an explicit gate.
The activation suite now covers local checksum failures, verified cache recovery,
and sampled traffic during two-worker updates/restart. The CLI rejects unsupported
direct remote loading; Istio-agent artifact verification still needs mesh evidence.
The [stock-host feasibility experiment](stock-host.md) reproduces the blocker
without custom fields and rejects early header continuation as a workaround.
Unmodified Istio / Service Mesh is mandatory; the earlier
[patch experiment](istio-proposal.md) is archived research, outside the delivery
path. The paired candidate advances feasibility; verify complete enrollment
before enabling acceptance through the full mesh matrix.

**Depends on:** foundation and access to a chosen test cluster/proxy image.

**Deliver:** `veilguard-wasm` thin adapter, pinned SDK, minimal OCI packaging,
configuration validation, stream lifecycle, bounded denial, and compatibility lab.
The prototype blocks protected traffic until a valid inspection path exists.

**Exit gate:** every item in the [WasmPlugin compatibility spike](wasmplugin.md)
is recorded. Prove zero protected bytes escape on denial, including response
headers. Unknown identity, unsupported formats, and crashes fail closed. Publish
one exact supported lab matrix. This milestone is experimental, not production DLP.

## Phase 2 — Bounded JSON vertical slice · 0.2.0

**Depends on:** proven callback, blocking, and memory semantics.

**Deliver:** strict policy schema, JSON parser, explicit field removal, secret-marker
blocking, metadata-only events, native policy validation/simulation, and the first
identifier detector with a documented synthetic corpus. Add detectors incrementally.

**Exit gate:** native/Wasm parity; duplicate-key rejection; malformed and oversize
input denial; valid output types; no payloads in telemetry; no release of an
original body after a failed transformation. Document unsupported formats.

## Phase 3 — API and AI egress · 0.3.0

**Depends on:** a complete JSON enforcement path.

**Deliver:** route/destination scoping, supported AI request schemas, outbound TLS
visibility guide, redaction coverage, and operational canaries. Complete PESEL,
IBAN, email, and phone detectors only with reviewed domain-specific tests.

**Exit gate:** controlled end-to-end requests prove prohibited fields never reach
the mock provider. Test retries, redirects, alternate routes, proxy bypass, and
connection reuse. Measure latency/memory on a named benchmark profile.

## Phase 4 — Tenant-aware MCP and exports · 0.4.0

**Depends on:** trusted identity mapping and safe event schemas.

**Deliver:** policy isolation, supported bounded MCP result structures, tenant
mapping, export thresholds, and rule conflict diagnostics. Streaming MCP remains
unsupported unless a separate safe algorithm and transport gate pass.

**Exit gate:** cross-tenant negative tests; forged-header rejection; all supported
MCP content fields inspected; count/size thresholds enforced before release;
no high-cardinality customer labels or dynamic fields in telemetry.

## Phase 5 — Hardening · 0.5.0 → 0.9.0

**Depends on:** stable core feature scope and reproducible host matrix.

**Deliver:** fuzzing campaigns, load/soak testing, resource isolation, policy upgrade
and rollback tooling, signed artifacts, SBOMs, dependency/license checks, independent
security review, disaster recovery exercises, and operator playbooks.

**Exit gate:** no unresolved critical/high security findings; agreed performance
budget met on reproducible profiles; fault recovery verified; support ownership
and private disclosure channel staffed. Define explicit exceptions if a finding
cannot be fixed before a non-production preview.

## Phase 6 — Stable contract · 1.0.0-rc.N → 1.0.0

**Depends on:** hardening evidence and operational ownership.

**Deliver:** stable public policy `v1`, migration guide, supported runtime matrix,
documented detector coverage, reproducible artifacts, and user acceptance results.

**Exit gate:** the release checklist is complete; first-time users can install,
verify enforcement, diagnose a synthetic block, and roll back using the book.
Publish precise limitations. No blanket "prevents all data loss" claim.

## Work ownership and sequence

| Workstream | Accountable role | Must coordinate with |
| --- | --- | --- |
| Engine, parser, detectors | Rust engineering lead | Security reviewer and application schema owners |
| Wasm/Envoy integration | Platform integration lead | Cluster owner and runtime maintainer |
| Policy and tenant semantics | Security architecture lead | Identity and authorization owners |
| CI and supply chain | Release engineering lead | Repository administrators |
| Book and operator experience | Developer experience lead | First-time users and support owner |

These are roles to assign, not assumed staffed teams. Do not estimate calendar
delivery until staffing and the phase-1 host spike are known. Within each phase,
prioritize the smallest demonstrable protection boundary before more detectors.

## Open decisions

Record the target mesh minor and proxy digest, gateway versus sidecar topology,
verified identity property source, accepted JSON schemas, benchmark hardware,
event retention requirements, registry and signing authority, and support owner.
Resolve each before the milestone that depends on it; never copy private values
into this public design repository.
