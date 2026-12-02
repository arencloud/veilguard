# 10. Operations and incidents

## Before a future rollout

Inventory the routes that need protection, where plaintext is available, how
identity becomes trustworthy, and which network paths can bypass the selected
proxy. Choose enforced formats and limits explicitly. Publish the supported
artifact/policy pair and a known-good rollback pair.

The first canary uses synthetic traffic. Verify an allowed case, a redacted case,
a policy block, an unsupported-format block, and a forced runtime failure. Verify
at the mock recipient, not solely through a plugin metric. Expand coverage only
after these checks pass under expected concurrency.

Observe mode can be used for approved tuning but does not protect confidential
data. Do not automatically switch an enforced route to observe after an outage.

## Useful telemetry without payloads

In Phase 2, the paired `json_removal` filters submit one versioned JSON record
to the local Envoy Wasm logger for each completed direction decision. The logger
uses the `wasm` component at `info` level. Host logging settings control whether
records are retained. The CLI writes the same record to stdout when invoked as
`veilguard simulate --event`.

```json
{"schema_version":"v1alpha1","action":"block","direction":"response","reason":"detector_match"}
```

| Action | Reason | Meaning |
| --- | --- | --- |
| `redact` | `fields_removed` | In a proxy, the holder successfully resumed the direction after the inspector verified the edited buffer. In a simulation, the engine produced a validated edited body. |
| `block` | `detector_match` | A configured detector matched an original decoded string or member name. |
| `block` | `inspection_rejected` | Scope, headers, body structure, selectors or an inspection limit prevented an approved edit. |
| `block` | `timeout` | The host's buffering or release deadline expired. |
| `block` | `enforcement_failed` | Identity, capacity, pairing, buffer operations or another enforcement prerequisite failed. |

Direction is `request` or `response`, according to the message being processed.
For example, a failed request-side identity check records `request` even on a
response-protection profile. A denial records the filter's decision to block.
A successful resume records local release. Delivery to the recipient requires
separate evidence.

All four fields have a fixed vocabulary. Request paths, bodies, identifiers,
detector values, and policy revisions stay outside the record. Envoy adds its
own log envelope. Keep access and retention controls on the host log. The
adapter has no event queue or external exporter. Logging is best effort, and a
stream cancelled before a decision, an invalid guest configuration, a VM trap
or suppressed host logging can leave a gap. Durable audit delivery remains a
future capability.

## Operator signals

| Signal | Interpretation | Safe action |
| --- | --- | --- |
| Increase in policy blocks | Input or policy changed | Compare revisions and synthetic reproductions |
| Unknown-format blocks | Application protocol changed | Update declared scope or decoder with tests |
| Buffer/resource blocks | Limits or traffic volume exceeded | Inspect aggregate load and capacity budgets |
| Configuration rejection | Invalid or incompatible policy | Restore a reviewed compatible revision |
| VM load/trap failures | Artifact or host incompatibility | Roll back the approved artifact/policy pair |
| Dropped audit events | Export path saturated | Restore telemetry capacity without logging bodies |
| No decisions for expected traffic | Possible attachment or routing gap | Run coverage probes and inspect sanitized deployment state |

## Incident handling

Contain the affected route if protection is uncertain. Preserve minimal metadata
and version/digest evidence in a private incident system. Reproduce using synthetic
data. Review proxy routing, installed configuration, artifact verification, and
recent changes. Raw config dumps can contain secrets; never paste them in public
issues or CI output.

Rollback is a deliberate security operation: pick a known-good signed artifact
and compatible policy revision, canary it, verify block/redact behavior, then
promote. If no safe version exists, deny affected traffic until one does. Coordinate
availability tradeoffs with the route owner rather than silently failing open.

For credential exposure, follow the revocation procedure in the root SECURITY.md.
For an application data incident, notify the designated internal owner through an
approved private channel and follow that organization's incident process. The
project itself does not collect incident payloads.
