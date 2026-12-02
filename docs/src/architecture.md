# 4. Architecture

## One local decision boundary

VeilGuard's primary runtime is a Rust `cdylib` compiled to Proxy-Wasm and loaded
through **`extensions.istio.io/v1alpha1` / `WasmPlugin`**. The native CLI compiles policies and simulates body decisions offline. No network inspection service is required.

![Control plane, Wasm inspection boundary, downstream service, and metadata-only telemetry.](assets/architecture.svg)

Platform engineers review policy and the module digest. Istio distributes the
extension configuration to selected Envoy proxies. Each HTTP stream gets isolated
inspection state; the adapter translates host callbacks into a shared Rust engine.
Only a validated result may leave the proxy. Sanitized operational events take a
separate path.

## Crate boundaries

| Crate | Responsibility | State |
| --- | --- | --- |
| `veilguard-core` | Decisions, limits, findings, engine contracts | Decision subset implemented |
| `veilguard-cli` | Offline policy checks, decision simulation and host preflight tools | Developer tools implemented |
| `veilguard-policy` | Strict schema, compiled selectors, bounded JSON removal shared by CLI and Wasm | Phase 2 field removal implemented |
| Detectors in `veilguard-policy` | Bounded matching on original decoded JSON | PKCS #8 opening markers and an ASCII email subset implemented |
| `veilguard-wasm` | Proxy-Wasm ABI, bounded lifecycle, strict configuration and peer checks | Experimental adapter implemented; see [evidence](phase1.md) |
| `veilguard-testkit` | Synthetic fixtures, host tests, parity checks, fault injection | Planned |

Dependencies flow from adapters into the engine. The core must never depend on
Envoy, Kubernetes, a network client, a wall clock, or an exporter. Identity and
timing arrive through explicit inputs. Policy compilation happens outside the
per-message hot path; requests hold a reference to one immutable revision.

The initial `decide` function models mode and completeness only. Its caller must
truthfully establish completeness and execute the obligation. It is not a security
boundary by itself, and a returned `Redact` is not an already sanitized body.

## Control plane and artifact lifecycle

Use Git-reviewed, synthetic policy examples for development. Production policy
belongs in an access-controlled deployment repository without raw samples or
credentials. Kubernetes RBAC limits who may change WasmPlugin resources and
registry Secret references. Admission/promotion verifies module signatures and
approved digests; WasmPlugin checksum pinning alone is not signature verification.

Start with policy embedded in `pluginConfig`. Do not add a custom controller,
database, or remote policy fetcher until concrete scale requirements justify it.
Policy updates compile atomically. A stream keeps the revision selected at its
start; failed reloads must not produce partial policy state.

## Data plane constraints

- No filesystem or network access is needed by first-party inspection code.
- Use bounded vectors, parser depth, detector count, and findings count.
- Precompile bounded regexes; avoid backtracking engines and per-request compilation.
- Reject unsupported content encodings until decompression is deliberately designed.
- Cap both per-stream memory and active streams per VM/worker; configure Envoy
  connection/buffer limits too. Wasm allocation limits alone do not bound host memory.
- Avoid global mutable request state. Host callbacks can interleave streams.
- Do not assume native test results establish Wasm runtime behavior.

## Capacity planning, not performance promises

Candidate starting limits are 64 KiB body size, JSON depth 32, and 128 findings.
JSON depth and findings are design inputs. Phase 1 enforces body and active-stream
limits but has no JSON parser or findings engine. At 128 concurrent
streams, raw 64 KiB buffers alone consume 8 MiB per worker; parsing, output copies,
VM memory, and host buffering increase that substantially. Measure amplification
and derive limits from a documented memory budget before expanding body sizes.

The initial benchmark target is at most 2 ms added p95 latency on 8 KiB JSON in a
declared lab profile. The Phase 2 candidate added 16.17 ms over the router on
fresh mutual-TLS connections with four clients and two proxy workers. See the
[benchmark configuration and measurements](phase2.md#integrated-build-benchmark).
