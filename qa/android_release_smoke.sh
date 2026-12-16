#!/usr/bin/env bash
# Public 1.x release baseline only. No credentials, uploads, app logs, or screenshots.
set -euo pipefail
umask 077

apk_url='https://github.com/feranwq/easylink-releases/releases/download/v1.0.25/EasyLink_1.0.25_600025_universal_release.apk'
apk_sha='3b0164d7a7244704d6d07a52b964fc8f72bbc0055df275f3d7898e95abcddde7'
app_id='cn.ppps.forwarder.easylink'
activity='cn.ppps.forwarder.activity.SplashActivity'
version_code='600025'
mode="${1:-inspect}"

if [[ "$mode" != inspect && "$mode" != startup ]]; then
    echo 'Usage: android_release_smoke.sh [inspect|startup]' >&2
    exit 2
fi
if [[ "$mode" == startup && ( "${GITHUB_ACTIONS:-}" != true || "${RUNNER_ENVIRONMENT:-}" != github-hosted ) ]]; then
    echo 'BLOCKED: Device startup mode requires a disposable GitHub-hosted runner' >&2
    exit 2
fi
sdk="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}"
tools="$sdk/build-tools/35.0.0"
if [[ -z "$sdk" || ! -x "$tools/aapt" || ! -x "$tools/apksigner" ]]; then
    echo 'BLOCKED: preinstalled Android build-tools 35.0.0 are required (no license changes attempted)' >&2
    exit 2
fi

scratch="$(mktemp -d)"
emulator_pid=''
adb="$sdk/platform-tools/adb"
serial='emulator-5554'
cleanup() {
    if [[ -n "$emulator_pid" ]]; then
        timeout 10s "$adb" -s "$serial" emu kill >/dev/null 2>&1 || :
        kill "$emulator_pid" >/dev/null 2>&1 || :
        wait "$emulator_pid" 2>/dev/null || :
    fi
    rm -rf -- "$scratch"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

apk="$scratch/published.apk"
curl --proto '=https' --proto-redir '=https' --fail --silent --show-error --location \
    --retry 2 --max-time 90 --output "$apk" "$apk_url"
if ! printf '%s  %s\n' "$apk_sha" "$apk" | sha256sum --check --status; then
    echo 'FAIL: public APK SHA-256 differs from the pinned release' >&2
    exit 1
fi
if ! "$tools/apksigner" verify "$apk" >/dev/null 2>&1; then
    echo 'FAIL: APK signature verification' >&2
    exit 1
fi
info="$("$tools/aapt" dump badging "$apk")"
grep -Fq "package: name='$app_id' versionCode='$version_code'" <<<"$info"
grep -Fq "launchable-activity: name='$activity'" <<<"$info"
grep -Eq "^native-code:.*'x86_64'" <<<"$info"
echo 'PASS: published Android v1.0.25 APK checksum, signature, package/version, launcher, x86_64'

if [[ "$mode" == inspect ]]; then
    echo 'NOT RUN: emulator, application operations, or 2.0 candidate'
    exit 0
fi

emulator="$sdk/emulator/emulator"
avdmanager="$sdk/cmdline-tools/latest/bin/avdmanager"
image='system-images;android-35;default;x86_64'
if [[ ! -r /dev/kvm || ! -w /dev/kvm || ! -x "$emulator" || ! -x "$avdmanager" ||
      ! -x "$adb" || ! -f "$sdk/system-images/android-35/default/x86_64/system.img" ]]; then
    echo 'BLOCKED: pre-provisioned KVM, emulator and Android 35 AOSP x86_64 image are required' >&2
    exit 2
fi
if "$adb" devices | awk 'NR > 1 && NF { found = 1 } END { exit !found }'; then
    echo 'BLOCKED: runner already has an attached device' >&2
    exit 2
fi
export ANDROID_USER_HOME="$scratch/android-user"
export ANDROID_AVD_HOME="$scratch/avd"
mkdir -p "$ANDROID_USER_HOME" "$ANDROID_AVD_HOME"
printf 'no\n' | "$avdmanager" create avd --name public-qa --package "$image" >"$scratch/avd.log" 2>&1 || {
    echo 'BLOCKED: cannot create a clean Android QA virtual device' >&2
    exit 2
}
"$emulator" -avd public-qa -port 5554 -accel on -no-window -no-audio -no-boot-anim \
    -no-snapshot -wipe-data -gpu swiftshader >"$scratch/emulator.log" 2>&1 &
emulator_pid=$!
booted=false
for ((i=0; i<90; i++)); do
    if ! kill -0 "$emulator_pid" >/dev/null 2>&1; then
        echo 'FAIL: Android emulator exited before boot' >&2
        exit 1
    fi
    boot="$(timeout 5s "$adb" -s "$serial" shell getprop sys.boot_completed 2>/dev/null || true)"
    if [[ "$boot" == 1 ]]; then booted=true; break; fi
    sleep 2
done
if [[ "$booted" != true ]] || [[ "$("$adb" -s "$serial" shell getprop ro.kernel.qemu)" != 1 ]]; then
    echo 'FAIL: did not verify a ready Android emulator' >&2
    exit 1
fi
# This baseline exercises local startup only. It does not require cloud access.
"$adb" -s "$serial" shell cmd connectivity airplane-mode enable >/dev/null
"$adb" -s "$serial" shell svc wifi disable >/dev/null
"$adb" -s "$serial" shell svc data disable >/dev/null
[[ "$("$adb" -s "$serial" shell settings get global airplane_mode_on)" == 1 ]]
if "$adb" -s "$serial" shell pm path "$app_id" | grep -q '^package:'; then
    echo 'BLOCKED: application was already installed in the QA emulator' >&2
    exit 2
fi
if ! "$adb" -s "$serial" install "$apk" >"$scratch/install.log" 2>&1; then
    echo 'FAIL: published APK did not install' >&2
    exit 1
fi
grep -Fxq 'Success' "$scratch/install.log"
if ! "$adb" -s "$serial" shell am start -W -n "$app_id/$activity" >"$scratch/launch.log" 2>&1; then
    echo 'FAIL: Android launcher could not start the application' >&2
    exit 1
fi
if ! grep -Fxq 'Status: ok' "$scratch/launch.log"; then
    echo 'FAIL: Android did not report a successful launcher start' >&2
    exit 1
fi
sleep 8
running="$("$adb" -s "$serial" shell pidof "$app_id")"
if [[ ! "$running" =~ ^[0-9]+([[:space:]][0-9]+)*$ ]]; then
    echo 'FAIL: application process was not alive after startup' >&2
    exit 1
fi
echo 'PASS: the published Android APK installed, launched and stayed alive on a clean emulator'
echo 'NOT RUN: application-to-service sync, Play variant, or 2.0 candidate'

