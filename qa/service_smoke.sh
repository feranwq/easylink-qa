#!/usr/bin/env bash
# Only published image digests and generated test fixtures. No host port or egress for test processes.
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")"

server_image='docker.io/wqferan/easylink-server@sha256:969e4acd71c1d0c0a04a76db5eb9d8ed59b1cf1f431c6ed1a38f69373dca3d34'
python_image='docker.io/library/python@sha256:1475c4f5b6bcb7d35e57661d6f5d7429ec4041275633c15f2b49350ac898276d'
scratch="$(mktemp -d)"
slug="easylink-public-qa-$(basename "$scratch" | tr -cd '[:alnum:]')"
volume="$slug-data"
probe="$slug-probe"

cleanup() {
    docker rm -f "$probe" "$slug" >/dev/null 2>&1 || :
    docker volume rm "$volume" >/dev/null 2>&1 || :
    rm -rf -- "$scratch"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Place only random, one-run credentials in the two env files. Never print their contents.
python3 - "$scratch" <<'PY'
from pathlib import Path
import secrets
import sys

output = Path(sys.argv[1])
users = ("public-qa-alpha", "public-qa-beta")
passwords = tuple(secrets.token_hex(24) for _ in users)
config = {
    "AppSettings__ApiKeyAuth__Enabled": "true",
    "AppSettings__ApiKeyAuth__ValidationUrl": "",
    "AppSettings__Database__Provider": "sqlite",
    "AppSettings__ObjectStorage__Enabled": "false",
    "AppSettings__NativeNotification__Enabled": "false",
    "AppSettings__NativeNotification__Apns__Enabled": "false",
    "AppSettings__PlanEnforcement__Enabled": "false",
    "ASPNETCORE_URLS": "http://127.0.0.1:5033",
    "Kestrel__Endpoints__http__Url": "http://127.0.0.1:5033",
    "Logging__LogLevel__Default": "Warning",
}
for i, (user, password) in enumerate(zip(users, passwords)):
    config.update({
        f"AppSettings__Users__{i}__UserId": user,
        f"AppSettings__Users__{i}__UserName": user,
        f"AppSettings__Users__{i}__Password": password,
    })

def save(file, values):
    (output / file).write_text("".join(f"{key}={val}\n" for key, val in values.items()))

save("server.env", config)
save("probe.env", dict(zip(("PUBLIC_QA_PASSWORD_ALPHA", "PUBLIC_QA_PASSWORD_BETA"), passwords)))
PY

if ! docker info >/dev/null 2>&1; then
    echo "FAIL: Docker is not available on this runner" >&2
    exit 1
fi
echo 'Pulling pinned public Linux/amd64 images.'
docker pull --quiet --platform linux/amd64 "$server_image"
docker pull --quiet --platform linux/amd64 "$python_image"
docker volume create --label easylink.public-qa=true "$volume" >/dev/null
docker run --detach --name "$slug" --label easylink.public-qa=true --platform linux/amd64 \
    --pull never --network none --cap-drop ALL --security-opt no-new-privileges \
    --pids-limit 256 --memory 1g --log-driver none \
    --env-file "$scratch/server.env" \
    --mount "type=volume,src=$volume,dst=/app/data" \
    "$server_image" >/dev/null

run_probe() {
    # A sidecar shares only the server's isolated loopback, not its volume.
    timeout 150s docker run --rm --name "$probe" --platform linux/amd64 --pull never \
        --network "container:$slug" --cap-drop ALL --security-opt no-new-privileges \
        --read-only --pids-limit 64 --memory 192m --env-file "$scratch/probe.env" \
        --mount "type=bind,src=$PWD/service_probe.py,dst=/qa/probe.py,readonly" \
        "$python_image" python3 -I -B /qa/probe.py "$1"
}

run_probe initial
docker restart --time 15 "$slug" >/dev/null
run_probe after-restart

