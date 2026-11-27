# Streams, reloads, and memory faults

> **Historical investigation.** The observations and artifact hashes below retain
> their original scope. See [current Phase 1 acceptance](phase1.md) and the
> [authenticated lab procedure](mesh-acceptance.md) for the current contract.

**Local host evidence · 2026-11-27 · experimental `0.1.0-dev.0`**

The lifecycle suite tests what happens when requests overlap, policy changes while
a body is buffered, and a guest allocation exceeds its memory limit. It runs on
the pinned Envoy 1.40.2 image in the [Phase 1 guide](phase1.md), with one worker,
the V8 runtime, and the required host buffering option enabled. All payloads and
configuration are synthetic. No cluster access is needed.

![Three policy updates: accepted valid policy changes new streams, accepted invalid policy denies new streams, and a host-rejected update leaves the previous worker policy in use.](assets/phase1-reloads.svg)

## One connection, independent streams

The runner opens a real HTTP/2 connection and interleaves requests. One stream
waits for its final byte, another completes with a mismatch, and a third completes
with the allowed fixture. Only the allowed request reaches the mock recipient;
the incomplete stream releases no response headers. Completing its last byte
with a mismatch denies it as well.

The same connection then fills all three configured stream slots. A fourth
request is denied. Cancelling one held stream releases a slot, allowing another
valid request while two streams remain held. Trailers on an otherwise matching
body still deny. On a response-protected connection, a slow response times out
and a mismatched response denies while an independent valid response succeeds.

These are downstream HTTP/2 tests with an HTTP/1 fixture upstream. They do not
establish HTTP/2 upstream behavior, gRPC safety, tenant isolation, multi-worker
capacity, or mesh support. Identity checks are disabled only in these explicitly
acknowledged synthetic lab policies; the separate host suite tests identity.

## Policy reloads have two failure boundaries

The test uses Envoy's Extension Configuration Discovery Service (ECDS) with local
file delivery. Updates replace a complete DiscoveryResponse atomically. A 50 ms
poll interval avoids depending on Docker Desktop filesystem notifications; it
does not model Istio's networked xDS delivery. Each policy transition is checked
with actual requests after observing host update activity.

| Transition | Observed behavior | Meaning |
| --- | --- | --- |
| Fixture policy → valid deny policy | New requests deny; a previously buffered request completes under its original fixture policy | Stream snapshots survive a host reload |
| Valid policy → unknown guest field | The host accepts the extension; new requests receive the fixed deny guard | Invalid guest policy does not preserve a permissive policy for new streams |
| Deny guard → valid fixture policy | Matching fixture passes again | A valid rollback recovers service |
| Fixture policy → deny policy with missing Wasm file | ECDS rejection is recorded; matching fixture still passes and mismatches still deny | The worker retains the previous policy after a host-level failure |
| Rejected update → valid deny policy | New requests deny again | Recovery requires a successful host update |

In the missing-file case, the admin dump **reported the rejected version and
configuration**, although wire behavior still matched the previous policy.
The reload counter also advanced. Neither signal alone proves that a desired
policy is enforcing. The pinned [Envoy implementation](https://github.com/envoyproxy/envoy/blob/v1.40.2/source/common/filter/config_discovery_impl.cc)
updates subscription metadata before applying the filter to providers; the wire
test supplies the behavioral evidence. This finding is scoped to this host and
file-backed ECDS test, not asserted for every xDS error or Envoy version.

This distinction matters when tightening policy. A rejected update does not make
the old policy stricter. Future rollout automation must account for rejection,
verify enforcement on every intended worker/attachment, and prevent traffic from
being admitted under an obsolete policy when the deployment requires immediate
revocation. Existing requests deliberately keep their snapshots; immediate
revocation of those requests is not implemented. Mesh rollout verification
remains Phase 1 work.
The follow-up [activation suite](host-activation.md) now samples negative traffic
through these transitions and restart with two workers. It checks homogeneous
policy samples against both worker connection counters; exhaustive rollout and
mesh verification remain open.

## Guest memory exhaustion

The separate `lab-faults` build accepts `exhaust_memory_on_request` only with
explicit lab acknowledgment. It attempts a 17 MiB allocation inside the module
whose linear memory is capped at 16 MiB. The normal artifact rejects this setting
and contains no enabled fault-injection path.

The exhausted guest fails closed on the triggering request and the next request.
Neither reaches the mock recipient, including request headers. The test also
checks that the Envoy admin endpoint remains ready, then verifies a separate
healthy proxy accepts the fixture. This proves guest failure handling in this
profile; it does not prove recovery of the failed VM, isolation between two VMs
inside one Envoy process, or behavior under host/container OOM pressure.

## Reproduce and review

Run both commands in the [Phase 1 local setup](phase1.md#reproduce-locally):
`scripts/test-host.py` covers the baseline contract and TLS behavior;
`scripts/test-host-lifecycle.py` covers these lifecycle cases. Both use fresh
Docker resources, loopback ports, fixed fixtures, and private local diagnostics.
CI runs both and does not upload raw host logs. Test failures print only the
exception class; inspect the ignored `tmp/host-*` directory locally.

The lifecycle client uses `h2`, `hpack`, and `hyperframe`, pinned by version and
wheel hash in `tests/host/requirements.txt`. They implement framing and flow
control without a hand-written HTTP/2 protocol stack. All three are MIT-licensed,
pure Python, and installed only in a Python 3.10+ test environment. Their installed
metadata and the [maintained HTTP/2 API documentation](https://python-hyper.org/projects/hyper-h2/en/stable/basic-usage.html)
were reviewed for this test integration; pins require deliberate updates.
They are absent from Rust dependencies, the Wasm module, and the OCI artifact.

The normal module checksum remains unchanged by this test-only fault extension.
The existing experimental registry pin therefore remains valid. Phase 1 stays
open until the supported WasmPlugin buffering path, identity hardening, full mesh
matrix, rollout verification and resource-pressure gates pass.
