#!/usr/bin/env bash
# A private virtual Android network, with one path to one disposable service.
set -euo pipefail
umask 077
if [[ "${GITHUB_ACTIONS:-}" != true || "${RUNNER_ENVIRONMENT:-}" != github-hosted ]]; then
    echo 'BLOCKED: requires a disposable GitHub-hosted runner' >&2
    exit 2
fi
root="$(cd -- "$(dirname -- "$0")/../.." && pwd)"
cd -- "$root"
sdk="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}"
test -x "$sdk/emulator/emulator" && test -x "$sdk/platform-tools/adb"
test -x "$sdk/build-tools/35.0.0/apksigner"

server_image=docker.io/wqferan/easylink-server@sha256:969e4acd71c1d0c0a04a76db5eb9d8ed59b1cf1f431c6ed1a38f69373dca3d34
case "${EASYLINK_ANDROID_VARIANT:-baseline}" in
    baseline)
        apk_url=https://github.com/feranwq/easylink-releases/releases/download/v1.0.25/EasyLink_1.0.25_600025_universal_release.apk
        apk_sha=3b0164d7a7244704d6d07a52b964fc8f72bbc0055df275f3d7898e95abcddde7
        ;;
    standard)
        apk_url=https://github.com/feranwq/easylink-releases/releases/download/v2.0.0-qa.1/EasyLink-7034f386-standard-debug.apk
        apk_sha=97e76d544a088d0d7d4dc4b96415ceff6c6055a13097dd570aea22c2c10556fa
        ;;
    play)
        apk_url=https://github.com/feranwq/easylink-releases/releases/download/v2.0.0-qa.1/EasyLink-7034f386-play-debug.apk
        apk_sha=a3fc041fc6de59966e8987851ffef414ade4fa725cc5ef28abf48f9bb98a99f7
        ;;
    *) echo 'FAIL: select a pinned Android QA target' >&2; exit 2 ;;
esac
app_id=cn.ppps.forwarder.easylink
apk_activity=cn.ppps.forwarder.activity.SplashActivity
scratch="$(mktemp -d)"
slug="el-qa-$(basename "$scratch" | tr -cd '[:alnum:]')"
volume="$slug-data"
namespace="$slug"
owner="$(id -un)"
serial=emulator-5554
export ANDROID_HOME="$sdk" ANDROID_SDK_ROOT="$sdk"
export ANDROID_AVD_HOME="$scratch/avd" ANDROID_USER_HOME="$scratch/android-home"
mkdir -- "$ANDROID_AVD_HOME" "$ANDROID_USER_HOME"
socket="$scratch/loopback.sock"
bridge_pids=()
owns_ns=false

