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

**Status:** accepted; adapter planned. **Date:** 2026-11-26.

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
