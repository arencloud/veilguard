# The authenticated Phase 1 lab

**Experimental host milestone · `0.1.0` · synthetic data only**

This is the repeatable acceptance procedure for the paired Rust module. It uses
ordinary `WasmPlugin` resources, mandatory client TLS, waypoint HBONE identity,
Kubernetes admission, and network policies. It does not change an Istio or
Service Mesh CRD, shared control-plane specification, or proxy binary.

The module still recognizes exactly one 30-byte fixture. Completing this lab
establishes a host foundation for Phase 2; it does not deliver DLP detectors,
redaction, tenant authorization, or production certification.

## Four explicit attachment profiles

| Profile | Attachment and transport | Guest identity |
| --- | --- | --- |
| Sidecar | Matching workload selectors; inbound `SERVER`, port 8080; STRICT mutual TLS | `validated_mtls_listener` |
| Ingress | Matching Gateway `targetRefs`; `gatewayClassName: istio`; HTTPS with mandatory Istio mutual TLS | `validated_mtls_listener` |
| Egress | Separate Gateway with the same authenticated listener contract | `validated_mtls_listener` |
| Ambient | Matching Service `targetRefs`; an enrolled `istio-waypoint` Gateway; HTTP inside authenticated HBONE | `istio_peer_principal` |

The two roles use `STATS` priority 110 and 100, `FAIL_CLOSE`, matching policies,
and immutable OCI references. Active application filter chains must contain the
ordered, adjacent pair and a local module file. The runner hashes those cached
bytes independently of the OCI manifest digest. All four proxies use two workers.

