<p align="center">
  <img src="docs/src/assets/veilguard-cover.png" alt="VeilGuard — Data loss prevention, by design. A translucent veil filters light across a service mesh." width="100%">
</p>

# VeilGuard

**Data loss prevention for the traffic your services exchange.**

VeilGuard is a Rust project being designed to inspect API responses, outbound AI
requests, and MCP tool results inside an Istio proxy. Its primary deployment
contract is **`apiVersion: extensions.istio.io/v1alpha1`, `kind: WasmPlugin`**.
The planned actions are **allow, block, redact, and audit**, evaluated locally
against an explicit policy.

**Latest release · experimental `0.1.0` · Apache-2.0**

> The paired Rust Wasm adapter passed authenticated acceptance at **sidecar,
> ingress gateway, egress gateway hop, and ambient waypoint** attachments using
> existing `WasmPlugin` features. No Istio or Service Mesh CRD, shared control
> plane, or proxy patch is required. The [acceptance ledger](docs/src/phase1.md)
> records body protection, HTTP/2, resumed TLS identity, faults, guarded rollout,
> artifact failures, and recipient bypass controls.
>
> The v0.1.0 lab mode accepts one synthetic body. It requires the complete
> pair, an authenticated listener and verified maintenance controls. Both the
> release and the Phase 2 candidate are intended for isolated lab use.

**Phase 2 development** · Validate the sample JSON removal policy locally with
`cargo run --quiet --locked -p veilguard-cli -- policy-check < examples/phase2/policy.json`.
The paired filters remove selected JSON fields from requests and responses.
Policies can also block a private-key opening marker or ASCII email match,
even inside a field scheduled for removal. Use `veilguard simulate --event`
to see the versioned decision record for an offline case.
The unreleased queue build passed request and response enforcement and rollback
on all four mesh attachments. Phase 2 still has an open performance gate of
at most 2 ms added p95 over the router for an 8 KiB exchange on a fresh
mutual-TLS connection. [Mesh results and latency measurements](docs/src/phase2-latency.md)

[Download v0.1.0](https://github.com/arencloud/veilguard/releases/tag/v0.1.0) ·
[Read the book](docs/src/README.md) ·
[Architecture](docs/src/architecture.md) ·
[WasmPlugin deployment](docs/src/wasmplugin.md) ·
[Roadmap](docs/src/roadmap.md) ·
[Phase 1 evidence](docs/src/phase1.md) ·
[Host integration](docs/src/host-integration.md) ·
[Lifecycle tests](docs/src/host-lifecycle.md) ·
[Artifact activation](docs/src/host-activation.md) ·
[Security](SECURITY.md)

## The idea

| Protect | Planned behavior |
| --- | --- |
| Customer API responses | Detect PESEL, email, phone, and IBAN; remove or mask approved fields |
| Requests to AI providers | Redact personal data and block prohibited confidential fields before egress |
| Secrets in application traffic | Block recognized key material; record metadata only |
| MCP tool results | Filter structured results using verified caller and tenant context |
| Data exports | Block above configured thresholds; approval workflows are a later integration |
| Tenant boundaries | Apply policy using authenticated context, never a caller-supplied tenant header alone |

These are VeilGuard development goals. Istio supplies the extension mechanism,
not these DLP capabilities.

![Architecture: reviewed configuration enters an Istio proxy; a Rust Wasm filter inspects traffic locally and emits metadata-only events.](docs/src/assets/architecture.svg)

## Start here

Install Rust with rustup, then run from this repository:

```sh
cargo test --workspace --locked
cargo run -p veilguard-cli -- --help
cargo run -p veilguard-cli -- demo
```

The demo prints `Synthetic decision: Block (incomplete inspection)`. It evaluates
metadata only; it accepts no payload and is not a scanner.

The repository pins **Rust 1.100.0 / edition 2024**, the current stable release
verified on **2026-11-26**. See the [official release history](https://blog.rust-lang.org/releases/).
Compiler updates are reviewed changes, with native and Wasm compatibility checks.

## Read it like a book

```sh
cargo install mdbook --version 0.5.4 --locked --root .tools
.tools/bin/mdbook serve --hostname 127.0.0.1 --port 3000
```

Open <http://127.0.0.1:3000>. The book includes search, light and dark themes,
print view, accessible SVG diagrams, operational guidance, and architectural
decision records. Its assets are local; no analytics or remote fonts are added.
Every chapter can also be read directly on GitHub.

## Keep private data private

```sh
bash scripts/install-gitleaks.sh
bash scripts/check-repository.sh
bash scripts/scan-secrets.sh worktree
git config --local core.hooksPath .githooks
```

The optional hook checks the index before committing. GitHub Actions scans the
current tree and all fetched history on pushes, PRs, merge queues, and a weekly
schedule. **CI runs after upload**: enable GitHub push protection and required
checks separately. Scanning is pattern-based and does not prove that arbitrary
personal or confidential data is absent. See [repository security](docs/src/repository-security.md).

## Navigate the project

| Location | Purpose |
| --- | --- |
| `crates/veilguard-core` | Payload-free decision types and fail-closed semantics |
| `crates/veilguard-cli` | Development demo and bounded private host/pair/TLS preflight checks |
| `crates/veilguard-wasm` | Experimental ABI adapter, strict configuration, bounded stream lifecycle |
| `docs/src` | The VeilGuard Book and diagrams |
| `deploy/istio` | Scoped Phase 1 deny-only WasmPlugin templates |
| `.github/workflows` | Rust, documentation, and data leak checks |
| `scripts` / `.githooks` | Repository safeguards, Wasm packaging, synthetic host tests |

See [CONTRIBUTING.md](CONTRIBUTING.md) before contributing and
[CHANGELOG.md](CHANGELOG.md) for changes. Code and original documentation/artwork
are distributed under the [Apache License 2.0](LICENSE); see [NOTICE](NOTICE).
