# 9. Testing and acceptance

## Current checks

```sh
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --locked -- -D warnings
cargo test --workspace --locked
RUSTDOCFLAGS='-D warnings' cargo doc --workspace --no-deps --locked
rustup target add wasm32-unknown-unknown
bash scripts/build-wasm.sh
python3 scripts/inspect-wasm.py
cargo test --workspace --all-features --locked
cargo build -p veilguard-cli --locked
python3 -m venv .tools/host-tests
.tools/host-tests/bin/python -m pip install --require-hashes --only-binary=:all: -r tests/host/requirements.txt
.tools/host-tests/bin/python -m unittest discover -s tests/host -p 'test_*.py'
python3 -m unittest discover -s tests/mesh -p 'test_*.py'
.tools/bin/mdbook build
bash scripts/check-repository.sh
bash scripts/scan-secrets.sh worktree
bash scripts/scan-secrets.sh history
bash scripts/test-safeguards.sh
```

The core tests enumerate all four obligations in enforce/observe mode, with both
complete and incomplete inspection. They establish that incomplete enforcement
blocks and observation never claims to enforce. They do not test data detection or redaction. The separate Wasm crate and
[synthetic host suite](phase1.md) now test the experimental interception path.
The [lifecycle suite](host-lifecycle.md) exercises HTTP/2 and live ECDS updates in
the pinned local host. The guest-OOM probe is compiled only into the separate
fault artifact. These tests run in the host CI job. The paired listener-identity
suite covers full and resumed TLS 1.2/1.3, and the process-pressure suite verifies
an actual kernel OOM in a disposable 128 MiB proxy container, denial, and recovery.
The [activation suite](host-activation.md) samples negative traffic through artifact
and policy transitions, validates that both worker counters advance during
homogeneous policy samples, and checks an independent recipient header counter.
It tests Envoy's HTTP fetch path, not Istio's OCI fetcher or every deployment race.
The [stock-host feasibility suite](stock-host.md) uses an isolated Rust callback
probe to measure absent/false/true host settings and early header continuation.
Its 16 callback cases and four normal-adapter denials reproduce a limitation;
a passing suite is not a passing Phase 1 acceptance gate. It runs in host CI.
The [paired suite](paired-filter.md) adds the separate feature-gated Rust build,
exact configuration matching, shared/separate VMs, HTTP/2, independent ECDS
reloads, missing resources, and faults in either instance. It also deliberately
reproduces the unsafe missing-holder installation. The current
[mesh acceptance procedure](mesh-acceptance.md) contains this case using native
admission, a verified network barrier, and termination of old connections.
The [paired mesh record](paired-mesh.md) adds scoped four-attachment body tests,
guarded waypoint rollout, separate identity results, and fault-configuration
denial/recovery evidence. The private-dump helper tests reject warming-only or
incomplete chains. The synthetic response observer preserves received headers
and partial bytes even when reading the response fails. None of these tests
uploads private proxy configuration or cluster metadata to CI.
The [runtime follow-up](mesh-runtime.md) adds fresh guest-counter/host-error
attribution for 16 mesh request-fault cases and portable HTTP/2 scenarios at all
four application listeners. HTTP/2 acceptance requires both protocol-counter
evidence at the selected filter listener and independent recipient-header deltas.
Regression tests reject stale fault evidence and preserve leaks across H2 resets.
The manual [archived Istio verification](istio-proposal.md) applies checksum-pinned
patches to fresh upstream source checkouts and tests their generated host configs
on real Envoy. It runs separately from ordinary CI and does not deploy a cluster
or contribute to stock-platform acceptance.

The final [authenticated acceptance](mesh-acceptance.md) adds resumed identity,
continuous guarded enrollment/upgrade/rollback, actual Istio-agent OCI digest
mismatch and cache recovery, workload permissions, and direct-recipient controls
at all four attachments. Its result is recorded separately from earlier narrower
experiments. Stage receipts reject changed recipient/probe processes; at-most-once
jobs recover interrupted exec responses without duplicating probe traffic.
Owned resources are removed and recorded platform specifications compared before
milestone closure. CI runs local synthetic suites; cluster runs require explicit
private settings and operator acknowledgment.

## Test layers and remaining acceptance work

| Layer | What it proves | Required examples |
| --- | --- | --- |
| Unit | One bounded operation's semantics | Checksums, selectors, overlap, precedence, byte limits |
| Property | Invariants across generated inputs | Redaction idempotence, valid JSON, no forbidden selected field |
| Fuzz | Parser and lifecycle robustness | Invalid UTF-8, nesting, duplicate keys, cancellation, callback order |
| Native/Wasm parity | Same input and policy yield equivalent decisions | Complete synthetic corpus on both runtimes |
| Host integration | Real ABI and filter behavior | Buffer pause/resume, chunking, empty body, response denial |
| End-to-end | Protected data never reaches mock recipient | API response, AI egress, MCP result, tenant confusion |
| Fault and load | Bounded work and recovery | OOM pressure, traps, missing config, concurrent streams, rollback |
| Privacy | Observability cannot become an exfiltration path | Capture logs, traces, metrics, errors, crash diagnostics |

All fixtures are synthetic and local. Keep a separate false-positive corpus and
false-negative corpus per detector, with coverage and known gaps. Do not tune a
detector only against examples used to implement it.

## Security acceptance cases

Split each candidate match at every byte boundary, including multibyte UTF-8.
Test chunk extensions and ambiguous HTTP framing at the proxy boundary, even if
Envoy rejects them before the module. Exercise malformed JSON, duplicate keys,
surrogate escapes, confusable characters, exponential-looking inputs, empty bodies,
and nested arrays. Test a block on the last byte and verify that no earlier byte
or sensitive header was forwarded.

For redaction, assert both absence of protected fields and validity of the entire
output. Check retained types and unchanged permitted values. On any transformation
failure, assert a denial rather than a fallback to the original content.

For tenant isolation, reuse connections and interleave streams with different
identities, policy revisions, and cancellations. A snapshot or buffer from one
request must not become visible to another.

## Performance evidence

Measure baseline proxy versus proxy plus module. Report p50/p95/p99 latency,
throughput, RSS/VM memory, allocations where observable, and failure rates. Include
body sizes of 1, 8, and 64 KiB, multiple rule counts, concurrency, and negative
adversarial inputs. Record hardware, runtime digest, compiler, and build profile.
The [Phase 1 baseline](mesh-acceptance.md#a-bounded-performance-baseline) measures
the 30-byte fixture with and without the pair. Pair p95 was 25.903 ms versus
6.945 ms for the baseline on that bounded profile; 10 ms holder polling adds
latency in each direction. The architecture's 2 ms p95 overhead target is not met
by this prototype. Larger bodies and real policy workloads belong to later phases.

## Documentation and workflow evidence

Build the book and Rust docs, check local links/assets, and inspect diagrams in
light and dark themes. Keep examples synchronized with manifests. A successful
mdBook build alone does not prove links or technical claims are correct.

`scripts/test-safeguards.sh` exercises the scanner in an isolated temporary Git
repository with a deliberately synthetic marker, including a marker deleted in
a later commit. It checks rejection, suppressed output, staged changes before
the first commit, private filenames, and refusal to follow symlinks. This test
runs in the security workflow. Never introduce real credentials for these tests.

Workflows are repository files until they run on GitHub. Local command success
does not establish that remote branch protection, push protection, or schedules
have been enabled.
