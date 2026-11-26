# 7. Deploying with WasmPlugin

## The deployment contract

The required Kubernetes resource is:

```yaml
apiVersion: extensions.istio.io/v1alpha1
kind: WasmPlugin
```

VeilGuard will ship a Rust Proxy-Wasm HTTP filter in an OCI artifact. It will not
require the deprecated ServiceMeshExtension resource or an application sidecar
server of its own. The proxy host remains Envoy; "fully Rust" describes our
application implementation, not the implementation language of Istio or Envoy.

> **Design only:** no `.wasm` module or OCI image has been released. The following
> template intentionally contains invalid placeholders. It documents the desired
> contract and is not ready to apply to a cluster.

## A deliberately scoped template

The source of truth is `deploy/istio/wasmplugin.yaml.example` at the repository root:

```yaml
{{#include ../../deploy/istio/wasmplugin.yaml.example}}
```

`SERVER` selects traffic inbound to the selected workload. The response rule
inspects the response on those streams; it does not imply inbound request-only
inspection. For outbound AI calls, use a separately reviewed `CLIENT` selection
at an egress-capable proxy. Avoid overlapping plugin attachments that inspect or
mutate the same message twice.

The template uses `STATS` as the initial candidate phase so request-side DLP runs
after Istio authentication and authorization. `AUTHZ` is after authentication but
before authorization; its name does not mean authorization has already completed.
Phase and priority require testing with the actual filter chain. Response callbacks
run in reverse order, which affects compression and mutation boundaries.

`FAIL_CLOSE` addresses fatal plugin loading/runtime errors. It does not implement
policy failures, parser errors, body limits, or redaction failures; VeilGuard must
block those itself. A missing plugin attachment is also not a plugin crash, so
deployment coverage checks and routing restrictions remain essential.

Use an OCI digest from the release manifest. A registry credential is a Kubernetes
Secret reference in the same namespace, never an inline value in this file.
Do not confuse the OCI manifest digest with the raw Wasm file checksum. Signature
verification belongs in admission/promotion; a digest establishes identity of
bytes, not who approved them.

These field semantics come from the [Istio WasmPlugin reference](https://istio.io/latest/docs/reference/config/proxy_extensions/wasm-plugin/).
They must also be validated against the CRD installed in the target cluster.

## Attachment matters

| Deployment | Candidate attachment | Release condition |
| --- | --- | --- |
| Selected sidecar | Namespace-local `selector.matchLabels` | Prove inbound/outbound coverage and TLS visibility |
| Selected gateway | Explicit gateway workload selector or supported target reference | Prove request/response chain, route scope, and authenticated context |
| Ambient waypoint | Version-supported `targetRefs` | Separate matrix entry and tests; selector is not sufficient |
| Ambient ztunnel | Not a target for HTTP body DLP | Unsupported |

Never omit the selector casually: namespace/root-namespace scope can expand the
blast radius. Do not combine `selector` and `targetRefs`. Keep a canary deployment
and revision-specific rollout plan. The exact OpenShift Service Mesh 3 minor,
Istio revision, Envoy image digest, and gateway/sidecar topology are still open
deployment inputs. This repository claims no tested matrix yet.

## Compatibility spike: 0.1 acceptance gate

1. Pin the chosen proxy image, CRD version, Rust SDK, and target; start with
   `wasm32-unknown-unknown` as a candidate. Do not assume WASI imports are supported.
2. Build a minimal `cdylib` and verify exported Proxy-Wasm ABI symbols and imports.
3. Package it using the host-supported OCI layout and prove loading by digest.
4. Test request and response callbacks, pause/resume, end-of-stream, empty bodies,
   and local denial before any protected byte or header can escape.
5. Verify trusted identity properties, configuration updates, per-stream isolation,
   and filter ordering with synthetic traffic.
6. Force a trap, missing artifact, invalid digest, invalid config, resource limit,
   and proxy restart. Confirm the intended blocking behavior at the wire.
7. Record the complete tested matrix and promotion/rollback procedure.

A core-only Wasm compilation in current CI is useful portability evidence; it
does not validate the ABI, host imports, or deployment.

## Future installation procedure

Once a compatible release exists, choose its immutable artifact, replace the
template placeholders, validate against the actual CRD with server-side dry run,
and canary it on synthetic routes. Prove coverage and blocking before promoting
real traffic. Apply network restrictions so traffic cannot evade the proxy.
Rollback selects a known good artifact **and** compatible policy revision; removing
the filter is a security-impacting change, not a routine health fix.

See [OpenShift Service Mesh 3.2 release notes](https://docs.redhat.com/en/documentation/red_hat_openshift_service_mesh/3.2/html-single/release_notes/index)
for vendor feature/support context. Upstream Istio behavior is not automatically
a promise of support in a particular vendor build.
