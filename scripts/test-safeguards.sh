#!/usr/bin/env bash
# Integration checks use fabricated markers in an isolated, automatically removed
# repository. No real credential or payload is read or printed.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
source_root="$PWD"
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
mkdir -p "$scratch/repo/scripts" "$scratch/repo/.tools/bin"
cp scripts/scan-secrets.sh scripts/check-repository.sh "$scratch/repo/scripts/"
cp .gitleaks.toml "$scratch/repo/"
cp .tools/bin/gitleaks "$scratch/repo/.tools/bin/"
cd "$scratch/repo"
git init --quiet
git config user.name 'Synthetic safeguard test'
git config user.email 'test@example.invalid'
git config commit.gpgsign false
git config core.hooksPath /dev/null
printf '.tools/\n' > .gitignore
printf 'synthetic safe content\n' > fixture.txt
git add .gitignore .gitleaks.toml scripts fixture.txt

expect_pass() {
  if ! "$@" >"$scratch/output" 2>&1; then
    echo 'Safeguard test failed: expected a successful check.' >&2
    exit 1
  fi
}

expect_rejection() {
  local status=0
  "$@" >"$scratch/output" 2>&1 || status=$?
  if [[ "$status" -ne 1 ]]; then
    echo 'Safeguard test failed: expected a finding, not success or a tool error.' >&2
    exit 1
  fi
  if [[ "$(cat "$scratch/output")" == *"$canary_marker"* ]]; then
    echo 'Safeguard test failed: scanner output exposed the synthetic marker.' >&2
    exit 1
  fi
}

expect_pass bash scripts/check-repository.sh
expect_pass bash scripts/scan-secrets.sh staged
expect_pass bash scripts/scan-secrets.sh worktree

# Construct an inert marker, never a usable private key.
canary_marker=$(printf '%s' '-----BEGIN ' 'PRIVATE KEY-----')
printf '%s\n' "$canary_marker" > fixture.txt
expect_rejection bash scripts/scan-secrets.sh worktree
git add fixture.txt
expect_rejection bash scripts/scan-secrets.sh staged
git commit --quiet -m 'Synthetic marker for scanner test'
printf 'synthetic safe content\n' > fixture.txt
git add fixture.txt
git commit --quiet -m 'Remove synthetic marker from current tree'
expect_pass bash scripts/scan-secrets.sh worktree
expect_rejection bash scripts/scan-secrets.sh history

mkdir .docker
for private_path in credentials.json .docker/config.json auth.json kubeconfig synthetic.kubeconfig; do
  printf '{}\n' > "$private_path"
  git add "$private_path"
  expect_rejection bash scripts/check-repository.sh
  git rm --quiet --cached "$private_path"
  rm "$private_path"
done

ln -s "$source_root/README.md" external-link
expect_rejection bash scripts/scan-secrets.sh worktree
echo 'Safeguard tests passed: clean scans, worktree/staged findings, deleted-history finding, private filename, symlink, and no marker disclosure.'
