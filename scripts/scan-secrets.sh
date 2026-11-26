#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(git rev-parse --show-toplevel)"
scanner="$PWD/.tools/bin/gitleaks"
if [[ ! -x "$scanner" ]]; then
  echo 'Install the pinned scanner first: bash scripts/install-gitleaks.sh' >&2
  exit 2
fi
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
mode=${1:-worktree}
args=(--config "$PWD/.gitleaks.toml" --redact=100 --no-banner --ignore-gitleaks-allow)
case "$mode" in
  history)
    if ! git rev-parse --verify HEAD >/dev/null 2>&1; then
      echo 'No commits yet; history scan is not applicable. Run the worktree scan.'
      exit 0
    fi
    command=(git --log-opts=--all .) ;;
  staged) command=(git --pre-commit --staged .) ;;
  worktree)
    mkdir "$scratch/source"
    while IFS= read -r -d '' path; do
      if [[ -L "$path" ]]; then
        echo 'Symlinks require review; scan stopped without following links.' >&2
        exit 1
      fi
      if [[ -f "$path" ]]; then
        mkdir -p "$scratch/source/$(dirname "$path")"
        cp "$path" "$scratch/source/$path"
      fi
    done < <(git ls-files -z --cached --others --exclude-standard)
    command=(dir "$scratch/source") ;;
  *) echo 'Usage: bash scripts/scan-secrets.sh [worktree|staged|history]' >&2; exit 2 ;;
esac
# Redaction alone can leave surrounding sensitive text. Suppress ALL scanner
# output and delete the private temporary log; CI never uploads scan reports.
if "$scanner" "${command[@]}" "${args[@]}" >"$scratch/scanner.log" 2>&1; then
  echo "Secret scan passed (${mode})."
else
  result=$?
  echo "Secret scan failed (${mode}, exit ${result}). Findings or a scanner error require private local review; output was suppressed." >&2
  exit "$result"
fi
