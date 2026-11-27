# Phase 1 · Prove the host

**Phase 1 complete · 2026-11-27 · workspace `0.1.0` · experimental**

VeilGuard uses two ordinary `extensions.istio.io/v1alpha1` WasmPlugins to inspect
complete bounded messages before releasing request or response headers. The Rust
module needs no custom host buffering option, Istio/Service Mesh CRD change,
shared control-plane modification, or patched proxy. The
[paired-filter chapter](paired-filter.md) explains the composition; the
[authenticated acceptance guide](mesh-acceptance.md) supplies the repeatable lab.

This milestone proves a host boundary. The prototype accepts only the exact
30-byte body `{"fixture":"veilguard-phase1"}` in explicitly acknowledged lab mode;
otherwise it denies. It is not yet a JSON policy engine, detector, redactor, or
production DLP service. Phase 2 implements the first real bounded JSON policy.

![Front and back filters cooperate inside one proxy, inspecting a complete message before its headers and body leave the protected boundary.](assets/paired-filter.svg)

## Acceptance ledger

All seven authenticated mesh stages passed for sidecar, ingress, egress-hop,
and waypoint attachments using the exact `0.1.0` artifacts below. The sanitized
record is `tests/mesh/phase1-acceptance.json`, reproduced below.
Each stage has a successful private receipt attesting stable recipient/probe
processes, matching module hashes, and unchanged platform specifications.
All owned test namespaces and admission resources were removed after verification.

| Gate | Evidence and boundary |
| --- | --- |
| ABI and packaging | Rust 1.100.0, SDK 0.2.5, Proxy-Wasm ABI 0.2.1, `wasm32-unknown-unknown`; inspected one-layer OCI contents and independently hashed cached module bytes |
| Stock host feasibility | Ordered front/back WasmPlugins; no `allow_on_headers_stop_iteration`; active-chain `pair-check` at every selected application listener |
| Authenticated bodies | Fixed/chunked positive controls; last-byte, empty, oversized and slow-message rejection; zero rejected request headers at the recipient and no protected response headers or bytes |
| Identity and workers | Mandatory TLS or trusted HBONE identity; 32 accepted connections per attachment, including 31 explicitly resumed TLS 1.3 sessions; both workers receive multiple connections |
| HTTP/2 | Multiplexing, pending headers, capacity, cancellation, trailers, timeout, independent responses and recovery; application-listener protocol counters |
| Guest faults | Both roles, trap and guest allocation failure, all four attachments; fresh guest markers plus host callback errors, two worker VMs reached, zero recipient headers and normal-module recovery |
| Enrollment and lifecycle | Scoped native admission, verified ingress barrier, termination of old proxy connections, filter-free startup, missing holder, deny-policy upgrade and rollback under continuous negatives; all four attachments passed |
| Artifact and policy failures | Invalid configuration, existing OCI image with wrong expected image digest, nonexistent OCI image, both-worker denial and cache-verified recovery; all four attachments passed |
| Bypass boundaries | Direct workload restrictions and workload mutation-permission checks passed for the tested recipient. External egress routing and provider integration remain Phase 3 |
| Host pressure | Disposable local proxy capped at 128 MiB, actual kernel OOM, continuous negative traffic without recipient headers or protected response leaks, successful restart |
| Performance | Published bounded router-versus-pair benchmark; 16 MiB guest cap, independent container limits, measured polling cost |
| Repository and evidence | Native/Wasm checks, privacy tests, book and diagram checks, private cluster diagnostics, ownership-checked cleanup and unchanged platform specifications |

Acceptance is profile-specific. The public standalone host is Envoy 1.40.2/V8,
pinned below. Exact cluster deployment identifiers and build metadata remain in
private evidence. Testing a custom module on a vendor distribution does not
create a vendor support or production compatibility promise.

## Reproduce locally

```sh
cargo build -p veilguard-cli --locked
bash scripts/build-wasm.sh
bash scripts/build-wasm.sh --paired
bash scripts/build-wasm.sh --paired-faults
python3 scripts/inspect-wasm.py dist/veilguard-paired.wasm
python3 -m venv .tools/host-tests
.tools/host-tests/bin/python -m pip install --require-hashes --only-binary=:all: -r tests/host/requirements.txt
.tools/host-tests/bin/python scripts/test-paired-host.py \
  --image envoyproxy/envoy@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb
.tools/host-tests/bin/python scripts/test-listener-identity.py \
  --image envoyproxy/envoy@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb
.tools/host-tests/bin/python scripts/test-host-pressure.py \
  --image envoyproxy/envoy@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb
.tools/host-tests/bin/python scripts/benchmark-host.py \
  --image envoyproxy/envoy@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb
```

Docker, Python 3.10+, and OpenSSL are test tools; application code is Rust. Local
ports bind only to loopback. The runners create disposable containers/networks
and clean them in `finally`; diagnostics stay in ignored `tmp/`. CI never uploads
them. An interrupted process can require ownership-reviewed local cleanup.

