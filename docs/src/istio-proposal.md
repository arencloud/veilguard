# Archived research · Istio buffering patch

**Archived experiment · 2026-11-27 · outside the delivery plan**

VeilGuard must work with unmodified Istio / Service Mesh. This patch is retained
to explain a host finding, not as installation guidance or a Phase 1 dependency.
No patch was deployed or submitted upstream. Continue with the
[stock-platform feasibility results](stock-host.md).

The buffering blocker now has a working patch against pinned Istio API and
control-plane sources. With that patch, a WasmPlugin host option survives
translation and the agent rewrite, and the resulting configuration passes the
local Envoy body-protection tests. This closes the local propagation experiment;
it does not make the option available in stock Istio or complete Phase 1.

![The proposed optional WasmPlugin field survives conversion to TrafficExtension, HTTP host configuration generation, and the agent local-file rewrite before reaching Envoy.](assets/istio-host-option.svg)

## Follow the setting end to end

The proposal adds `allowOnHeadersStopIteration` to the WasmPlugin API and to its
shared WasmConfig representation. The application still uses
`extensions.istio.io/v1alpha1`, kind `WasmPlugin`. At the pinned control-plane
revision, Istio converts that resource to a synthetic TrafficExtension before
building its HTTP Wasm filter; changing only the legacy API would lose the value.

The implementation forwards the optional value into Envoy's
`PluginConfig.allow_on_headers_stop_iteration`. The existing agent rewrite then
resolves the module source to a local filename while preserving the option.
It never becomes part of the guest's policy JSON.

| Input | API / translation | Envoy host configuration | Local wire result |
| --- | --- | --- | --- |
| Omitted | Presence remains absent | Host field omitted | Fixture times out closed; no recipient request headers |
| `false` | Explicit false retained | Host field false | Same bounded denial |
| `true` | Explicit true retained | Host field true | Exact fixture passes; late request mismatch, response mismatch and response timeout deny |
| Any explicit value with `type: NETWORK` | Go and CRD CEL validation reject | Not an HTTP host contract | No network-filter support claim |

The generated configurations also pass through VeilGuard's Rust `host-check`:
enabled returns `0`, omitted/false return `3`, and deployment certification stays
false in every case. Positive acceptance is established by wire behavior, not by
the static check alone. The lab explicitly acknowledges synthetic mode and
disables peer identity only for these local propagation tests.

## Review and reproduce

The review bundle in `integrations/istio/` contains two patches, exact
source revisions, patch checksums, generation tool versions, and an export-test
overlay. It includes generated protobuf code, API HTML documentation, and the
CRD schema in both repositories. The current source bases are:

- [Istio API revision 60a1950](https://github.com/istio/api/tree/60a1950225dcceec27dc1543d736a1099169c779).
- [Istio control-plane revision 8453679](https://github.com/istio/istio/tree/84536798df400089b28d468802dbb3882bb44b44).

```sh
python3 scripts/verify-istio-integration.py
```

The command creates fresh local checkouts, verifies and applies the pinned
patches, runs the focused Go tests, builds the normal Rust Wasm artifact, and
exercises Istio-generated configurations on Envoy 1.40.2. The manual
**Archived Istio host-option experiment** workflow runs the same command. Local
success does not imply that the GitHub workflow has run.

Checks now passing locally:

- Protobuf wire and JSON round trips preserve omitted, false and true states;
  JSON null retains the unset state in both API and CRD validation.
- WasmPlugin translation and HTTP filter generation preserve the host option
  without changing guest configuration.
- Agent remote-to-local configuration conversion preserves the option.
- Generated CRDs pass the Kubernetes validation library; their CEL rules reject
  the network-plugin combination, and OpenAPI rejects a string in place of a boolean.
- Real Envoy receives the generated host configurations and exhibits the
  expected request/response boundary on the normal VeilGuard module.

The artifact cache is stubbed in the export test. It returns one fixed laboratory
filename; no registry credentials or real cluster configuration enter the test.
This proves the agent's configuration rewrite, not its OCI fetch or checksum
implementation. Kubernetes validation-library tests are not a live API-server
admission test. The new patch changes Istio's Go host code; VeilGuard's runtime
and normal Wasm artifact remain Rust and unchanged.

## Why this is outside the delivery plan

The proposed field is **not available in the stock API**. Older CRDs may reject
or prune it, and older control planes may ignore it. Do not add it to existing
deployment manifests and infer protection from successful resource creation.
The field name, protobuf tags, API stability, generated artifacts and host-version
requirements still need upstream review or an explicitly maintained distribution.
The patches have not been sent to an upstream issue or pull request.

Matching patched CRDs and Istiod would create a custom platform dependency and
violate the project's deployment constraint. An isolated Istiod revision would
not isolate cluster-scoped CRDs either. No shared cluster CRD, mesh revision,
or production configuration was changed during this work.

The local evidence remains reproducible for historical review. Its success does
not count toward stock-platform acceptance. Identity hardening, artifact checks,
bypass routes, resource pressure and rollout tests remain in the
[Phase 1 ledger](phase1.md), after the stock buffering feasibility gate.
