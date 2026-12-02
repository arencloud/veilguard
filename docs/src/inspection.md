# 5. The inspection lifecycle

## Never release first and decide later

Enforcement needs a complete decision before protected bytes are forwarded. The
first release uses bounded buffering. Unbounded streams cannot be made safe by
scanning each chunk independently: a match can span chunks, and a later finding
cannot recall bytes already sent.

![Inspection sequence: scope and identity, bounded buffering, strict parsing, policy, transform or block, then release.](assets/inspection.svg)

The sequence is: resolve coverage and trusted context; hold headers/body; enforce
limits while collecting; decode strictly; detect and evaluate policy; transform
if required; validate; release once. Any incomplete required step blocks in
enforcement mode. Observe mode takes the same would-be decision but forwards the
original content and records only metadata.

## State machine

| State | Event | Next state / action |
| --- | --- | --- |
| Headers | Protected route and supported content | Hold headers; collect body |
| Headers | Missing identity, policy, or unsupported media | Deny with a fixed code |
| Buffering | Chunk within configured total limit | Keep buffering; forward nothing |
| Buffering | Limit, timeout, truncation, or host error | Deny; discard buffers |
| Buffering | End of stream, including empty body | Parse or apply the explicit empty-body rule |
| Evaluating | Complete inspection | Select block, redact, audit, or allow |
| Transforming | All edits and output validation succeed | Release transformed body once |
| Transforming | Type/schema conflict or any error | Deny; never return the original body |
| Finalized | Duplicate callback, cancellation, or cleanup | No second release; free state |

The adapter must prove callback semantics for both request decoding and response
encoding. Response denial before headers are committed may need a host-specific
local response or bounded reset. If the host cannot enforce the contract, that
direction is unsupported until an alternative is proven.

## HTTP correctness after mutation

Recompute or remove Content-Length as the host API requires. Remove stale entity
validators such as ETag and body integrity headers; explicitly handle cache
semantics. Do not transform signed payloads without a separate trusted signing
design. Reject content encoding until decompression/recompression, expansion
limits, and filter ordering are tested. HEAD, 204, 304, trailers, cancellation,
and requests with no body need dedicated integration tests.

Request filters run in decode order; response filters run in reverse order. A
phase that is correct for identity on requests may have different consequences
for response compression, logging, or body mutation. The final leak barrier must
be after any response producer that could insert sensitive content. Verify the
actual chain rather than inferring it from a phase name.

## Decisions and precedence

For a matched scope: any block rule wins; otherwise required redactions are
combined; otherwise audit wins; otherwise allow. A more permissive tenant rule
cannot override a mandatory platform block. Conflicting transformations block.
No applicable allow policy on a protected route means block.

Audit is an event requirement as well as a possible forwarding action. Block and
redact decisions also emit metadata. The small current core takes a preselected
obligation. The Phase 2 JSON engine and paired adapter produce the
[versioned decision events](operations.md#useful-telemetry-without-payloads).

## Bounded work

Use body bytes, nesting, rules, match count, and a deterministic work budget to
bound processing. A proxy timeout cannot interrupt a long synchronous Wasm
callback reliably by itself. Host fuel/epoch support must be measured, not assumed.
Limit concurrency and fail closed under saturation; test recovery without a
cross-stream policy or buffer leak.
