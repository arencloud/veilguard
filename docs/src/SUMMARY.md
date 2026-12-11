# Summary

[Welcome](README.md)

# Part I — Understand

- [Purpose and boundaries](purpose.md)
- [Your first local session](getting-started.md)
- [Security and privacy](security.md)

# Part II — Design

- [Architecture](architecture.md)
- [The inspection lifecycle](inspection.md)
- [Policy and detection](policy.md)
- [Deploying with WasmPlugin](wasmplugin.md)

# Part III — Build and operate

- [Phase 1: host evidence](phase1.md)
- [Authenticated acceptance and maintenance](mesh-acceptance.md)
- [Host integration and identity](host-integration.md)
- [Stock-platform feasibility](stock-host.md)
- [Paired filters on the stock host](paired-filter.md)
- [Paired mesh validation and enrollment](paired-mesh.md)
- [Mesh faults and HTTP/2 evidence](mesh-runtime.md)
- [Streams, reloads, and memory faults](host-lifecycle.md)
- [Artifact loading and activation](host-activation.md)
- [Development phases](roadmap.md)
- [Phase 2: bounded JSON implementation plan](phase2.md)
  - [Latency on the slowest requests](phase2-latency.md)
  - [CPU time on the proxy workers](phase2-worker-cpu.md)
  - [Throttle updates during TCP, TLS and HTTP](phase2-throttle-phases.md)
  - [Throttling at higher request rates](phase2-rate-sweep.md)
  - [Envoy forwarding and upstream response times](phase2-upstream-timing.md)
  - [From response evaluation to holder release](phase2-response-release.md)
  - [Queue delivery with one or two workers](phase2-queue-workers.md)
  - [Sustained latency against the plain router](phase2-sustained-release.md)
  - [Client latency and queue delivery on the same exchange](phase2-client-queue.md)
  - [Client header waits and Envoy forwarding under sustained load](phase2-client-spans.md)
  - [Prestarted upstream fixture workers](phase2-fixture-workers.md)
  - [Proxy CPU quota and sustained latency](phase2-cpu-headroom.md)
  - [Full and resumed mTLS handshakes](phase2-handshakes.md)
  - [Reusing a rule selected at admission](phase2-rule-reuse.md)
  - [Repeating the same retained build](phase2-repeatability.md)
  - [Thin and fat Rust link-time optimization](phase2-lto.md)
  - [Route admission from a header snapshot](phase2-scope-snapshot.md)
  - [Checking request headers in one pass](phase2-single-pass.md)
  - [Timing request-header scans at three widths](phase2-header-timing.md)
  - [Reading the request-header map from Envoy](phase2-request-map-timing.md)
  - [How header value length affects map reads](phase2-request-value-timing.md)
  - [Repeating the 128-byte header case](phase2-request-value-controls.md)
  - [Repeating both release baselines](phase2-release-controls.md)
  - [Four windows on the same proxy](phase2-release-windows.md)
  - [Alternating traffic between warmed proxies](phase2-alternating-windows.md)
  - [Measuring spread with two plain routers](phase2-alternating-router-control.md)
  - [What two Wasm filters add before enforcement](phase2-alternating-dispatch.md)
  - [Full policy versus a precomputed edit](phase2-alternating-fixed-body.md)
  - [Timing policy evaluation inside Wasm](phase2-fixed-evaluation.md)
  - [Allocations when decoding JSON strings](phase2-policy-allocations.md)
  - [CPU cost of two minimal Wasm filters](phase2-dispatch.md)
  - [Calls from Wasm into Envoy](phase2-hostcalls.md)
  - [Checking approval before release](phase2-approval.md)
- [Testing and acceptance](testing.md)
- [Operations and incidents](operations.md)
- [Versioning and releases](versioning.md)
- [Repository security](repository-security.md)

# Part IV — Reference

- [Architectural decisions](decisions.md)
- [Archived Istio patch experiment](istio-proposal.md)
- [Glossary and sources](reference.md)
- [Cover provenance](assets/cover-provenance.md)
