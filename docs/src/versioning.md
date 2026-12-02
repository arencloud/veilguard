# 11. Versioning and releases

## Independently versioned contracts

| Contract | Initial value | Meaning |
| --- | --- | --- |
| Application/workspace | `0.1.0` | Experimental Phase 1 host milestone; no production support |
| Lab configuration | `phase1.v1alpha1` | Implemented deny/synthetic-probe contract, not a DLP policy |
| Paired lab configuration | `phase1.v1alpha2` | Separate feature-gated two-filter experiment; no CRD API change |
| DLP policy schema | `v1alpha1`, `v1alpha2` | Removal rules in both versions. The second version requires an explicit detector list on every route. |
| Kubernetes resource | `extensions.istio.io/v1alpha1` | Istio's WasmPlugin API, independently maintained |
| Event schema | `v1alpha1` | Fixed action, direction and reason in CLI and Wasm decision events |

The Phase 1 schema remains experimental. Pair configuration with its exact
module digest. Older experimental images reject the new `identity_source` field;
rollback must restore the older configuration as well as the image. Do not mix
example manifests across development snapshots.

The paired schema requires both the `paired-filter` build feature and explicit
lab acknowledgment. It adds role and compatibility revision; mismatched peer
configurations deny new streams. Default builds reject it. The paired experimental
image has its own pin in `deploy/istio/phase1-paired-artifact.json`. The older
`phase1-artifact.json` identifies a single-filter snapshot; they are not interchangeable.

The development CLI has `pair-check` alongside the unchanged single-filter
`host-check`. Its fixed report and the sanitized `veilguard.phase1.paired-evidence/1`
record are experimental tooling contracts. The `tls-check` command adds bounded listener preflight for the explicit
`validated_mtls_listener` identity profile. These tools do not certify a
deployment or change Istio's resource schema. Native review accepts paired documents without
enabling paired runtime features in normal Wasm artifacts.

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

This checklist is planned release work. The [experimental packager](phase1.md)
can publish manually with `--push`. No automatic publication or signed release
workflow exists; experimental images are not promoted releases.

## Experimental GitHub release

The `v0.1.0` GitHub prerelease packages the verified Phase 1 modules, a deny-only
lab kit, the offline book, original cover, and SHA-256 checksums. Its release
manifest binds assets to the source commit and public OCI pins. The fault module
is a separate, explicitly labeled lab-only download. No native CLI binaries,
signatures, SBOM, or provenance attestation are supplied. This is manual
experimental distribution, not promotion to production support.

See the [release notes and downloads](https://github.com/arencloud/veilguard/releases/tag/v0.1.0).

## Support policy

No release is production-supported today. Before 1.0, designate maintainers, private
reporting channels, response targets, supported host combinations, upgrade windows,
and how long older versions receive security fixes. Do not imply an LTS promise
until the project has capacity to honor it.

Reference: [Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html).
