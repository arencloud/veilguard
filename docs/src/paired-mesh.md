# Paired mesh validation · prove the boundary on the wire

> **Historical investigation.** The observations and artifact hashes below retain
> their original scope. See [current Phase 1 acceptance](phase1.md) and the
> [authenticated lab procedure](mesh-acceptance.md) for the current contract.

**Experimental evidence · 2026-11-27 · `0.1.0-dev.0` · Phase 1 remains open**

The paired Rust module now passes a first synthetic request/response matrix
through actual sidecar, ingress gateway, egress gateway-hop, and ambient waypoint
attachments. These tests use ordinary `extensions.istio.io/v1alpha1` WasmPlugin
resources. No CRD, shared control plane, or proxy binary was patched. The
unavailable `allow_on_headers_stop_iteration` option remains absent.

![A deny barrier protects enrollment while both filters are installed and checked; synthetic traffic proves behavior before a guarded rollout or removal.](assets/pair-enrollment.svg)

## What passed, and what it proves

| Check | Sidecar | Ingress | Egress hop | Waypoint |
| --- | --- | --- | --- | --- |
| Active ordered pair, matching policies, fail-closed V8 local-file configuration | Pass | Pass | Pass | Pass |
| Independent deny barrier; no recipient headers | Pass | Pass | Pass | Pass |
| Exact fixture request and response | Pass | Pass | Pass | Pass |
| Request with a modified last byte; zero recipient headers | Pass | Pass | Pass | Pass |
| Rejected response; original protected header absent | Pass | Pass | Pass | Pass |
| Valid chunked response | Pass | Pass | Pass | Pass |
| Oversized response rejected | Pass | Pass | Pass | Pass |
| Valid request succeeds after ordinary negative cases | Pass | Pass | Pass | Pass |
| Chunked request accepted; modified chunked request reaches no recipient headers | Pass | Pass | Pass | Pass |
| Fixed/chunked mismatch, empty/oversized response, and timeout preserve no protected headers or fixture bytes | Pass | Pass | Pass | Pass |

The body matrix deliberately disables the guest identity requirement to isolate
buffering behavior. It is **not** an authenticated deployment acceptance matrix.
The gateway hops use synthetic HTTP; external routing enforcement, gateway TLS
termination/origination, and alternate egress paths are not established by these
results. Response rejection may reset the stream or produce a proxy error; a
specific HTTP status is not the protection contract.

