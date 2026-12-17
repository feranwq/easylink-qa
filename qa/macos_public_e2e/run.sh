#!/bin/bash
# Only standard, disposable, Apple Silicon GitHub machines. Never touch a user's clipboard.
set -euo pipefail
umask 077
if [[ "${GITHUB_ACTIONS:-}" != true || "${RUNNER_ENVIRONMENT:-}" != github-hosted ||
      "$(uname -s)" != Darwin || "$(uname -m)" != arm64 || ! -x /usr/bin/sandbox-exec ]]; then
    echo 'BLOCKED: a disposable macOS arm64 hosted runner with sandbox-exec is required' >&2
    exit 2
fi
cd -- "$(dirname -- "$0")/../.."
scratch="$(mktemp -d)"
mount="$scratch/volume"
mkdir -p "$mount" "$scratch/dotnet" "$scratch/data" "$scratch/client"
mounted=false
cleanup() {
    if [[ "$mounted" == true ]]; then hdiutil detach "$mount" -quiet || return; fi
    rm -rf -- "$scratch"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
export LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8
python3 -B -m qa.macos_public_e2e.fetch "$scratch"
tar -xzf "$scratch/dotnet.tar.gz" -C "$scratch/dotnet"
hdiutil attach "$scratch/client.dmg" -mountpoint "$mount" -readonly -nobrowse -noautoopen -quiet
mounted=true
ditto "$mount/EasyLink.app" "$scratch/EasyLink.app"
hdiutil detach "$mount" -quiet
mounted=false
codesign --verify --deep --strict "$scratch/EasyLink.app"
spctl --assess --type execute "$scratch/EasyLink.app"
echo 'PASS: SHA-256 pinned macOS arm64 EasyLink v1.0.25 DMG; app signature verified'

# Only the product processes are sandboxed. IPC for the GUI and native pasteboard
# stays available. Neither app nor service can initiate non-loopback IP traffic.
cat > "$scratch/local.sb" <<'PROFILE'
(version 1)
(allow default)
(deny network-outbound (remote ip "*:*"))
(allow network-outbound (remote ip "localhost:5033"))
PROFILE
/usr/bin/sandbox-exec -f "$scratch/local.sb" /usr/bin/true
python3 -B -m qa.macos_public_e2e.probe "$scratch"
