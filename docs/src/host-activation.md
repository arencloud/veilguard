# Artifact loading and activation

> **Historical investigation.** The observations and artifact hashes below retain
> their original scope. See [current Phase 1 acceptance](phase1.md) and the
> [authenticated lab procedure](mesh-acceptance.md) for the current contract.

**Local host evidence · 2026-11-27 · experimental `0.1.0-dev.0`**

A configured failure policy describes only part of the protection boundary.
The filter must first be fetched, verified, constructed and activated. This
chapter records local artifact and activation tests, including a loading profile
that VeilGuard now explicitly excludes from a passing host preflight check.

![The intended mesh path resolves OCI through the Istio agent into a local file. The separate lab checks HTTP artifact verification with NACK-on-cache-miss and verifies policy behavior using two-worker traffic samples.](assets/phase1-activation.svg)

## Keep the two artifact paths distinct

The intended mesh path is `WasmPlugin` → Istio agent OCI fetch/cache → local Wasm
file → Envoy. The OCI manifest digest and the Wasm byte checksum identify different
objects. Existing templates use the experimental OCI pin; no image or checksum was
changed in this follow-up.

The new test instead serves the normal Wasm bytes over HTTP inside a disposable
Docker network. It exercises Envoy's `RemoteDataSource.sha256` boundary without a
registry or cluster. The server has exactly one mounted module and two fixed
artifact endpoints; it never resolves a caller-supplied filesystem path. A wrong
checksum must not become executable, while the same bytes with their correct
checksum must recover service. This does **not** validate Istio's OCI extraction,
agent checksum verification, cache implementation, authentication, or TLS transport.

See the pinned [remote data source contract](https://github.com/envoyproxy/envoy/blob/v1.40.2/api/envoy/config/core/v3/base.proto)
and [Wasm loading settings](https://github.com/envoyproxy/envoy/blob/v1.40.2/api/envoy/extensions/wasm/v3/wasm.proto).

## Excluded profile: direct asynchronous remote ECDS loading

In a one-worker local experiment, an initially missing ECDS extension was replaced
with an uncached remote Wasm source using the default asynchronous loading mode.
The configuration requested fail-closed behavior and a fixture-only policy.
A synthetic mismatched request then reached the recipient before any artifact
download was recorded. A VM failure policy alone did not protect this activation
boundary in the tested host.

This observation uses stock Envoy 1.40.2 and file-backed ECDS. It is not evidence
of a bypass in Istio's agent-resolved local-file path. Envoy's pinned
[loading implementation](https://github.com/envoyproxy/envoy/blob/v1.40.2/source/extensions/common/wasm/wasm.cc)
already identifies remote code fetching as unstable. Direct asynchronous remote
loading is not adopted as a deployment method for VeilGuard.

The Rust `host-check` command now requires an unambiguous local-file source with
an absolute path. Its new `local_file_code_configured` result is false for remote,
inline, environment-selected or absent code, and for empty, relative or
control-character paths. Ambiguous oneof fields fail parsing. No path or URL is
printed and no named file is opened. See [the updated CLI contract](host-integration.md#check-the-actual-host-setting-locally).
This check cannot verify the file's bytes, deployment state, or policy activation.

## Checksum and activation suite

For the lab's direct HTTP-fetch tests only, `nack_on_code_cache_miss` is explicitly
enabled. A cold load rejects the update and fills the cache in the background.
A changed configuration must then be submitted and its behavior verified. This
is a test setup, not a supported alternative to WasmPlugin's artifact path.

The suite runs two Envoy workers and checks these stages:

| Stage | Required observation |
| --- | --- |
| No initial extension | Correct fixture receives an HTTP denial; no default permissive filter is configured |
| Wrong checksum | The real module is served, the cold update rejects, and a retry cannot activate it |
| Correct checksum | The same bytes are fetched and a changed configuration activates fixture-only behavior |
| Missing artifact on update | The missing endpoint is contacted using a fresh cache key; the rejected stricter policy leaves the prior fixture policy in use |
| Invalid guest policy | The accepted local-module update activates the fixed deny guard |
| Valid deny policy and restart | Denial is restored, and negative probes remain blocked while the owned proxy restarts |

Two background clients send fixed negative requests on fresh HTTP/1 connections
through each transition. A recipient counter records **header arrival** for the
fixed `/probe` category, before reading the body. A direct synthetic canary first
proves that this counter detects arrivals. Positive fixture checks use a separate
path so they cannot hide a negative request reaching the backend. No negative
probe headers arrived during the passing suite.

At stable stages, the background clients stop and homogeneous fixture requests
are sampled until both worker connection counters advance. Every sample must
match the expected policy, so activity from an unrelated negative probe cannot
stand in for positive worker coverage. These counters are provided by Envoy's
[per-handler listener statistics](https://www.envoyproxy.io/docs/envoy/v1.40.2/configuration/listeners/stats).

The evidence is **sampled**, not an exhaustive proof of every interleaving or an
atomic cross-worker policy switch. Requests admitted before a policy change may
keep their existing snapshots. Initial checks begin with an exposed listener
whose extension is absent; they do not observe every instant of process startup.
Container restart uses fixed loopback port mappings and a one-second stop grace;
it is not a Kubernetes rolling update or Envoy hot restart. Connection failures
and timeouts count separately from HTTP denials, and stable-stage checks require
actual HTTP responses from both workers. This is correctness evidence, not a load
benchmark or an availability target.

## Run and interpret

After building the normal module:

```sh
python3 scripts/test-host-activation.py \
  --image envoyproxy/envoy@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb
```

The runner uses standard-library Python and Docker. It reads no cluster or
registry credentials. Logs and fixed-category summaries remain in ignored,
restricted `tmp/host-*` directories. CI runs the suite without uploading raw
logs. Containers and networks are removed in `finally`; an externally interrupted
process may still require local cleanup.

Remaining Phase 1 work includes the supported WasmPlugin buffering option,
identity/resumption hardening, wrong-checksum verification through the real Istio
agent, mesh rollout and bypass tests, host memory pressure and a benchmark profile.
No deployment support or Phase 1 completion follows from this local suite.
