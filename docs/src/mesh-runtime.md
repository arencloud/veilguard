# Mesh runtime evidence · faults and HTTP/2

> **Historical investigation.** The observations and artifact hashes below retain
> their original scope. See [current Phase 1 acceptance](phase1.md) and the
> [authenticated lab procedure](mesh-acceptance.md) for the current contract.

**Experimental follow-up · 2026-11-27 · `0.1.0-dev.0` · Phase 1 remains open**

This follow-up strengthens the [first paired mesh matrix](paired-mesh.md) in two
places: it attributes injected failures to guest execution, and tests concurrent
HTTP/2 streams at the actual application listener. All four attachment profiles
use two ordinary WasmPlugin resources. No CRD, shared control plane, proxy binary,
or EnvoyFilter was changed or added.

![Four observations establish fault behavior; HTTP/2 counters must come from the application listener containing the pair.](assets/runtime-evidence.svg)

## Attribute a fault before counting it

A failed request can mean missing code, invalid configuration, an authorization
barrier, or a failed guest. The earlier matrix established denial and recovery
under fault configurations; it did not retain enough evidence to identify which
failure occurred. Its historical record remains unchanged.

The separate `lab-faults` build now increments one fixed counter immediately
before its selected request fault. There are six possible counter names: one
trap and one allocation counter for each of `front`, `back`, and `single`.
They contain no identities, request values, or configurable labels. The ordinary
build excludes this instrumentation. If metric registration or increment returns
an error, the adapter denies rather than claiming it reached the injected fault.
For example, the tested host exposes the front trap counter as
`wasmcustom.veilguard.lab.front.trap_attempts` in its private admin statistics.

The allocation branch requests 17 MiB against the build's 16 MiB guest memory
limit. Its marker establishes that the branch ran; a fresh Envoy request-callback
runtime error establishes execution failure. Together they attribute this
controlled allocation failure. They do not identify arbitrary host OOMs.

For each isolated case, the test requires:

1. A working normal-module baseline, followed by a verified independent deny barrier.
2. One armed role, with the desired policy and fault module checksum observed.
3. Before/after samples showing both a counter increase for that role/fault and a
   new `proxy_on_request_headers` runtime failure in private host logs.
4. Three denied requests and zero new recipient headers.
5. Restoration of the normal module, followed by two accepted fixture requests.

`tests/host/fault_evidence.py` rejects stale logs, missing or ambiguous counters,
counter resets, and oversized log input. A counter alone and a runtime error
alone both fail attribution. Run only one injected fault at a time on an isolated
proxy; reject process changes or truncated evidence windows. The log matcher is
specific to the tested host error format and must be reviewed on host upgrades.
Enable only the required Wasm error logging on the test proxy, retain logs under
ignored `tmp/`, and remove the test resources afterward.

| Request fault | Sidecar | Ingress | Egress hop | Waypoint |
| --- | --- | --- | --- | --- |
| Front trap: attributed, closed, recovered | Pass | Pass | Pass | Pass |
| Back trap: attributed, closed, recovered | Pass | Pass | Pass | Pass |
| Front guest allocation failure: attributed, closed, recovered | Pass | Pass | Pass | Pass |
| Back guest allocation failure: attributed, closed, recovered | Pass | Pass | Pass | Pass |

These **16 cases** cover request-triggered guest failures. They do not cover
response-triggered faults, host process memory pressure, every worker, or
simultaneous failures. The waypoint requires trusted peer identity; the other
profiles disable the guest identity requirement to isolate fault handling.

## Prove which listener received HTTP/2

The portable observer in `tests/host/h2_probe.py` drives concurrent streams,
cancellation, trailers, capacity exhaustion, and independent response failures.
It retains received headers and partial bytes even if a stream resets. A negative
control deliberately leaks a protected header and a partial fixture before a
reset; the observer must reject that result.

A client speaking HTTP/2 is insufficient. An intermediary can translate it to
HTTP/1.1, and an ambient HBONE connection can use HTTP/2 while the application
listener sees another protocol. Select the **active application HTTP connection
manager containing both VeilGuard peers**. For its `stat_prefix`, require a fresh
increase in `http.<stat_prefix>.downstream_rq_http2_total` during the probe.
Envoy documents this as an [HTTP connection-manager request counter](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_conn_man/stats.html).
Use a quiet isolated fixture so unrelated traffic cannot supply that increase.