The gateway TLS option is an existing Istio capability documented in the
[egress TLS guide](https://istio.io/latest/docs/tasks/traffic-management/egress/egress-gateway-tls-origination/).
This lab proves the inspected gateway hop. Mandatory external egress routing,
arbitrary external providers, redirects, retries, and application TLS origination
belong to the Phase 3 end-to-end contract. A gateway extension cannot intercept
traffic routed around that gateway. Ambient ztunnel alone has no HTTP Wasm hook;
ambient support requires an L7 waypoint and prevention of direct workload bypass.

## Identity that survives session resumption

`validated_mtls_listener` deliberately relies on authentication at the TLS
listener before HTTP reaches the guest. It requires client certificates,
ordinary CA-chain validation, a presented peer certificate, and a bounded SPIFFE
URI. It must never be selected on a permissive or unverified listener. The
original `downstream_tls` mode retains its certificate-valid-property check.
The waypoint mode uses authenticated HBONE filter state, never a request header.

Run `veilguard tls-check` on a privately selected active TLS socket and its
resolved active SDS validation secret. It prints only fixed checks. Passing
does not attest the CA contents, listener selection, worker activation, or route
coverage. The lab additionally verifies actual full and resumed sessions and
negative authentication. [ADR-013](decisions.md#adr-013--authenticate-resumed-connections-through-a-mandatory-tls-listener)
records this boundary.

The raw synthetic client receives only its own rotating workload credentials in
an in-memory pod volume. Credentials are never copied to the workstation or
published. The client validates the certificate chain and exact expected SPIFFE
URI, including on the outer HBONE connection. The HTTP/2 scenarios verify counters
at the application listener containing the pair, not merely the HBONE tunnel.

## Maintenance with a verified traffic barrier

![A sealed pair enters a verified network barrier, terminates old proxy connections, opens maintenance, updates and validates, seals again, and then reopens traffic. Failure leaves traffic closed.](assets/maintenance.svg)

Removing the header holder from an active chain is unsafe: headers can leave
before a later guest callback notices the missing peer. This cannot be repaired
by a Rust callback after those headers have crossed the boundary. The installation
contract therefore includes enrollment and mutation controls.

1. Seal plugin mutations with a scoped native admission policy. Server-side
   create, update, and delete probes must be rejected by that policy.
2. Apply an ingress-deny `NetworkPolicy` to the selected proxy pod. Establish a
   baseline on its otherwise unprotected health port, then require repeated
   connection failures from the test client. An HTTP denial alone is insufficient.
3. Terminate the owned proxy under the barrier. For a sidecar, restart only its
   proxy container and verify the same pod, a new container ID, and increased
   restart count. For a gateway or waypoint, replace only the selected proxy pod
   and verify the old pod is gone and one replacement is ready. Recipient and
   probe processes must remain unchanged, preserving their counters.
4. Permit maintenance, change the pair, and verify active configuration, order,
   cached bytes, and TLS. The rehearsal includes a proxy startup with neither
   filter present, a missing holder, a deny-policy upgrade, and rollback.
5. Seal mutations again before removing the network barrier. Wire probes must
   establish the desired policy on both workers. Valid traffic must recover after
   rollback. Continuous negative traffic and recipient counters cover the sequence.

Any failed barrier or preflight leaves the lab closed. The runner does not infer
activation from a fixed delay. `AuthorizationPolicy` DENY provides an additional
guard, but is not the sole maintenance barrier.

The admission policy and binding use stable
[Kubernetes ValidatingAdmissionPolicy](https://kubernetes.io/docs/reference/access-authn-authz/validating-admission-policy/).
They match only WasmPlugin writes in the uniquely labeled test namespaces. A
namespace-local ConfigMap controls maintenance; missing parameters deny. Restrict
who can edit that parameter, namespace labels, network policies, and admission
resources. These controls address accidental drift under trusted administration;
they do not defend against a cluster administrator deliberately disabling them.
They are test infrastructure, not a production installation controller.

## Reproduce without publishing private evidence

Prerequisites are the pinned Rust toolchain, `kubectl`, Python 3.10+, OpenSSL,
Docker for local host tests, and the hash-pinned HTTP/2 test environment. The mesh
runner currently expects a selected Sail-managed control plane with an active
revision and a reusable discovery-selector label, Gateway API classes `istio`
and `istio-waypoint`, an enforcing NetworkPolicy implementation, and native
validating admission policies. Other platforms need an explicit lab adapter;
this runner does not install or upgrade a mesh.

The executing operator needs permission to create owned test namespaces and their
workloads, policies, and plugins, plus a narrowly scoped admission policy/binding.
No production workloads or customer payloads belong in these namespaces.

Prepare a private JSON file below ignored `tmp/` containing an explicit `context`
and a `control_plane` object with `resource`, `name`, and optional `namespace`.
Use local values, never commit this file. The source guide intentionally contains
no cluster reference. The runner selects no cluster implicitly.

```sh
cargo build -p veilguard-cli --locked
python3 -m venv .tools/host-tests
.tools/host-tests/bin/python -m pip install --require-hashes --only-binary=:all: -r tests/host/requirements.txt
python3 scripts/test-mesh.py --private-dir tmp/my-lab \
  --settings tmp/my-settings.local.json --stage prepare
python3 scripts/test-mesh.py --private-dir tmp/my-lab \
  --stage all --acknowledge-isolated-lab
python3 scripts/test-mesh.py --private-dir tmp/my-lab \
  --stage cleanup --acknowledge-isolated-lab
```

Preparation is read-only. `all` creates disposable resources and runs acceptance;
`cleanup` checks ownership, removes the admission binding and policy first, then
the owned namespaces, and verifies absence. It also compares the recorded
WasmPlugin CRD and shared control-plane specifications. Never remove foreign
finalizers to speed up cleanup. On failure, diagnostics and barriers remain for
private investigation; run explicit cleanup when finished.

The owned namespaces have temporary disruption budgets to prevent voluntary
rescheduling from invalidating counters or killing a probe generator mid-test.
The shared client has a one-CPU limit; this is a test-producer allowance, not a
VeilGuard performance setting. A changed recipient or probe process invalidates
continuous evidence. Failed generators are stopped before a rerun.

Probe jobs use a unique request ID and a per-container instance token. If a
Kubernetes exec response is lost, the runner retrieves the same job result; it
never repeats that job's traffic. Replacement containers and ambiguous execution
fail acceptance. Each completed stage writes a private receipt with the exact
normal/fault module hashes, process-stability checks, unchanged platform specs,
and transport-recovery count. A result file without its successful receipt is
not acceptance evidence.

Stages can be rerun individually with `--stage`; `acceptance` skips provisioning.
`--profile sidecar`, `ambient`, or `gateways` restricts acceptance. Gateway tests
share a synthetic recipient and must run sequentially. The fixture, client,
helpers, and state format are test tools, not a public runtime API.

## Evidence requirements

The report records fixed classifications and counts only. Keep raw configuration,
certificate metadata, endpoint values, trust domains, logs, and deployment/build
identifiers private. Do not upload the private directory as a CI artifact.

| Gate | Required evidence |
| --- | --- |
| Identity and workers | Accepted full handshake plus explicitly resumed TLS sessions; application connections on both workers; missing-client-certificate rejection |
| Bodies | Fixed/chunked positive controls; empty, oversize, late-byte, and timeout rejection; zero negative request headers at the recipient; no protected response headers or bytes |
| HTTP/2 | Concurrent stream isolation, pending headers held, cancellation frees capacity, trailer denial, independent recovery; application-listener HTTP/2 counters |
| Runtime faults | Fresh role-specific guest marker **and** host callback failure for trap/allocation failure; both workers exercised; recovery with the normal artifact |
| Artifact activation | Invalid policy, missing OCI image, and attributed agent digest mismatch deny on both workers; cached-byte verification after restoration |
| Lifecycle | Admission mutation rejection; independent barrier; old process terminated; filter-free startup and missing holder contained; desired policy verified; continuous negatives survive upgrade and rollback |
| Process pressure | Disposable local Envoy hits an actual kernel OOM under its container limit; no negative headers or protected response data escape; restart recovers |

For an OCI URL, `WasmPlugin.sha256` checks the **image manifest digest**, not the
extracted module checksum. The mismatch test supplies an existing tagged image
with a deliberately wrong expected digest, and requires a fresh agent checksum
error. A nonexistent image alone cannot prove checksum verification. The cached
module SHA-256 is checked separately. See the
[WasmPlugin reference](https://istio.io/latest/docs/reference/config/proxy_extensions/wasm-plugin/).

## A bounded performance baseline

`scripts/benchmark-host.py` compares a router-only proxy and the pair on pinned
Envoy 1.40.2: one CPU, 128 MiB container limit, two workers, 256 measured requests,
four concurrent clients, fresh mutual TLS, HTTP/1.1, and the 30-byte fixture.
The raw benchmark is intentionally short and includes Docker/host scheduling.
It is a reproducible baseline, not a capacity or service-level guarantee.

Measured on `0.1.0` (all 256 requests succeeded in each run):

| Proxy | Requests/s | Median | p95 | p99 |
| --- | ---: | ---: | ---: | ---: |
| Router baseline | 740.56 | 4.784 ms | 6.945 ms | 13.250 ms |
| Paired inspection | 176.90 | 22.136 ms | 25.903 ms | 28.759 ms |

The machine-readable measurements are in `tests/mesh/phase1-benchmark.json`.

The paired holder polls on a 10 ms tick in each protected direction. This adds
observable latency. Phase 2 must measure realistic parser and transformation
costs before defining a production performance budget. Guest memory is capped
at 16 MiB per VM; it does not bound Envoy buffers or aggregate process memory.

Historical investigations remain linked in the book with their original hashes
and limitations. A later successful acceptance record does not retroactively
turn an earlier failed or unauthenticated run into passing evidence.
