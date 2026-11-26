# 6. Policy and detection

The implemented lab configuration uses `phase1.v1alpha1`; see the
[Phase 1 contract](phase1.md). The DLP policy below is a separate future schema.

## A small language with explicit semantics

The proposed policy is a strict, versioned configuration passed through
`WasmPlugin.spec.pluginConfig`. Istio transports this structure; VeilGuard must
validate it. The schema below is **not implemented**. Unknown keys, duplicate
keys, incompatible schema versions, invalid selectors, zero/unsafe limits, and
contradictory rules must reject the entire update.

```yaml
schema_version: v1alpha1
mode: enforce
policy_revision: synthetic-demo-1
default_action: block
limits:
  max_body_bytes: 65536
  max_json_depth: 32
  max_findings: 128
routes:
  - id: synthetic-api
    path: /demo
    direction: response
    content_types: [application/json]
    action: redact
    remove_json_pointers: [/customer/email]
```

Synthetic example input:

```json
{"customer":{"display_name":"Example Customer","email":"person@example.invalid"}}
```

Intended output, after schema-approved field removal:

```json
{"customer":{"display_name":"Example Customer"}}
```

No CLI command currently processes this example. The first real vertical slice
must validate it in both native and Wasm tests.

## Matching contract to implement

Route `path` matches the exact URL path, excluding query parameters. Normalize
paths once using documented proxy semantics; reject ambiguous encodings on
protected routes. `direction` means HTTP request versus response, independently
of inbound/outbound traffic selection in WasmPlugin. Content types match parsed
media types; permit only known charset parameters. Require an explicit rule for
empty bodies. Invalid UTF-8 or duplicate JSON keys block.

JSON selectors use JSON Pointer syntax, including escaping for `~` and `/`.
Missing required fields, array index shifts, duplicate selectors, and overlapping
parent/child removals need deterministic behavior. Compile edits against the
original tree, detect conflicts, and remove array entries in descending index
order. Do not expose dynamic JSON key names in errors or audit events.

## Detector catalogue

| Detector family | Planned technique | Limits to communicate |
| --- | --- | --- |
| Email | Bounded pattern with structural checks | Identifies a pattern, not a person; internationalized forms need tests |
| PESEL | Length, digits, checksum, encoded date validation | Synthetic fixtures only; checksum does not establish identity |
| IBAN | Country length tables, syntax, MOD-97 | Version country tables; valid form does not establish account existence |
| Phone | Configured country context and vetted parsing | Ambiguous without locale; avoid universal number regexes |
| Private-key markers | Marker/structure recognition | Obfuscation and encoded material require separate decoding rules |
| Provider token formats | Versioned, reviewed format rules | Unknown formats and random opaque credentials can be missed |
| Confidential fields | Explicit schema/path policy | Depends on route ownership and complete schema coverage |

Detector implementations must cite their primary specifications when introduced.
The project does not claim these detectors exist or meet any accuracy threshold.
Start with explicit field removal and a narrow secret-marker block rule; add
identifier detectors with separate false-positive and false-negative corpora.

## AI and MCP

AI protection requires the proxy to see plaintext outbound request content. A
CONNECT tunnel or TLS passthrough does not provide that visibility. Bind policy
to the destination and trusted caller rather than prompt text instructions.

For MCP, begin with supported JSON-RPC result structures over bounded HTTP. Inspect
both structured content and every supported textual result field. Unknown content
blocks, encoded attachments, image data, stdio, and streaming transports are
unsupported until explicitly implemented. Resource links can cause later data
fetches; policy must govern the subsequent request too. DLP does not replace tool
authorization, and content must never be treated as instructions to weaken policy.

## Policy lifecycle

Compile into an immutable snapshot, assign a reviewed revision, then atomically
activate it for new streams. An old snapshot may remain only within its approved
validity window. A failed startup with no valid policy blocks. Rollback targets an
explicit previously reviewed revision and is recorded without payload data.
