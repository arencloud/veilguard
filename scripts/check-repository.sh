#!/usr/bin/env bash
# Filename guard only. Never print filenames or contents that could be sensitive.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
bad=0
while IFS= read -r -d '' path; do
  case "$path" in
    tmp/*|*.local.json) bad=$((bad + 1)) ;;
    .env.example|*/.env.example|.env.*.example|*/.env.*.example) continue ;;
    .idea/*|.vscode/*|.env|.env.*|*/.env|*/.env.*|*.pem|*.key|*.p12|*.pfx|*.jks|*.keystore|id_rsa*|*/id_rsa*|id_ed25519*|*/id_ed25519*|credentials*|*/credentials*|secrets/*|*/secrets/*|private/*|*/private/*|.aws/*|.azure/*|.kube/*|.docker/*|*/.docker/*|.config/containers/*|*/.config/containers/*|auth.json|*/auth.json|kubeconfig|*/kubeconfig|*.kubeconfig|*.local.toml|*.local.yaml|*.local.yml|data/*|*/data/*|captures/*|exports/*|*.pcap|*.pcapng|*.har|*.log|*.dump|*.sql|*.sqlite*|*.db|*.dmp|core|core.*|target/*|book/*|.tools/*)
      bad=$((bad + 1)) ;;
  esac
done < <(git ls-files -z --cached)
if ((bad > 0)); then
  echo "Repository guard rejected ${bad} staged/tracked private or generated path(s). Inspect the index locally; no paths were logged." >&2
  exit 1
fi
echo 'Repository filename guard passed.'
