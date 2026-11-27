# Archived Istio host-option experiment

**Locally verified on 2026-11-27. Not submitted upstream, released, or deployed.**

Retained as research evidence only. VeilGuard requires unmodified Istio / Service
Mesh; these patches are outside the delivery plan. See the
[stock-host feasibility results](../../docs/src/stock-host.md).

This patch bundle makes the proposed `allowOnHeadersStopIteration` setting travel
from `WasmPlugin` through Istio's extension translation, HTTP filter generation,
and agent local-file rewrite to Envoy. It preserves an omitted value and explicit
false/true values. VeilGuard remains a Rust application; the Go changes here are
proposed changes to its external Istio host, plus local verification tooling.

Read the [integration chapter](../../docs/src/istio-proposal.md) for results and
deployment boundaries. The existing deployment templates still target the stock
API and do not contain this proposed field.

## Review the bundle

| File | Purpose |
| --- | --- |
| `pins.json` | Exact upstream revisions, patch hashes, generation tools, and tested Envoy image |
| `api.patch` | Optional fields on WasmPlugin and WasmConfig, generated Go/HTML/CRD output, and presence round-trip test |
| `istio.patch` | Translation and HTTP host-option propagation, HTTP-only validation, CRD mirror, and focused tests |
| `emit-host-configs_test.go` | Local test overlay exporting synthetic configurations from the actual patched code and agent rewrite |
| `NOTICE` | Upstream source attribution |

The proposed protobuf field numbers are `WasmPlugin:17` and `WasmConfig:11` at
the pinned revisions. Names and numbers require upstream review before adoption.
The setting appears at `WasmPlugin.spec.allowOnHeadersStopIteration`; the shared
TrafficExtension representation carries it at
`TrafficExtension.spec.wasm.allowOnHeadersStopIteration`. Existing WasmPlugin
users do not need to change resource kind for this proposal.

The field is a `google.protobuf.BoolValue`, so omission does not become an
explicit false. JSON null retains the unset state. HTTP and unspecified/default-HTTP plugin types accept all three
states. Network plugins reject any configured value, including false, in both
Go validation and generated Kubernetes CEL rules. Guest `pluginConfig` is not
used to transport the host flag.

## Reproduce from fresh checkouts

Prerequisites: Git, Go with toolchain download support, Python 3.10+, rustup and
Docker. Public dependencies are downloaded. Run from the VeilGuard repository:

```sh
python3 scripts/verify-istio-integration.py
```

The script verifies patch hashes, fetches the exact public source commits, checks
and applies both patches in fresh restricted `tmp/istio-verify-*` directories,
uses a local `istio.io/api` replacement, and runs focused upstream tests. It then
builds VeilGuard and runs the generated unset/false/true configurations against
the pinned Envoy image. The Go toolchain is selected from `pins.json`.

The source trees and diagnostics remain local and ignored. Each test stage gets
a separate private log; the terminal prints stage results only. A failure leaves
the checkouts for local review. Docker host tests remove their owned containers
and networks in `finally`. No Kubernetes credentials, registry publication, or
existing source checkout is used. The manual GitHub workflow performs the same
verification and does not upload raw logs.
Ordinary CI runs `python3 scripts/verify-istio-integration.py --check-only` to
check source pins and patch hashes without fetching or building upstream code.

## Regenerate after changing the proposal

Generated files are included in the patches, so verification does not need Buf
or generator installation. To revise the proposal, install the generation tools
at the versions recorded in `pins.json`, change the two API proto files, then:

1. Use API's `buf.gen-golang.yaml` for the two modified proto files.
2. Run `protoc-gen-crd` through Buf with `strategy: all` across the API's normal
   CRD paths: networking, security, type, analysis, authentication, meta, telemetry
   and extensions. Preserve the other CRDs in the aggregate file.
3. Run `protoc-gen-docs` with the options in API's `buf.gen.yaml` for those two
   proto files. The deepcopy and JSON shims use generic protobuf operations and
   need no field-specific changes.
4. Mirror `api/kubernetes/customresourcedefinitions.gen.yaml` to Istio's
   `manifests/charts/base/files/crd-all.gen.yaml`. Keep this change scoped; do not
   run unrelated Gateway API upgrades.
5. Re-export the source diffs, update patch hashes, and rerun the fresh-checkout
   verification. Keep the local module replacement and export overlay out of
   the upstream patch.

The reproduction test uses a synthetic artifact cache stub to resolve a module
to `/lab/module.wasm`. It exercises the real agent rewrite but does not fetch OCI
or establish module provenance. The real module is mounted into the local Envoy
test. Actual mesh attachment, identity, artifact verification and rollout tests
remain required before this can become a supported integration.