guest() {
    sudo ip netns exec "$namespace" sudo -u "$owner" env \
        HOME="$HOME" PATH="$PATH" ANDROID_HOME="$sdk" ANDROID_SDK_ROOT="$sdk" \
        ANDROID_AVD_HOME="$ANDROID_AVD_HOME" ANDROID_USER_HOME="$ANDROID_USER_HOME" \
        "$@"
}
adbq() { guest "$sdk/platform-tools/adb" -s "$serial" "$@"; }
cleanup() {
    local p
    if [[ "$owns_ns" == true ]]; then
        timeout 6s sudo ip netns exec "$namespace" sudo -u "$owner" "$sdk/platform-tools/adb" -s "$serial" emu kill >/dev/null 2>&1 || :
        while read -r p; do
            [[ "$p" =~ ^[0-9]+$ ]] && sudo kill -TERM "$p" >/dev/null 2>&1 || :
        done < <(sudo ip netns pids "$namespace" 2>/dev/null)
        sudo ip netns del "$namespace" >/dev/null 2>&1 || :
    fi
    for p in "${bridge_pids[@]}"; do sudo kill -TERM "$p" >/dev/null 2>&1 || :; done
    docker rm -f "$slug" >/dev/null 2>&1 || :
    docker volume rm "$volume" >/dev/null 2>&1 || :
    rm -rf -- "$scratch"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

fetch() {
    curl --proto '=https' --proto-redir '=https' --fail --silent --show-error --location \
        --retry 2 --max-time 90 --output "$scratch/app.apk" "$apk_url"
    printf '%s  %s\n' "$apk_sha" "$scratch/app.apk" | sha256sum --check --status
    "$sdk/build-tools/35.0.0/apksigner" verify "$scratch/app.apk" >/dev/null 2>&1
    info="$("$sdk/build-tools/35.0.0/aapt" dump badging "$scratch/app.apk")"
    grep -Fq "package: name='$app_id'" <<<"$info"
    grep -Fq "launchable-activity: name='$apk_activity'" <<<"$info"
    grep -Eq "^native-code:.*'x86_64'" <<<"$info"
    printf 'PASS: immutable APK checksum, signature, package, launcher and x86_64 (%s bytes; SHA-256 %s)\n' "$(stat -c %s "$scratch/app.apk")" "$apk_sha"
    echo 'SCOPE: Android UI against the pinned published 1.x-compatible service; not exact 2.0 service acceptance.'
}
fetch

# No default route exists in either the emulator host namespace or service container.
# One Unix socket explicitly connects the two loopback listeners.
sudo ip netns add "$namespace"
owns_ns=true
sudo ip -n "$namespace" link set lo up
if [[ "$(sudo ip -n "$namespace" -o link show | awk -F': ' '{print $2}')" != lo ]] ||
   [[ -n "$(sudo ip -n "$namespace" route show default)" ]] ||
   [[ -n "$(sudo ip -n "$namespace" -6 route show default)" ]]; then
    echo 'FAIL: Android lab has an unexpected route/interface' >&2
    exit 1
fi

python3 - "$scratch" <<'PY'
from pathlib import Path
import secrets
import sys
scratch = Path(sys.argv[1])
accounts = ['public-qa-alpha', 'public-qa-beta']
passwords = [secrets.token_hex(24) for _ in accounts]
env = {
    'ASPNETCORE_URLS': 'http://127.0.0.1:5033',
    'Kestrel__Endpoints__http__Url': 'http://127.0.0.1:5033',
    'AppSettings__ApiKeyAuth__Enabled': 'true',
    'AppSettings__ApiKeyAuth__ValidationUrl': '',
    'AppSettings__Database__Provider': 'sqlite',
    'AppSettings__ObjectStorage__Enabled': 'false',
    'AppSettings__NativeNotification__Enabled': 'false',
    'AppSettings__NativeNotification__Apns__Enabled': 'false',
    'AppSettings__PlanEnforcement__Enabled': 'false',
    'Logging__LogLevel__Default': 'Warning',
}
for i, (name, password) in enumerate(zip(accounts, passwords)):
    prefix = f'AppSettings__Users__{i}__'
    env.update({prefix + 'UserId': name, prefix + 'UserName': name, prefix + 'Password': password})
(scratch / 'server.env').write_text(''.join(f'{k}={v}\n' for k, v in env.items()))
(scratch / 'passwords').write_text('\n'.join(passwords))
PY

docker pull --quiet --platform linux/amd64 "$server_image"
docker volume create --label easylink.public-qa=true "$volume" >/dev/null
docker run --detach --name "$slug" --label easylink.public-qa=true --platform linux/amd64 \
    --pull never --network none --cap-drop ALL --security-opt no-new-privileges \
    --pids-limit 256 --memory 1g --log-driver none --env-file "$scratch/server.env" \
    --mount "type=volume,src=$volume,dst=/app/data" "$server_image" >/dev/null
service_pid="$(docker inspect --format '{{.State.Pid}}' "$slug")"
[[ "$service_pid" =~ ^[1-9][0-9]*$ ]]
sudo nsenter --target "$service_pid" --net -- runuser -u "$owner" -- \
    socat "UNIX-LISTEN:$socket,mode=0600,fork" TCP4:127.0.0.1:5033 \
    >"$scratch/service-bridge.log" 2>&1 &
bridge_pids+=("$!")
for ((i=0;i<50;i++)); do [[ ! -S "$socket" ]] || break; sleep 0.1; done
if [[ ! -S "$socket" ]]; then echo 'FAIL: isolated service socket did not start' >&2; exit 1; fi
guest socat TCP4-LISTEN:5033,bind=127.0.0.1,reuseaddr,fork "UNIX-CONNECT:$socket" \
    >"$scratch/guest-bridge.log" 2>&1 &
bridge_pids+=("$!")
echo 'PASS: service has no published ports; Android lab has loopback only'

avdmanager="$sdk/cmdline-tools/latest/bin/avdmanager"
printf 'no\n' | guest "$avdmanager" create avd --name public-easylink --package 'system-images;android-35;default;x86_64' \
    >"$scratch/avd.log" 2>&1 || { echo 'FAIL: cannot create disposable AVD' >&2; exit 1; }
guest "$sdk/emulator/emulator" -avd public-easylink -port 5554 -accel on -no-window -no-audio -no-boot-anim \
    -no-snapshot -wipe-data -gpu swiftshader >"$scratch/emulator.log" 2>&1 &
emu_pid=$!
booted=false
for ((i=0;i<80;i++)); do
    if ! kill -0 "$emu_pid" >/dev/null 2>&1; then
        echo 'FAIL: Android emulator exited before boot' >&2
        # Only public emulator setup failures; no app or credential output.
        grep -Ei 'error|panic|permission|not found' "$scratch/emulator.log" | head -n 8 || true
        exit 1
    fi
    boot="$(timeout 5s sudo ip netns exec "$namespace" sudo -u "$owner" \
        "$sdk/platform-tools/adb" -s "$serial" shell getprop sys.boot_completed 2>/dev/null || true)"
    if [[ "$boot" == 1 ]]; then booted=true; break; fi
    sleep 2
done
if [[ "$booted" != true ]] || [[ "$(adbq shell getprop ro.kernel.qemu)" != 1 ]]; then
    echo 'FAIL: Android AOSP emulator did not complete boot' >&2
    exit 1
fi
echo 'PASS: clean KVM AOSP 35 emulator booted'
adbq shell wm size 1080x2340 >/dev/null
adbq shell wm density 360 >/dev/null
adbq shell input keyevent 82 >/dev/null
adbq reverse tcp:5033 tcp:5033 >/dev/null
if adbq shell pm path "$app_id" | grep -q '^package:'; then
    echo 'FAIL: package exists before installation on the clean emulator' >&2
    exit 1
fi
adbq shell input keyevent 3 >/dev/null
guest python3 -B -m qa.android_public_e2e.probe "$sdk/platform-tools/adb" "$serial" --before-install
if ! adbq install "$scratch/app.apk" >"$scratch/install.log" 2>&1 || ! grep -Fxq Success "$scratch/install.log"; then
    echo 'FAIL: published APK did not install' >&2
    exit 1
fi
if ! adbq shell am start -W -n "$app_id/$apk_activity" >"$scratch/launch.log" 2>&1 ||
   ! grep -Fxq 'Status: ok' "$scratch/launch.log"; then
    echo 'FAIL: published client did not launch' >&2
    exit 1
fi
guest python3 -B -m qa.android_public_e2e.probe "$sdk/platform-tools/adb" "$serial" "$scratch/passwords"
