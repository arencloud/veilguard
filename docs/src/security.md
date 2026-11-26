# 3. Security and privacy

## Assets and adversaries

Protected assets include message bodies, authorization credentials, customer
identifiers, tenant boundaries, policy integrity, and availability. Inputs are
untrusted even when they originate inside the mesh. Attackers may craft messages,
spoof headers, fragment content across callbacks, exploit parsing differences,
or attempt to bypass the proxy entirely.

We trust the selected proxy, its host, the authenticated control plane, and
authorized policy administrators. A compromised node or proxy can already read
plaintext and is outside the Wasm sandbox's protection. Wasm isolates the plugin;
it does not encrypt payloads from its host.

![Trust boundaries: untrusted traffic enters an authorized proxy; only sanitized traffic and metadata may leave the inspection boundary.](assets/trust-boundaries.svg)

The control plane supplies reviewed policy and immutable artifact references.
Untrusted traffic enters the proxy. The module inspects within that boundary;
only the validated body goes to its destination. An independent telemetry path
accepts bounded metadata, never payload excerpts.

## Threats and controls

| Threat | Required control | Evidence before release |
| --- | --- | --- |
| Spoofed tenant or user header | Bind policy to verified JWT claims or workload identity from trusted host metadata | Forged, missing, expired, and cross-tenant identity tests |
| Chunk boundary evasion | Inspect a complete bounded body before release | Split every synthetic match at every byte boundary |
| Oversized or deeply nested input | Enforce body, depth, findings, concurrency, and work limits | Limit and exhaustion tests on the real host |
| Duplicate JSON keys or parsing ambiguity | Reject duplicate keys; strict decoding and canonical field selection | Adversarial parser corpus |
| Partial redaction or response leakage | Hold response headers and body until a safe verdict | Wire-level proof of zero protected bytes on block |
| Unavailable or invalid policy | Reject bad config; serve only an explicitly valid last-known-good revision, else block | Startup, reload, expiry, rollback tests |
| Malicious artifact or policy update | Digest pin, signature verification at promotion, RBAC, review | Supply-chain and downgrade tests |
| Payload disclosure in telemetry | Closed event schema with no arbitrary strings or body-derived identifiers | Log/tracing/metric capture tests |
| Bypass around the proxy | Network policy, routing restrictions, coverage inventory | Direct connection and alternate-path tests |
| Sensitive data in source control | Ignore rules, staged/history scans, push protection, manual review | Synthetic scanner failure checks |

## Privacy invariants

1. The data path makes no external detector call and sends no input to an AI service.
2. No raw body, token, header value, URL query, matched substring, JSON value,
   payload hash, or customer-derived metric label enters logs or events.
3. Findings contain detector IDs and bounded offsets/categories only. Even offsets
   remain local unless an explicitly reviewed event schema needs them.
4. Buffer lifetime ends with the request. Avoid copies; clear owned sensitive
   buffers where practical. Rust and Wasm do **not** guarantee erasure of all
   allocator, host, or proxy copies. Host crash dumps and debug capture need controls.
5. Error responses contain fixed public codes, never parser excerpts or input paths.
6. Tests, docs, benchmarks, screenshots, and support bundles use synthetic data.

## Trustworthy identity

Workload identity proves a service identity, not an end user's tenant. A tenant
mapping needs verified claims and a configured relationship between that caller,
the route, and the policy. Do not treat `x-tenant-id`, an MCP argument, or a
user-supplied JSON field as authoritative. Strip or ignore spoofable headers.
The exact Envoy property paths must be proven in the host spike and versioned.

## Failure philosophy

On an enforced route, uncertainty means block: missing identity, absent policy,
unsupported format, parser error, truncated body, resource exhaustion, or failed
transformation. On observe routes, forward unchanged and emit only a safe event;
record the would-be action. These are different risk choices, not equivalent
operating modes. Protect mode changes with policy review.

Detectors have false negatives. An email-shaped string is not proof of identity;
a checksum-valid PESEL or IBAN is not proof that the record belongs to a person.
Policy-driven field handling is the first control; detectors supplement it.
