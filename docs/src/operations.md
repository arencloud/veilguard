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

The planned event schema contains a bounded decision category, fixed reason code,
approved policy revision, detector category/count, and coarse duration/size bucket.
Only operator-assigned, reviewed rule/route IDs are permitted; never derive IDs
from message content. Even metadata may be sensitive and needs access control,
retention limits, and documented deletion.

Never export bodies, authorization headers, cookies, URL queries, exact matches,
dynamic JSON keys, raw tenant identifiers, payload hashes, or request-provided
correlation IDs. Metrics labels must come from a small closed vocabulary. Trace
links require an independently reviewed opaque correlation design.

Audit delivery is bounded and asynchronous. If the queue is full, increment a
fixed-category dropped-event counter; do not block forever or dump payloads to a
fallback log. For routes requiring durable audit evidence, define an explicit
fail-closed admission policy and prove the exporter acknowledgment semantics
before offering that guarantee. The initial design does not promise durable audit.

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
