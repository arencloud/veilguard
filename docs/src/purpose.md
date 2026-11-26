# 1. Purpose and boundaries

## The product promise we intend to earn

VeilGuard will be an application-traffic DLP filter written in Rust and compiled
to Proxy-Wasm. It will run in the proxy selected by an Istio `WasmPlugin` resource,
keeping the decision close to the traffic and avoiding a remote inspection
service that receives raw payloads.

The target users are platform engineers defining protection boundaries, security
engineers writing policies, and application teams explaining the structure and
sensitivity of their messages. Each needs clear decisions, safe defaults, and a
way to understand why a request was blocked without seeing the protected data.

## Use cases and order of delivery

| Use case | Design | First milestone |
| --- | --- | --- |
| Customer API response | Remove configured JSON fields; detect supported identifiers | 0.2 |
| Secret leakage | Block recognized private-key markers and supported token formats | 0.2 |
| AI provider egress | Inspect bounded JSON prompts before sending them | 0.3 |
| MCP results | Inspect selected JSON-RPC result fields with authenticated context | 0.4 |
| Tenant policies | Select an isolated policy from verified identity | 0.4 |
| Large exports | Block on size/count thresholds; do not buffer arbitrary exports | 0.4 |
| Human approval | Integrate an external approval decision without storing payloads | Post-1.0 candidate |

These are planned capabilities, not automatic properties of Service Mesh.

## Initial scope

The first protected format is bounded, complete, UTF-8 JSON over HTTP at a proxy
that can see plaintext. The first redaction mechanism removes configured fields
or replaces permitted string values. Only schema-approved transformations can
proceed; type-changing masks, signed bodies, and malformed JSON are blocked.

The first supported deployment will be a selected sidecar or gateway with an
explicit direction. The exact Istio/Envoy/OpenShift versions must be established
in the compatibility spike. Ambient waypoints require separate attachment and
verification; L4 ztunnels cannot inspect HTTP bodies.

## Deliberate boundaries

VeilGuard is not a database scanner, endpoint agent, antivirus system, universal
PII classifier, legal compliance certification, or replacement for application
authorization. It cannot read application-encrypted traffic, recover bytes that
already left the proxy, or stop an alternate network route it does not control.

Initial releases will reject unsupported encodings, compression, streaming SSE,
WebSocket, multipart, and gRPC/protobuf on protected routes. Arbitrary text and
binary attachments require separately designed decoders and test corpora.
Unknown formats never silently become "safe" on an enforced route.

Observe mode helps tune false positives using synthetic traffic or an approved
environment, but it permits disclosure. It must never be presented as protection.

## Product success

A supported route either forwards a validated result or returns a bounded,
generic denial before protected bytes escape. An operator can identify the policy
revision and failure category without seeing input values. A developer can run
documented synthetic tests and reproduce the supported runtime matrix.
