# Glossary and sources

## Shared vocabulary

| Term | Meaning here |
| --- | --- |
| DLP | Data loss prevention: policies and controls that reduce unintended disclosure |
| Data plane | The proxy and local inspection logic handling application traffic |
| Control plane | Reviewed configuration and artifact distribution to proxies |
| Proxy-Wasm | The ABI between a WebAssembly extension and its proxy host |
| WasmPlugin | The Istio resource that selects, configures, and loads the module |
| Enforce | Perform the decision, blocking incomplete required inspection |
| Observe | Forward unchanged traffic while recording a hypothetical decision |
| Fail closed | Refuse protected traffic when a required safety condition cannot be established |
| Redact | Perform a validated transformation before forwarding a permitted result |
| Trusted identity | Context established by configured authentication, not an asserted header |
| Policy snapshot | An immutable compiled revision held for one stream's lifetime |
| OCI digest | Content identity of a published artifact; distinct from approval/signature |
| MSRV | Minimum supported Rust version |
| Synthetic fixture | Deliberately fabricated test data unrelated to a real person or credential |

## Primary references

Reviewed on **2026-11-26**. Upstream "latest" pages move; every supported release
must record its exact tested versions rather than depending on these links alone.

- [Rust release history](https://blog.rust-lang.org/releases/) — stable compiler pin.
- [Rust 2024 edition guide](https://doc.rust-lang.org/edition-guide/rust-2024/index.html) — edition semantics.
- [Istio WasmPlugin API](https://istio.io/latest/docs/reference/config/proxy_extensions/wasm-plugin/) — deployment fields, phases, attachment, and failure strategy.
- [Proxy-Wasm Rust SDK](https://github.com/proxy-wasm/proxy-wasm-rust-sdk) — implementation surface to evaluate in phase 1.
- [Envoy HTTP filters](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/http/http_filters) — request/response filter lifecycle.
- [OpenShift Service Mesh 3.2 release notes](https://docs.redhat.com/en/documentation/red_hat_openshift_service_mesh/3.2/html-single/release_notes/index) — vendor support context, not a tested VeilGuard matrix.
- [mdBook](https://rust-lang.github.io/mdBook/) — local documentation build and reader.
- [Gitleaks](https://github.com/gitleaks/gitleaks) — repository secret detection and CLI behavior.
- [GitHub push protection](https://docs.github.com/en/code-security/concepts/secret-security/command-line-push-protection) — earlier protection than post-push CI.
- [Semantic Versioning](https://semver.org/spec/v2.0.0.html) — public version format.
- [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) — project license; full text is in root LICENSE.

## Decisions still requiring evidence

The candidate Wasm target, module imports, host identity properties, bounded
response interception, deployment topology, exact host matrix, detector accuracy,
and performance targets remain engineering work. The source references describe
upstream mechanisms; they do not prove VeilGuard has implemented them.
