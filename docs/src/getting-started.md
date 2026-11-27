# 2. Your first local session

## Prerequisites

Use Git and rustup on Linux or macOS. Rust 1.100.0 and edition 2024 are pinned in
the repository. Rustup installs missing components when Cargo is invoked. Initial
tool installation requires network access. The CLI makes no network calls; its
`host-check` command reads one bounded host configuration from standard input;
`pair-check` reviews a selected ordered pair, and `tls-check` reviews mandatory
client-TLS configuration. All emit fixed checks without
printing configuration values; see [private preflight](paired-mesh.md).
They never scan application payloads. Windows application development is not yet tested;
the repository scripts require Bash and Unix utilities.

From the project root:

```sh
cargo test --workspace --locked
cargo run -p veilguard-cli -- --version
cargo run -p veilguard-cli -- demo
```

Expected output from the last two commands:

```text
veilguard 0.1.0
Synthetic decision: Block (incomplete inspection)
```

For a private host-setting check, see [host integration](host-integration.md).

The demo evaluates a fixed metadata-only input. It does not accept a file, scan
a message, or load the example policy. Unknown arguments produce a generic error
and exit status 2 without echoing the argument.

## Build the experimental Wasm adapter

```sh
bash scripts/build-wasm.sh --paired
python3 scripts/inspect-wasm.py dist/veilguard-paired.wasm
```

The module is written to ignored `dist/veilguard-paired.wasm`. See the
[Phase 1 guide](phase1.md) for Docker host tests, OCI packaging, configuration,
and the required paired installation contract.

## Read the local book

```sh
cargo install mdbook --version 0.5.4 --locked --root .tools
.tools/bin/mdbook serve --hostname 127.0.0.1 --port 3000
```

Visit <http://127.0.0.1:3000>. Search finds topics across chapters; the theme menu
offers light and dark views. The print button produces a continuous edition.
For a static build, run `.tools/bin/mdbook build`; output goes to ignored `book/`.

For API documentation:

```sh
cargo doc --workspace --no-deps --locked --open
```

## Enable local leak checks

```sh
bash scripts/install-gitleaks.sh
git config --local core.hooksPath .githooks
bash scripts/check-repository.sh
bash scripts/scan-secrets.sh worktree
```

The installer downloads an exact Gitleaks release and verifies a committed SHA-256
checksum. The hook scans staged changes. The worktree scan includes tracked and
unignored files, but deliberately excludes ignored local files. The history scan
checks fetched refs; an empty repository reports that there is no history yet.

If a scan fails, investigate privately on your machine. The wrapper intentionally
does not print findings or retain its temporary log. See
[repository security](repository-security.md) for safe triage and scanner limits.

## Common problems

| Symptom | Next step |
| --- | --- |
| Rust toolchain unavailable | Check access to official rustup distribution servers; keep the pin intact |
| `--locked` rejects a change | Review dependency changes, regenerate Cargo.lock deliberately, then rerun checks |
| Documentation tool not found | Use `.tools/bin/mdbook`, or install the pinned version as above |
| Filename guard rejects a commit | Inspect your index locally; remove private/generated paths from Git tracking |
| Scanner fails without findings | Check the pinned binary version and config locally; do not paste raw output |
| The deployment example does not work | Replace scoped lab placeholders; it denies by design. Read the [paired acceptance procedure](mesh-acceptance.md) |