For the four mesh profiles, use `scripts/test-mesh.py` and the
[private preparation, acceptance, and cleanup procedure](mesh-acceptance.md#reproduce-without-publishing-private-evidence).
Do not point the destructive synthetic tests at an application namespace.

## Configuration contract

The paired schema is **`phase1.v1alpha2`**, separate from Istio's API version and
from the future DLP policy schema. Build with `paired-filter`. Default builds
retain the older single-filter `phase1.v1alpha1` contract and its stock-host
limitation. They are not interchangeable artifacts.

| Field | Contract |
| --- | --- |
| `schema_version` | Exactly `phase1.v1alpha2` for the pair |
| `mode` | `deny` by default; `synthetic_probe` requires explicit lab acknowledgment |
| `direction` | `request`, `response`, or `both`; the fixture must match every protected direction |
| `max_body_bytes` | 1–65,536 bytes; checked before copying the host buffer |
| `max_active_streams` | 1–128 per root/worker |
| `buffer_timeout_ms` | 100–30,000 ms; bounded holding with deadline precedence |
| `require_peer_identity` | Defaults to true; missing required identity denies |
| `identity_source` | `downstream_tls`, explicit `validated_mtls_listener`, or reviewed waypoint `istio_peer_principal` |
| `acknowledge_lab_only` | Required true for paired mode and synthetic/fault operation |
| `pair` | Complementary `front`/`back` roles and matching 1–32-character compatibility revision |
| `lab_fault` | Omit normally; request trap or allocation failure requires the separate fault build |

Configuration is at most 4 KiB. Unknown keys, duplicates, unsupported versions,
invalid limits, or incompatible peer settings deny. A stream keeps an immutable
snapshot; new streams deny during peer revision skew. An invalid guest policy
activates a deny guard instead of NACKing configuration and potentially retaining
a filter-free listener. Host rejection is a different boundary: a previous policy
can remain active. The desired policy must therefore be proven at the wire on
both workers, not inferred from an admin version or Kubernetes write.

Messages require `application/json`, no content encoding, and complete bounded
bodies. Empty, incomplete, oversized, mismatched, and trailer-only messages deny.
Original response headers are never part of an approved denial. First-party
contexts emit fixed reasons, not body fragments or identities. They disable
outbound HTTP/gRPC helper calls; retained SDK imports do not make the guest a
capability sandbox. Review host access logging and tracing independently.

## Identity and installation are part of the boundary

The session-safe listener profile requires TLS to authenticate the client before
HTTP exists. `veilguard tls-check` reviews the selected socket and resolved active
validation secret, without echoing either. Positive and negative wire probes are
still mandatory. The original certificate-valid-property mode remains unchanged;
there is no silent fallback. HBONE identity must originate in the authenticated
waypoint chain, never a caller header. See [ADR-013](decisions.md#adr-013--authenticate-resumed-connections-through-a-mandatory-tls-listener).

A referenced-but-missing ECDS extension blocks. A holder removed from the chain
entirely can expose headers before its peer detects the absence. The local suite
continues reproducing this unsafe installation as a regression control.
`FAIL_CLOSE` cannot protect an attachment that is absent. A scoped admission seal,
independently verified network barrier, terminated old connections, and complete
pair preflight are therefore required for enrollment and maintenance. The
[maintenance guide](mesh-acceptance.md#maintenance-with-a-verified-traffic-barrier)
defines the tested sequence and trusted administrator boundary.

## Artifact identity

The normal paired pin is `deploy/istio/phase1-paired-artifact.json`. The fault pin
is under `deploy/istio/lab/` and must never be promoted. Earlier measurements retain
their own exact hashes in the historical evidence records.

For an OCI URL, **the image manifest digest and Wasm module checksum are different
identifiers**. `WasmPlugin.sha256` checks the image digest; independently hash the
agent's extracted local module for guest-byte attestation. A valid tagged image
with a deliberately wrong expected image digest must produce an attributed agent
checksum failure. A nonexistent image tests availability, not checksum validation.
See the [WasmPlugin reference](https://istio.io/latest/docs/reference/config/proxy_extensions/wasm-plugin/).

```sh
# Opt-in publication using existing local registry authentication.
python3 scripts/package-wasm.py --module dist/veilguard-paired.wasm --push
```

The packager submits only `plugin.wasm`, `LICENSE`, and `NOTICE` as build context,
checks all three files in one layer, and verifies saved bytes before publication.
Paths are remapped before compilation. The experimental images are available at
[the project registry](https://quay.io/repository/arencloud/veilguard). They are not
signed, promoted production releases. Signing, SBOM/provenance automation, and
independent security review remain the Phase 5 hardening work in the roadmap.

## Limits that remain after this milestone

- No DLP policy, JSON transformation, identifier detector, tenant mapping, or
  arbitrary allow mode. The accepted fixture is a host test, not useful DLP.
- Ambient requires a waypoint; ztunnel alone cannot inspect HTTP bodies.
- The tested sidecar path is inbound SERVER traffic. The gateway profile requires
  client mutual TLS. Public anonymous ingress and application-plaintext outbound
  identity need separately designed and tested profiles.
- The egress proof covers the inspected gateway hop and bounded lab recipient.
  Mandatory external routing, TLS origination to real providers, redirects,
  retries, and alternate internet paths are Phase 3 end-to-end work.
- No protection claim for gRPC, streaming, upgrades, compressed content, or
  informational 1xx responses. Unknown formats remain unsupported.
- The 16 MiB guest limit does not cap host buffers, all VM/worker memory, or process
  memory. The measured 30-byte benchmark is not production capacity sizing.
- Native admission and network policies rely on trusted administrators. The lab
  runner is not a production enrollment controller or a defense against a cluster
  administrator deliberately removing enforcement.

The original [single-filter investigation](stock-host.md),
[identity investigation](host-integration.md), [first paired matrix](paired-mesh.md),
and [runtime follow-up](mesh-runtime.md) remain historical evidence. Their failed
or narrower observations are preserved; later tests do not rewrite them.

## Machine-readable acceptance

<details>
<summary>Open the sanitized, artifact-bound acceptance record</summary>

```json
{{#include ../../tests/mesh/phase1-acceptance.json}}
```

</details>
