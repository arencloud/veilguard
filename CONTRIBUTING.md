# Contributing to VeilGuard

Start with the [book](docs/src/README.md) and [roadmap](docs/src/roadmap.md).
Use synthetic data only. Never add customer payloads, real credentials, internal
hostnames, production policies, packet captures, or screenshots containing data.
Do not send private inputs to hosted tools, issue trackers, or pull requests.

## Development loop

```sh
bash scripts/install-gitleaks.sh
git config --local core.hooksPath .githooks
cargo fmt --all
cargo clippy --workspace --all-targets --locked -- -D warnings
cargo test --workspace --locked
cargo doc --workspace --no-deps --locked
bash scripts/check-repository.sh
bash scripts/scan-secrets.sh worktree
bash scripts/scan-secrets.sh history
```

Install mdBook as described in the README and run `.tools/bin/mdbook build`
after documentation changes. See the [testing chapter](docs/src/testing.md) for
Wasm and security gates. Keep Cargo.lock committed. Application code is Rust;
shell scripts, Python test/packaging tools, and YAML support
development and deployment. See the [Phase 1 guide](docs/src/phase1.md) for the
real Envoy suite; native tests alone do not establish host compatibility.
The HTTP/2 lifecycle suite uses a separate Python 3.10+ environment with hash-pinned,
MIT-licensed test dependencies; they are not shipped in the application or OCI image.
The optional [Istio integration proposal](integrations/istio/README.md) requires
Go only to verify proposed upstream host changes. Its source patches, checksums,
generated schemas and wire evidence must stay synchronized. Do not install its
proposed CRDs in a shared cluster as part of routine development.

Use small, reviewable changes with the behavior, tests, and documentation together.
Do not introduce unsafe code into first-party crates. A new dependency must have
a documented need, acceptable license, Wasm suitability, and a maintenance review.
Change defaults and public contracts through an ADR and a migration note.

Tests should verify security boundaries or useful behavior. Use reserved domains
such as `example.invalid`. Do not generate realistic secrets and then add broad
scanner exceptions to hide them. Review all scanner/configuration changes closely.

## Reviews and releases

Security-sensitive changes require a second maintainer review once maintainers
are appointed. Maintainers must configure GitHub rules and a real CODEOWNERS
file before accepting external contributions; no fictitious team is configured.
See [versioning](docs/src/versioning.md) for release gates.

Contributions are accepted under Apache-2.0. Preserve applicable copyright and
third-party notices. Report vulnerabilities privately using [SECURITY.md](SECURITY.md).
