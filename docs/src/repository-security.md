# 12. Repository security

## Layers, with honest limits

`.gitignore` reduces accidental staging. The filename guard rejects known private
and generated paths already in the index. Gitleaks checks recognized secret
patterns. The optional commit hook runs before a local commit; GitHub Actions
runs after content has already reached GitHub. Human review remains necessary
for personal data, business documents, images, and unfamiliar secret formats.

None of these controls establishes that all sensitive data is absent. Text scans
do not inspect image pixels, and a plausible customer record may contain no
recognizable credential. Never commit real payload fixtures or screenshots.

## What is configured in the repository

| Control | Behavior |
| --- | --- |
| `.gitignore` | Excludes credentials, local config, IDE files, captures, dumps, and build outputs |
| `check-repository.sh` | Fails on sensitive/generated filenames in the Git index without printing paths |
| `install-gitleaks.sh` | Downloads version 8.30.1 and verifies a committed per-platform SHA-256 |
| `scan-secrets.sh staged` | Scans staged changes for the optional commit hook |
| `scan-secrets.sh worktree` | Scans tracked and unignored files in a private temporary snapshot |
| `scan-secrets.sh history` | Scans all locally fetched history; CI fetches with depth 0 |
| `.gitleaks.toml` | Extends default rules and adds private-key-marker detection; no broad allowlists |
| GitHub workflows | Read-only permissions, SHA-pinned checkout, no persisted checkout credentials |
| Dependabot | Weekly Cargo and Actions update proposals |

The wrapper suppresses all scanner output, because redacting a matched token can
still expose surrounding personal data. Logs are kept only in a mode-0700 temporary
directory and deleted on exit. Reports and scan findings are never uploaded as
artifacts or posted to PRs. The worktree scan refuses symlinks rather than following
them outside the repository. Ignored files and unreachable remote history are not
covered by this scan.

## What administrators still need to enable

These are GitHub settings, not effects of adding a workflow file:

1. Enable secret scanning and push protection where the account/repository supports them.
2. Require `Rust checks`, `Documentation build`, and `Secret and sensitive-file scan`
   on protected branches and merge queues, with no unreviewed bypass.
3. Require reviews, including real owners for workflows, scripts, scanner config,
   policy semantics, and dependency changes. Add CODEOWNERS after maintainers are named.
4. Restrict workflow permissions and Action sources; keep fork PRs unprivileged.
5. Enable private vulnerability reporting and establish a private fallback channel.

A malicious PR can propose changes to its own workflow, script, or scanner rules.
Branch protection and independent review of those files are required. For stronger
enforcement, use an organization-required workflow or ruleset owned outside the
contributing branch. Do not use `pull_request_target` to execute untrusted code.

CI can block a merge only when administrators require the checks. It cannot prevent
the original push from exposing data; use local hooks and GitHub push protection
for earlier intervention. Hooks are opt-in and can be bypassed. Do not claim they
are an enforced server-side control.

## Triage without spreading a finding

Investigate on a trusted local machine. Verify the scanner version and config if
the wrapper fails unexpectedly. If detailed output is needed, write it to an
access-restricted file outside the repository using a direct Gitleaks invocation
with `--redact=100`; inspect locally, then delete it. Even redacted output can be
sensitive. Never paste it into chat, tickets, public issues, or CI logs.

For a real credential, revoke/rotate first and coordinate private cleanup of
history and copies. For a false positive, prefer a less realistic synthetic
example. If an exception is unavoidable, scope it to a reviewed fingerprint with
an explanation and expiry; do not exclude entire fixture directories or rules.
Inline `gitleaks:allow` directives are ignored by the wrapper.

`.gitignore` does not untrack existing files. Remove unwanted index entries while
preserving local files, and scan historical commits separately. Keep Cargo.lock:
it is dependency evidence, not an accidental build artifact.

Sources: [Gitleaks](https://github.com/gitleaks/gitleaks),
[GitHub push protection](https://docs.github.com/en/code-security/concepts/secret-security/command-line-push-protection),
[GitHub rulesets](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets).
