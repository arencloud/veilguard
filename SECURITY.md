# Security policy

VeilGuard is pre-release research and engineering work. No version is currently
supported for production DLP. Detection coverage, Wasm compatibility, and incident
handling must pass the release gates in the book before that changes.

## Report privately

When GitHub private vulnerability reporting is enabled, use the repository's
**Security → Report a vulnerability** action. Do not put credentials, personal
data, payloads, or exploit dumps in public issues, PRs, discussions, or CI logs.
If that action is unavailable, ask a maintainer for a private reporting channel
without including the vulnerability details. No security email address has been
established yet; one must be configured before public releases.

Provide a synthetic reproduction, affected version, expected boundary, and
sanitized impact description. Do not include live tenant identifiers or tokens.
The project has no staffed response SLA yet.

## If a secret was exposed

Revoke or rotate the credential with its owner immediately. Restrict access to
affected artifacts and stop further publication. Privately assess repository
history, forks, logs, and artifacts. Deleting a file or rewriting history does
not revoke a secret or guarantee removal from copies. Coordinate any history
rewrite with maintainers, then rerun scans and document metadata-only findings.

The [threat model](docs/src/security.md) and
[repository safeguards](docs/src/repository-security.md) describe the current
design, controls, and limitations. Neither `.gitignore` nor a green scanner run
is proof that a repository contains no sensitive data.
