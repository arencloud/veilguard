# 7. Deploying with WasmPlugin

## Use the existing extension API

```yaml
apiVersion: extensions.istio.io/v1alpha1
kind: WasmPlugin
```

VeilGuard's current host prototype composes **two instances of one Rust Wasm
module inside Envoy**. It requires neither ServiceMeshExtension nor a separate
VeilGuard server. Istio and Envoy remain the host platform; our application code
is Rust. No CRD, shared control-plane, or proxy patch is part of installation.

These templates are deliberately **deny-only and laboratory-only**. The optional
synthetic mode recognizes one fixed fixture; it is not DLP. Use the exact paired
artifact, both roles, mandatory identity, and the
[authenticated enrollment procedure](mesh-acceptance.md). An absent holder can
expose headers; `FAIL_CLOSE` alone does not protect a missing attachment.

## Choose an explicit profile

| Profile | Both resources target | Identity and coverage requirement |
| --- | --- | --- |
| Inbound sidecar | The same namespace-local workload selector and SERVER match | STRICT mutual TLS; reviewed mandatory client-TLS listener |
| Ingress gateway | The same Gateway target reference | `istio` Gateway class; mandatory client mutual TLS; inspected HTTP after termination |
| Egress gateway | A separate, explicitly selected Gateway | Same authenticated listener contract; restrict the intended recipient against bypass |
| Ambient waypoint | The same enrolled Service target reference | `istio-waypoint` L7 Gateway, authenticated HBONE state, direct-workload bypass restriction |
| Ambient ztunnel alone | Unsupported | No HTTP Wasm extension point |

Sidecar application-plaintext outbound identity, anonymous ingress, and full
external egress routing are separate future profiles. Attaching a filter to an
egress gateway does not force applications to use that gateway. Read the precise
[Phase 1 limits](phase1.md#limits-that-remain-after-this-milestone).

## Pin the normal paired artifact

```json
{{#include ../../deploy/istio/phase1-paired-artifact.json}}
```

Use the OCI manifest digest in `url`; do not substitute the raw module checksum.
`WasmPlugin.sha256` also refers to the image digest for OCI loading. Independently
hash the agent's cached module when attesting guest bytes. Fault-enabled images
under `deploy/istio/lab/` must never be used as normal artifacts.

Registry authentication belongs in a same-namespace Kubernetes Secret reference,
never in these manifests or command-line credentials. A digest identifies bytes;
it does not establish publisher approval. Signed promotion is later hardening work.

## Sidecar example

Replace every `REPLACE_*` value, including the image digest, in the source
`deploy/istio/paired.yaml.example`. Establish and verify the independent ingress
barrier before changing enrollment. Install back, then front; resource creation
order is not an activation acknowledgment.

```yaml
{{#include ../../deploy/istio/paired.yaml.example}}
```

The tested namespace also uses `PeerAuthentication` STRICT and an explicit
`DestinationRule` with `ISTIO_MUTUAL`. The TLS preflight and negative certificate
probes must pass before selecting `validated_mtls_listener`. Do not use that
identity source on an optional-client-certificate listener.

## Gateway example

For either selected ingress or egress Gateway, use the following pair. A unique
pair name allows separate gateways in the same disposable namespace. The tested
listener is HTTPS on 8080 with `tls.mode: Terminate` and
`gateway.istio.io/tls-terminate-mode: ISTIO_MUTUAL`; see the existing
[Istio gateway TLS configuration](https://istio.io/latest/docs/tasks/traffic-management/egress/egress-gateway-tls-origination/).

<details>
<summary>Show the paired gateway template</summary>

```yaml
{{#include ../../deploy/istio/paired-gateway.yaml.example}}
```

</details>

## Ambient waypoint example

Create an L7 waypoint and enroll the Service before attaching this pair.
`targetRefs` selects an attachment; it does not perform enrollment. Verify the
actual HBONE trust boundary and restrict direct workload access to the waypoint
identity. See the [Istio waypoint extension guide](https://istio.io/latest/docs/ambient/usage/extend-waypoint-wasm/).

<details>
<summary>Show the paired Service-targeted waypoint template</summary>

```yaml
{{#include ../../deploy/istio/paired-waypoint.yaml.example}}
```

</details>

## Verify what the proxy actually runs

Both roles have identical scope and policy, apart from complementary roles.
Higher priority runs first within a phase. `STATS` places the pair after Istio
authentication/authorization; response callbacks run in reverse order. Confirm
actual adjacency and ordering on every selected application listener, including
other installed extensions. One pair per chain is the current supported shape.

`veilguard pair-check` reviews bounded selected-chain JSON; `veilguard tls-check`
reviews a selected downstream TLS socket and its resolved active validation
secret. They print fixed checks and never configuration values. Neither proves
activation, routes, identities, artifact provenance, or every worker by itself.
Use private active dumps, cached-byte checks, and positive/negative wire probes.

Seal plugin mutations outside verified maintenance. On update or rollback,
restore the barrier, terminate old proxy connections, select compatible policy
and artifact together, verify the complete pair, and seal again before reopening.
The [acceptance runner](mesh-acceptance.md) exercises that sequence with synthetic
traffic and recipient counters. It is not a production deployment controller.

The API field definitions are maintained by
[Istio](https://istio.io/latest/docs/reference/config/proxy_extensions/wasm-plugin/).
Validate templates against the installed API with server-side dry run. Upstream
behavior is not a vendor support promise for a custom Wasm module.

The older `wasmplugin.yaml.example`, `gateway.yaml.example`, and
`waypoint.yaml.example` are single-filter denial experiments. They do not replace
the paired templates above and cannot provide complete body inspection on the
stock host. The archived host patch and resumption-disabling EnvoyFilter are not
installation requirements.