The initial sidecar run exposed protocol translation and did not satisfy the
trailer/recipient checks. The corrected test profile preserves its explicit
mutual-TLS DestinationRule and adds the existing
[`connectionPool.http.h2UpgradePolicy: UPGRADE` setting](https://istio.io/latest/docs/reference/config/networking/destination-rule/).
This selects HTTP/2 for the proxy-to-proxy application hop; it does not require
the final fixture server to speak HTTP/2. The observer also sets `:authority` to
the selected destination so sidecar routing reaches the intended service.

Only the owned test proxy pod templates enable the otherwise omitted counters:

```yaml
annotations:
  proxy.istio.io/config: |
    proxyStatsMatcher:
      inclusionRegexps:
        - '.*downstream_(cx|rq)_http[12]_total'
```

Apply this to the pod template, preserve existing proxy configuration, and wait
for the restarted test proxy to become ready before sampling. This is the
documented [per-proxy statistics override](https://istio.io/latest/docs/ops/configuration/telemetry/envoy-stats/),
not a mesh-wide configuration change. Counters on the client proxy or HBONE
listener cannot replace application-listener evidence.

The request scenario uses three active slots and a 3,000 ms timeout. The response
scenario uses three slots and a 500 ms timeout; both retain a 64-byte body limit.
Only two requests should reach the recipient in the request scenario. All four
requests should reach it in the response scenario, whose failures happen on the
return path. The recipient counts **headers**, not just completed bodies.

| HTTP/2 check | Sidecar | Ingress | Egress hop | Waypoint |
| --- | --- | --- | --- | --- |
| Application-listener HTTP/2 request counter increases | Pass | Pass | Pass | Pass |
| Concurrent valid, mismatched, and pending request streams remain isolated | Pass | Pass | Pass | Pass |
| Last-byte mismatch and trailers deny | Pass | Pass | Pass | Pass |
| Capacity denial; cancellation releases a slot | Pass | Pass | Pass | Pass |
| Response mismatch and timeout preserve no protected header or fixture bytes | Pass | Pass | Pass | Pass |
| Independent and subsequent valid responses succeed | Pass | Pass | Pass | Pass |
| Recipient header deltas match both scenarios | Pass | Pass | Pass | Pass |

As in the fault matrix, only the waypoint requires guest peer identity. The
sidecar retains strict transport mTLS, but this run does not resolve the guest's
TLS-resumption identity gate. Gateway clients use synthetic HTTP inside the lab;
the egress test measures one gateway hop, not mandatory routing to an external
service or protection against every alternate path.

The same portable scenarios run in local CI. They cover sampled connections;
one connection does not establish every worker's behavior, throughput, or sizing.
HTTP/2 here does not imply support for gRPC, upgrades, arbitrary streaming,
informational responses, or trailers as accepted application input.

## Reproduce locally and review the record

```sh
bash scripts/build-wasm.sh
bash scripts/build-wasm.sh --paired
bash scripts/build-wasm.sh --paired-faults
python3 -m venv .tools/host-tests
.tools/host-tests/bin/python -m pip install --require-hashes --only-binary=:all: -r tests/host/requirements.txt
.tools/host-tests/bin/python -m unittest discover -s tests/host -p 'test_*.py'
.tools/host-tests/bin/python scripts/test-paired-host.py \
  --image envoyproxy/envoy@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb
```

Cluster reproduction also requires the [guarded enrollment procedure](paired-mesh.md#enrollment-and-removal-procedure),
private active-chain review, module-cache checks, and the independent recipient
counter. Use synthetic isolated fixtures and existing platform APIs. Do not copy
cluster configuration into the repository or CI artifacts.

The final barrier audit initially observed a denied request followed by an
accepted fixture request after a DENY update. Later probes denied with zero
recipient headers. This is direct evidence that an API write and static preflight
do not establish immediate enforcement on every sampled connection. The test did
not isolate propagation, connection draining, and worker activation as separate
causes. Keep the pair installed while waiting for denial to converge; do not
remove either peer based on a fixed sleep. Subsequent denied samples still do
not prove every worker or eliminate the continuous-rollout gate.

The follow-up record is `tests/mesh/phase1-runtime-evidence.json`; it includes the
normal and fault artifact digests separately. The current normal paired pin is
`deploy/istio/phase1-paired-artifact.json`. Source changes also changed normal
Wasm bytes, despite excluding fault counters from that build. These observations
must not be relabeled as measurements of the earlier artifact. Neither artifact
is a signed or promoted release; the fault-enabled image is laboratory-only.

After restoration, cached normal-module files matched the new Wasm checksum at
all four tested proxies, and final sampled barrier requests denied with zero
recipient headers. The three owned test namespaces were removed. Final checks
confirmed unchanged WasmPlugin CRD and shared control-plane specifications.

Stable sidecar identity across connection reuse, authenticated gateway profiles,
continuous rollout coverage, worker activation, safe enrollment automation, host
pressure tests, and reproducible performance measurements remain in the
[Phase 1 acceptance ledger](phase1.md). This follow-up closes specific evidence
gaps; it does not close the phase.
