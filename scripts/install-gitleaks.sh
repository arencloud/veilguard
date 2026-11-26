#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
version=8.30.1
case "$(uname -s)-$(uname -m)" in
  Darwin-arm64) platform=darwin_arm64; checksum=b40ab0ae55c505963e365f271a8d3846efbc170aa17f2607f13df610a9aeb6a5 ;;
  Darwin-x86_64) platform=darwin_x64; checksum=dfe101a4db2255fc85120ac7f3d25e4342c3c20cf749f2c20a18081af1952709 ;;
  Linux-aarch64) platform=linux_arm64; checksum=e4a487ee7ccd7d3a7f7ec08657610aa3606637dab924210b3aee62570fb4b080 ;;
  Linux-x86_64) platform=linux_x64; checksum=551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb ;;
  *) echo 'Unsupported platform; use a supported Linux or macOS host.' >&2; exit 2 ;;
esac
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
curl --fail --silent --show-error --location --proto '=https' --tlsv1.2 \
  "https://github.com/gitleaks/gitleaks/releases/download/v${version}/gitleaks_${version}_${platform}.tar.gz" \
  --output "$scratch/archive.tar.gz"
actual=$(shasum -a 256 "$scratch/archive.tar.gz")
if [[ "${actual%% *}" != "$checksum" ]]; then
  echo 'Gitleaks checksum verification failed.' >&2
  exit 1
fi
tar -xzf "$scratch/archive.tar.gz" -C "$scratch" gitleaks
mkdir -p .tools/bin
install -m 755 "$scratch/gitleaks" .tools/bin/gitleaks
echo "Installed checksum-verified Gitleaks ${version} into .tools/bin."
