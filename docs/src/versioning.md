# 11. Versioning and releases

## Four contracts, four explicit versions

| Contract | Initial value | Meaning |
| --- | --- | --- |
| Application/workspace | `0.1.0-dev.0` | Current unreleased foundation |
| Policy schema | Proposed `v1alpha1` | VeilGuard's own pluginConfig format, not implemented |
| Kubernetes resource | `extensions.istio.io/v1alpha1` | Istio's WasmPlugin API, independently maintained |
| Event schema | Proposed `v1alpha1` | Closed metadata-only telemetry format, not implemented |

The matching alpha names do not couple these contracts. A policy schema change
does not change Istio's `apiVersion`. A Rust SDK upgrade does not establish proxy
compatibility. Track module ABI, SDK, compiler, policy, event, and host versions
together in every release's compatibility manifest.

## Semantic versioning policy

Use `MAJOR.MINOR.PATCH`, with `-alpha.N`, `-beta.N`, and `-rc.N` for previews.
Tag releases as `v0.2.0`, for example; the Cargo version omits the `v`. All
first-party crates move together initially. The repository's `publish = false`
remains until an intentional distribution decision; no current crate is published.

Before 1.0, breaking public API, policy, or CLI changes require a minor increment
and migration notes. Patch releases must preserve declared contracts. After 1.0,
breaking public contracts require a major version. Adding a backward-compatible
feature is minor; compatible fixes are patch. Any detector change that materially
changes allow/block results requires explicit impact notes and canary evaluation,
even when classified as a bug fix.

Never reuse a release tag or replace bytes at an existing digest. Deprecate schema
features with a documented transition window; reject unknown schema versions rather
than silently interpreting them under new semantics.

## Rust and dependencies

Rust 1.100.0, edition 2024, is pinned as of 2026-11-26. The initial MSRV matches the
pinned compiler. Track the latest stable Rust through reviewed update PRs; do not
float CI on `stable` while developers use a different compiler. Update
rust-toolchain.toml, workspace rust-version, release notes, and compatibility
evidence together. MSRV increases are called out as compatibility changes.

Commit Cargo.lock and use `--locked`. Dependabot covers Cargo and Actions; scanner,
mdBook, compiler, and vendored design tooling pins require a maintainer's periodic
review. Actions are pinned to full commit SHAs. First-party application code is
Rust; documentation tooling and deployment YAML are not runtime services.

## Release checklist

1. Freeze scope, update the workspace version and changelog, and document migrations.
2. Pass native, Wasm, host, privacy, detector, fuzz, and performance gates for that release.
3. Run secret scans, dependency advisories, license checks, and independent review
   required by the milestone; no unresolved critical/high findings for 1.0.
4. Build the Wasm module and native tools in a documented reproducible environment.
5. Produce checksums, SBOM, source provenance, licenses/notices, and compatibility manifest.
6. Sign and verify artifacts; promote OCI images by immutable digest with approved identity.
7. Validate install, synthetic enforcement probes, upgrades, and rollback from the book.
8. Have a maintainer approve publication; publish release notes and support policy.

This checklist is planned release work. No release/publish workflow currently
exists, and this repository does not auto-publish binaries, pages, or images.

## Support policy

No release is production-supported today. Before 1.0, designate maintainers, private
reporting channels, response targets, supported host combinations, upgrade windows,
and how long older versions receive security fixes. Do not imply an LTS promise
until the project has capacity to honor it.

Reference: [Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html).
