# 6. Policy and detection

## Try the Phase 2 compiler

VeilGuard compiles a JSON removal policy offline and when a paired Wasm filter
loads its configuration. The checked-in example selects the response to `/demo`
and identifies the field `/customer/email` for removal. From the repository root, run

```sh
cargo run --quiet --locked -p veilguard-cli -- policy-check < examples/phase2/policy.json
```

Success prints `Policy compiled.` and exits with code 0. Invalid or oversized
input prints `Policy rejected.` on stderr and exits with code 2. Both messages
omit the policy contents. Validate the original JSON source before a deployment
tool parses it. A key already discarded by an upstream parser cannot be
detected when the guest receives the serialized configuration.

```json
{{#include ../../examples/phase2/policy.json}}
```

## What the compiler accepts

| Part | Contract |
| --- | --- |
| Document | One JSON object, up to 4,096 bytes. The version is `v1alpha1`, mode is `enforce`, and default action is `block`. Unknown and duplicate fields reject the document. |
| Routes | 1–16 rules. Each rule has a unique ID and a unique path/direction combination. IDs and the policy revision are 1–32 lowercase ASCII letters, digits, dots, underscores or hyphens. |
| Scope | One exact absolute path up to 256 bytes, one direction (`request` or `response`) and one media type (`application/json`). Paths use unreserved ASCII characters within segments. The root path is valid. Empty segments, dot segments, percent escapes and query strings in a configured path are rejected. Lookup excludes the incoming query. |
| Action | `redact` with 1–16 JSON Pointers per rule. Each starts with `/`, fits in 256 bytes and contains at most the configured depth in segments. Use `~0` for a tilde and `~1` for a slash within a member name. Duplicate selectors, parent/child overlaps, control characters and invalid escapes reject the rule. |
| Limits | Select 1–65,536 body bytes, 1–32 levels of nesting and 1–128 findings. These settings are bound into the compiled policy. The body engine counts container levels and requires one finding per selected member. |

The compiler produces immutable rules and a SHA-256 fingerprint over a
deterministic representation of the validated settings. Whitespace, object key
order, route order and removal order have no effect on agreement. Changing a
selector, limit, route ID or revision changes the binding.

## From a selector to an edited body

The example policy produces this result

```text
Input   {"customer":{"display_name":"Example Customer","email":"person@example.invalid"}}
Output  {"customer":{"display_name":"Example Customer"}}
```

Every selector is required. A missing member, scalar on the way to a member,
or noncanonical array index blocks the complete message. Array indices refer
to the original array. For example, removing indices 1 and 3 from
`["a","b","c","d"]` yields `["a","c"]`. In an object, the same tokens are
literal member names. Duplicate decoded keys block at every level, including
inside a value selected for removal.

The engine validates strings as UTF-8 JSON, copies surviving scalar tokens,
and checks the syntax of the completed output. Numeric spellings survive
exactly, including large integer identifiers and high-precision decimals.
Each evaluation permits up to 4,096 JSON values, counting the root. Selector
comparisons have a separate budget of 131,072 units. Comparing a token with a
member or index costs one unit plus the shorter of the two UTF-8 byte lengths.
The compact output fits within the original byte count. A limit breach discards
the entire edit.

### Try a decision offline

From the repository root, build a synthetic simulation case with `jq` and send
it to the CLI. The `body` field holds the original JSON text as a string, so
duplicate keys and number spellings reach the parser intact.

```sh
jq -n --slurpfile policy examples/phase2/policy.json \
  '{policy: $policy[0], target: "/demo", direction: "response",
    content_type: "application/json", body: "{\"customer\":{\"email\":true}}"}' |
  cargo run --quiet --locked -p veilguard-cli -- simulate
```

A successful edit prints `Redact.` (exit 0). A denied body or unmatched scope
prints `Block.` (exit 3). An invalid simulation envelope or policy exits with
code 2. All three diagnostics omit the original and edited bodies. See the
[Phase 2 results](phase2.md) for wire-level verification.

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
