#!/usr/bin/env bash
# Reuse only the license files provisioned by the GitHub runner image.
set -euo pipefail
if [[ "${GITHUB_ACTIONS:-}" != true || "${RUNNER_ENVIRONMENT:-}" != github-hosted || "$(uname -m)" != x86_64 ]]; then
    echo 'BLOCKED: a standard disposable GitHub-hosted Linux x64 runner is required' >&2
    exit 2
fi
sdk="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}"
manager="$sdk/cmdline-tools/latest/bin/sdkmanager"
license_dir="$sdk/licenses"
if [[ -z "$sdk" || ! -x "$manager" || ! -s "$license_dir/android-sdk-license" ]]; then
    echo 'BLOCKED: the hosted image lacks the Android tools or its pre-provisioned SDK license file' >&2
    exit 2
fi
if [[ ! -c /dev/kvm ]]; then
    echo 'BLOCKED: the hosted runner does not expose KVM' >&2
    exit 2
fi
if [[ ! -r /dev/kvm || ! -w /dev/kvm ]]; then
    sudo chown "$(id -u):$(id -g)" /dev/kvm
fi
license_snapshot() {
    LC_ALL=C find "$license_dir" -maxdepth 1 -type f -exec sha256sum {} + | LC_ALL=C sort
}
before="$(license_snapshot)"
log="$(mktemp)"
trap 'rm -f -- "$log"' EXIT
ok=true
if [[ ! -x "$sdk/emulator/emulator" || ! -f "$sdk/system-images/android-35/default/x86_64/system.img" ]]; then
    echo 'Provisioning the official emulator and AOSP 35 x86_64 from the hosted image SDK, with closed stdin.'
    timeout 8m "$manager" --sdk_root="$sdk" --install \
        emulator 'system-images;android-35;default;x86_64' </dev/null >"$log" 2>&1 || ok=false
fi
if [[ "$(license_snapshot)" != "$before" ]]; then
    echo 'BLOCKED: the hosted SDK license files unexpectedly changed' >&2
    exit 2
fi
if [[ "$ok" != true || ! -x "$sdk/emulator/emulator" || ! -f "$sdk/system-images/android-35/default/x86_64/system.img" ]]; then
    if grep -Eiq '(license.*(not accepted|agreement|accepted)|review licenses)' "$log"; then
        echo 'BLOCKED: emulator installation needs license acceptance not provided by the hosted runner' >&2
    else
        echo 'BLOCKED: cannot provision the emulator and selected AOSP system image' >&2
        grep -Ei 'failed|error|not found|no space' "$log" | head -n 6 || true
    fi
    exit 2
fi
"$sdk/emulator/emulator" -version 2>&1 | head -n 3
echo 'PASS: official AOSP x86_64 emulator prerequisites; no license files were changed'