Separate identity checks required the waypoint's trusted
`io.istio.peer_principal`: eight consecutive fresh requests succeeded. A workload
L4 AuthorizationPolicy permitting only the waypoint service account rejected
direct workload access with no recipient headers. This exercises a concrete
bypass path, not every possible path through the mesh. Istio documents
[requiring traffic through a waypoint](https://istio.io/latest/docs/ambient/usage/waypoint/).

With the sidecar's direct mutual-TLS identity check enabled, five of eight fresh
requests succeeded; the others denied. The earlier
[TLS-resumption investigation](host-integration.md) remains relevant, but this
sample alone does not identify each failed handshake. No certificate check was
weakened and no EnvoyFilter workaround was installed. Sidecar identity stability
therefore remains a Phase 1 exit gate.

The public record contains fixed outcomes and artifact checksums only. Namespace
names, addresses, trust-domain values, credentials, proxy configuration, and raw
diagnostics remain private. All traffic uses the fixed synthetic fixture.
The sanitized machine-readable record is
`tests/mesh/phase1-paired-evidence.json`. The three temporary namespaces were
removed after validation. Final checks confirmed that the installed WasmPlugin
CRD and existing control-plane specifications were unchanged.

## Fault configurations and response evidence

The separate paired fault build was exercised with a request-triggered trap and
guest memory exhaustion in each role at each attachment: **16 configurations**.
For each, three synthetic requests denied with zero recipient headers; after
restoring the normal artifact, two valid requests succeeded. The sidecar and
gateway fault cases disabled guest identity; the waypoint required trusted peer
identity. These do not test host process memory pressure or concurrent faults.

Runtime counters/logs were not retained at each injection in this first run.
These historical results establish denial and recovery under those configurations,
but cannot distinguish an executed trap/OOM from artifact or activation failure.
A [separate instrumented follow-up](mesh-runtime.md) now attributes all 16 cases
using fresh guest counters and host runtime errors. It also extends HTTP/2 tests
to the four actual application attachments. Its artifacts and evidence are
recorded separately; the original JSON record remains unchanged.

The bounded observer in `tests/host/probe.py` records headers before reading the
body and preserves already received bytes across reset/incomplete-read failures.
A regression test deliberately returns a truncated fixture with its protected
header and confirms that this evidence cannot disappear. All four response
profiles were repeated with this observer; a reset alone is never counted as
proof that nothing escaped.

## Guarded rollout evidence

The identity-enabled waypoint passed a scoped lifecycle sequence. A verified
DENY barrier kept recipient headers at zero while the back holder was removed.
Restoring the pair restored acceptance. With both filters still enrolled,
changing only the front revision denied new requests with zero recipient headers;
updating the back to match restored acceptance. The same sequence passed during
rollback. These were sampled probes around completed updates, not continuous
traffic across every transition or a proof of every worker's active revision.

## Choose the actual application attachment

The sidecar profile uses a workload selector and `match.mode: SERVER` on the
application port. Each Gateway API ingress/egress profile uses matching Gateway
`targetRefs` for its two filters, with descending priorities in the same phase.

The accepted waypoint profile uses **Service `targetRefs`**, scoped to the
protected application service. Do not copy a sidecar port selector into a waypoint
manifest without inspecting its generated listeners: the tested port-restricted
Gateway attachment did not select the intended application chain. The Service
attachment selected one active HTTP chain and passed wire tests. These mechanisms
already exist in the [WasmPlugin API](https://istio.io/latest/docs/reference/config/proxy_extensions/wasm-plugin/).

```yaml
# Apply the same attachment to BOTH ordinary WasmPlugin resources.
targetRefs:
  - group: ""
    kind: Service
    name: REPLACE_LAB_SERVICE
# No sidecar selector or copied sidecar match rule in this waypoint profile.
```

Ambient L4 transport alone cannot run HTTP Wasm. The waypoint must be selected,
ready, and on the effective path. Its L7 authorization barrier and the workload's
L4 policy have different jobs: the first closes application traffic during
enrollment; the second prevents the tested direct-workload bypass.

## Review private configuration with the Rust CLI

`veilguard pair-check` reads at most **256 KiB** from stdin. Supply one selected
HTTP filter chain, its resolved ECDS resources, and the expected front/back names:

```json
{
  "pair_names": ["front-extension-name", "back-extension-name"],
  "http_filters": [
    {"name": "front-extension-name", "config_discovery": {}},
    {"name": "back-extension-name", "config_discovery": {}}
  ],
  "extensions": []
}
```

This intentionally incomplete example exits `3`: its extension resources are
missing. For real input, `extensions` contains each ECDS resource's `name` and
HTTP Wasm `typed_config`. Inline HTTP filter configurations are also supported.
The command checks adjacency/order, resolution, role/configuration agreement,
fail-closed behavior, V8, and local-file code configuration. Disabled/optional
peers and discovery defaults are rejected. Critical duplicate fields, ambiguous
sources, unsupported guest configuration, and fault-injection policies cannot
receive a passing report.

```sh
cargo build -p veilguard-cli --locked
target/debug/veilguard pair-check < tmp/selected-chain.json
```

The report consists only of fixed booleans. Exit `0` means the selected static
checks pass, `3` means a required check fails, and `2` means malformed, oversized,
or unreadable input. Input values never appear in diagnostics. Native schema
review does not enable the `paired-filter` feature in a normal Wasm build.

For a full private admin dump, prepare a local JSON envelope with `pair_names`
and `config_dump`. The helper checks every **active or static** HTTP chain that
contains either named peer; warming chains cannot substitute for active chains:

```sh
python3 scripts/check-pair-dump.py < tmp/private-dump-envelope.json
```

The envelope is bounded to 16 MiB. The helper calls the Rust CLI and emits only
a count and fixed booleans; it never prints extracted configuration. Keep these
inputs under ignored `tmp/` and out of CI artifacts.

Neither tool determines which listeners ought to be protected, verifies routing
coverage or route overrides, attests module bytes, proves identity provenance,
or verifies all workers. An ECDS dump can advertise a rejected update while a
worker retains its previous policy. The reports explicitly keep
`artifact_verified`, `identity_verified`, and `deployment_certified` false.
Review other extensions as trusted code and allow only one VeilGuard pair per
chain. Static checks must be followed by positive and negative wire probes.

## Enrollment and removal procedure

1. Establish an isolated synthetic fixture with known working connectivity.
   Select the existing mesh revision and its namespace discovery labels. Confirm
   workload readiness, service endpoints, and a successful baseline before
   attributing a network failure to VeilGuard. The test fixture has an explicit
   `--ipv6` option for dual-stack listening.
2. Apply a narrowly scoped AuthorizationPolicy DENY barrier. Probe it and check
   the recipient's header counter before installing either peer. An API write
   or a ready pod is not an acknowledgment of effective policy.
3. Install back, then front, using the same pinned artifact, target, traffic
   match, phase, and policy binding. Check every relevant active chain locally.
4. Open only the isolated synthetic workload for acceptance probes. Require a
   valid fixture to succeed, negative requests to reach zero recipient headers,
   negative responses to expose no original protected headers, and subsequent
   valid traffic to recover. Restore the barrier after testing.
5. Before removing either peer, restore the independent barrier and verify it on
   the wire. After restoration or upgrade, repeat static and traffic checks.

The [runtime follow-up](mesh-runtime.md) observed mixed acceptance/denial after
a barrier update before later probes denied. A fixed sleep or successful API
write cannot replace the wire check, and sampled denial cannot certify all workers.

This is an operator procedure with scoped lab evidence, **not an atomic installer
or drift controller**. It does not prevent an independently authorized actor from
deleting the holder and the barrier. Do not enable the exact-fixture acceptance
mode for ordinary application traffic. Continuous rollout traffic, worker-level
acknowledgment, broader fault/identity profiles, and resource sizing remain in the
[Phase 1 ledger](phase1.md).

## Artifact identity

The earlier body matrix on this page used the artifact recorded in
`tests/mesh/phase1-paired-evidence.json`. Its Wasm SHA-256 is
`e9f97a529ae133cd37f50680c73df30a9cce3bcd9e175a51b1020293c8c66583`.
The OCI image contains only `plugin.wasm`, `LICENSE`, and `NOTICE` in one verified
layer. After restoration in that run, the agent's cached module file matched this SHA-256 at each
tested proxy. This is a sampled file checksum, not signed provenance or proof of
every worker's active module.
The current pin below identifies the newer normal module from the
[runtime/HTTP/2 follow-up](mesh-runtime.md), whose source changes also changed
the normal Wasm checksum. Do not use it to relabel the older body measurements.
Publication is not promotion: version, schema, and production-support status remain unchanged.

```json
{{#include ../../deploy/istio/phase1-paired-artifact.json}}
```
