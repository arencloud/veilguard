# Stock-platform feasibility · measure before promising

> **Historical investigation.** The observations and artifact hashes below retain
> their original scope. See [current Phase 1 acceptance](phase1.md) and the
> [authenticated lab procedure](mesh-acceptance.md) for the current contract.

**2026-11-27 · single-filter investigation · `0.1.0-dev.0`**

**Follow-up:** the [paired-filter implementation](paired-filter.md) now passes
local whole-body tests with the host option absent. The findings below describe
one filter, not every possible composition. Pair installation and mesh acceptance
remain open, including a reproduced missing-holder header escape.

VeilGuard targets released Istio / Red Hat OpenShift Service Mesh features through
`extensions.istio.io/v1alpha1`, kind `WasmPlugin`. It must not require custom CRDs,
a patched control plane, or a custom proxy build. Ambient HTTP inspection runs at
an L7 waypoint; ztunnel alone is not an HTTP Wasm host. These constraints and the
whole-message protection boundary are recorded in [ADR-010](decisions.md#adr-010--unmodified-platforms-and-an-explicit-feasibility-gate).

The focused experiment below did **not** find a working buffering path for the
current Rust SDK / ABI on the pinned default host. The application still denies
protected traffic when inspection cannot complete. Passing this regression test
means the limitation was reproduced, not that Phase 1 is complete.

![Default Pause holds headers but suppresses body callbacks. Early Continue exposes headers before a decision. The unavailable host option works only as a laboratory control.](assets/stock-host.svg)

## Separate the guest contract from host behavior

The [Proxy-Wasm 0.2.1 specification](https://github.com/proxy-wasm/spec/blob/main/abi-versions/v0.2.1/README.md)
defines Continue and Pause for HTTP callbacks and describes body callbacks while
processing is paused. SDK 0.2.5 exposes those two actions. That abstract contract
alone is insufficient to establish the tested host's header/body behavior.

Envoy defaults `allow_on_headers_stop_iteration` to false. Its embedded host
maps a paused headers callback to stopping all iteration unless that option is
enabled; body callbacks then do not arrive while the headers remain held. See
the [Envoy implementation](https://github.com/envoyproxy/envoy/blob/v1.40.2/source/extensions/common/wasm/context.cc)
and [Proxy-Wasm host conversion](https://github.com/proxy-wasm/proxy-wasm-cpp-host/blob/master/src/context.cc).

The [WasmPlugin API](https://istio.io/latest/docs/reference/config/proxy_extensions/wasm-plugin/)
does not expose this host option. `pluginConfig` is application configuration;
placing the option there cannot change the host's callback mapping. A field in
Envoy's API is not automatically a field in Istio's CRD.

## Reproduce the experiment

```sh
bash scripts/build-wasm.sh
bash scripts/build-callback-probe.sh
python3 scripts/test-stock-host.py \
  --image envoyproxy/envoy@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb
```

Requirements are the pinned Rust toolchain, its Wasm target, Python 3.10+, and
Docker. The command uses no Kubernetes context, credentials, or registry login.
All traffic is synthetic, published ports bind to loopback, and the runner removes
its containers and network in `finally`. Logs and fixed-category result records
remain under ignored, restricted `tmp/host-*`. CI does not upload them.

`tests/host/callback-probe` is an independent Rust test crate with its own lockfile,
outside the application workspace. Its artifact stays under `target/`, never
`dist/`, and is not selected by the packaging script. It is deliberately unsuitable
for enforcement: it can continue headers, always pauses the selected body, and
does not implement timeouts, identity validation, or content inspection.

The microscope records three fixed counters: header callbacks, body callbacks,
and body end-of-stream callbacks. It never reads payloads or identity values.
Request tests withhold the last byte, check the recipient's header counter, then
send a synthetic mismatch. Response tests check the actual downstream socket for
the original response header sentinel. Fixed-length and chunked HTTP/1.1 framing
run in both directions. The separate normal-adapter checks require timeout denial
with the host field absent, including removal of original response headers.

## Observed results

The following four cases each run in two directions and two framing modes:
**16 callback cases**, plus **four normal-adapter denial cases**.

| Host setting | Guest header action | Body / EOS callbacks | Original headers reach recipient | Whole-message gate |
| --- | --- | --- | --- | --- |
| Omitted | Pause | No | No during observation | Fails: cannot finish inspection |
| Explicit false | Pause | No | No during observation | Same blocker |
| Omitted | Continue | Yes | Yes, before decision | Fails: premature release |
| Explicit true, laboratory control | Pause | Yes | No during observation | Demonstrates needed behavior; unavailable through stock WasmPlugin |

The control distinguishes callback starvation from a broken probe, bad fixture,
or unavailable recipient. The normal adapter's four cases still return its fixed
timeout denial. The production-candidate module, policy schema, and OCI reference
are unchanged by this experiment.

This is local Envoy **1.40.2 / V8 / ABI 0.2.1 / Rust SDK 0.2.5** evidence. It is
not a new Service Mesh certification or proof about every Envoy build, ABI,
protocol, or possible integration. The microscope does not test HTTP/2, identity,
or mesh routing. Earlier option-enabled [HTTP/2 tests](host-lifecycle.md) remain
separate evidence; they cannot turn the missing stock setting into a pass.

## What is ruled out, and what remains a decision

- Early header continuation violates the current request and response protection
  boundary even if the body is later rejected. It is not an acceptable fix.
- A timer, body length, or a buffer snapshot is not a substitute for a trustworthy
  end-of-stream signal. No timer-based early release is implemented.
- Renaming an ABI marker is not an ABI implementation. Any alternative ABI would
  need genuine implementation, documented host support, and the same wire tests.
- The [archived Istio patch](istio-proposal.md) explains the host setting, but
  adopting a custom CRD/control plane violates the platform requirement.
- EnvoyFilter is not a universal supported escape hatch: Istio's
  [ambient guidance](https://istio.io/latest/docs/ambient/usage/l7-features/)
  discourages and does not support it for waypoints, while Red Hat's
  [Service Mesh feature table](https://docs.redhat.com/en/documentation/red_hat_openshift_service_mesh/3.3/html/release_notes/ossm-release-notes-feature-support-tables)
  restricts its support to explicitly documented uses. API schema presence alone
  does not establish support for this purpose.

The [paired candidate](paired-filter.md) demonstrates that earlier filters can
inspect bodies while a companion holds headers on the unmodified local host.
It must still establish safe enrollment and mesh behavior. If this cannot be
established, the project needs an explicit decision between
changing the integration architecture and changing the protection contract.
A separate Rust inspection proxy would be an architecture change requiring its
own routing, bypass, and identity design; header-only or observational protection
would be a scope change. Neither is implemented or assumed approved.

Keep Phase 1 open and retain `0.1.0-dev.0`. Once a stock-platform candidate passes
the boundary test, resume the four-attachment matrix, identity/resumption work,
artifact activation, failure handling, and rollout gates in the [Phase 1 ledger](phase1.md).
