# Changelog

Changes are recorded here before a tagged release. Dates use ISO 8601.

## Unreleased — 0.1.0-dev.0

### Added

- Rust 1.100.0 / edition 2024 workspace with a payload-free decision contract and
  a development CLI; incomplete enforcement evaluates to block.
- Istio `extensions.istio.io/v1alpha1` / `WasmPlugin` architecture and design template.
- The VeilGuard Book: scope, threat model, runtime design, policy proposal,
  compatibility gates, operations, release strategy, and phased delivery.
- Original cover illustration, local SVG diagrams, and a custom mdBook theme.
- Apache-2.0 license, contribution guidance, and private reporting guidance.
- Git ignore rules, checksum-pinned Gitleaks, local commit hook, and GitHub CI.

### Limitations

- No DLP detector, redactor, policy loader, Wasm plugin, or deployment is implemented.
- No release has been published; no production compatibility is claimed.
