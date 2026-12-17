"""Real desktop auto-sync, observed independently at the two ends of the wire."""
from __future__ import annotations

import contextlib
import json
import os
import plistlib
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

from qa.service_probe import ACCOUNTS, CLIPBOARD, Failure, Probe, basic, check

ORIGIN = "http://127.0.0.1:5033"


def pasteboard(text: str | None = None) -> str:
    action = "pbpaste" if text is None else "pbcopy"
    result = subprocess.run(["/usr/bin/" + action], input=None if text is None else text.encode(),
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=6, check=True)
    return result.stdout.decode()


def server_environment(passwords: tuple[str, ...]) -> dict[str, str]:
    env = {
        "DOTNET_ReadyToRun": "0",
        "ASPNETCORE_URLS": ORIGIN,
        "Kestrel__Endpoints__http__Url": ORIGIN,
        "AppSettings__Database__Provider": "sqlite",
        "AppSettings__ApiKeyAuth__Enabled": "true",
        "AppSettings__ApiKeyAuth__ValidationUrl": "",
        "AppSettings__PlanEnforcement__Enabled": "false",
        "AppSettings__ObjectStorage__Enabled": "false",
        "AppSettings__NativeNotification__Enabled": "false",
        "AppSettings__NativeNotification__Apns__Enabled": "false",
        "Logging__LogLevel__Default": "Warning",
        "Logging__LogLevel__Microsoft.AspNetCore.Hosting.Diagnostics": "Information",
    }
    for n, (user, password) in enumerate(zip(ACCOUNTS, passwords)):
        for key, value in (("UserId", user), ("UserName", user), ("Password", password)):
            env[f"AppSettings__Users__{n}__{key}"] = value
    return env


def configure(directory: Path, bearer: str, identity: dict) -> None:
    # Only the disposable runner gets the public desktop application's user
    # settings. Auto-sync is intentional: no debug hooks or test-control API.
    user = identity.get("userId")
    check(user == ACCOUNTS[0], "account", "unexpected identity from the local usage endpoint")
    channel = identity.get("channelId") or ""
    settings = {
        "Program": {"CheckUpdateOnStartUp": False, "AutoDownloadUpdate": False,
                    "HideWindowOnStartup": True, "Language": "en"},
        "Account": {"AccountId": "1", "AccountType": "SyncClipboard",
                    "ScopeServerOrigin": ORIGIN, "ScopeUserId": user, "ScopeChannelId": channel},
        "SavedAccounts": {"SyncClipboard": {"1": {
            "RemoteURL": ORIGIN, "ApiKey": bearer.removeprefix("Bearer "), "Name": "QA",
            "ResolvedUserId": user, "ResolvedChannelId": channel,
        }}},
        "SyncService": {"SyncSwitchOn": True, "PushSwitchOn": True, "PullSwitchOn": True,
                        "EnableUploadText": True, "IntervalTime": 2, "NotifyOnDownloaded": False},
        "History": {"EnableHistory": True, "EnableSyncHistory": False},
    }
    (directory / "SyncClipboard.json").write_text(json.dumps(settings))


@contextlib.contextmanager
def product(root: Path, kind: str, command, extra):
    env = {key: os.environ[key] for key in ("HOME", "TMPDIR", "USER", "LOGNAME", "LANG", "LC_ALL")
           if key in os.environ}
    env.update(PATH="/usr/bin:/bin:/usr/sbin:/sbin", DOTNET_CLI_TELEMETRY_OPTOUT="1",
               **extra)
    with (root / (kind + ".log")).open("wb") as log:
        process = subprocess.Popen(["/usr/bin/sandbox-exec", "-f", str(root / "local.sb"), *command],
                                   env=env, cwd=root / "data" if kind == "server" else root, stdout=log, stderr=subprocess.STDOUT,
                                   stdin=subprocess.DEVNULL)
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def desktop_binary(root: Path) -> Path:
    contents = root / "EasyLink.app" / "Contents"
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    name = info["CFBundleExecutable"]
    check(Path(name).name == name and name not in (".", ".."), "macOS bundle", "invalid executable")
    return contents / "MacOS" / name


def ensure_running(app, service):
    for kind, process in (("desktop", app), ("service", service)):
        code = process.poll()
        check(code is None, kind, f"process exited with status {code}")


def check_directions(probe: Probe, alpha: str, beta: str, control: str, app, service):
    inbound = "Mac download · 剪贴板 · " + secrets.token_hex(12)
    outbound = "Mac upload · 双向同步 · " + secrets.token_hex(12)
    check(pasteboard() not in (inbound, outbound, control), "pasteboard", "unexpected initial contents")
    probe.put_text(alpha, inbound)
    deadline = time.monotonic() + 40
    while True:
        ensure_running(app, service)
        actual = pasteboard()
        check(actual != control, "download", "desktop received another account's clipboard")
        if actual == inbound:
            break
        check(time.monotonic() < deadline, "download", "server text never reached the system pasteboard")
        time.sleep(0.8)
    probe.read_text(beta, control, "control scope after desktop download")
    print("PASS: isolated server to signed macOS app to pbpaste; exact fresh UTF-8 text", flush=True)

    # This random marker has never been PUT by the harness. Only pbcopy writes
    # it; an independent HTTP GET must find it under the correct account.
    probe.read_text(alpha, inbound, "before desktop upload")
    pasteboard(outbound)
    check(pasteboard() == outbound, "upload", "pbcopy did not set the expected text")
    deadline = time.monotonic() + 50
    while True:
        ensure_running(app, service)
        remote = probe.object("desktop upload", "GET", CLIPBOARD, auth=alpha)
        if remote.get("type") == "Text" and remote.get("text") == outbound:
            break
        check(time.monotonic() < deadline, "upload", "pasteboard text never reached the service")
        time.sleep(0.8)
    probe.read_text(beta, control, "control scope after desktop upload")
    ensure_running(app, service)
    print("PASS: pbcopy to signed macOS app to isolated service; exact independent GET; control account unchanged",
          flush=True)


def run(root: Path) -> None:
    passwords = tuple(secrets.token_hex(24) for _ in ACCOUNTS)
    admins = tuple(basic(user, password) for user, password in zip(ACCOUNTS, passwords))
    probe = Probe()
    command = [str(root / "dotnet/dotnet"), str(root / "server/EasyLink.Server.dll"),
               "--contentRoot", str(root / "data")]
    # Do not inherit any container-specific data path or default bootstrap user.
    (root / "data/appsettings.json").write_text(json.dumps({
        "Kestrel": {"Endpoints": {"http": {"Url": ORIGIN}}},
        "AppSettings": {
            "Database": {"Provider": "sqlite", "SqlitePath": str(root / "data/local.db")},
            "ObjectStorage": {"Enabled": False}, "NativeNotification": {"Enabled": False},
            "ApiKeyAuth": {"Enabled": True},
        },
    }))
    with product(root, "server", command, server_environment(passwords)) as service:
        for _ in range(30):
            check(service.poll() is None, "startup", f"server exited with {service.returncode}")
            try:
                probe.ready(admins[0], 0.7)
                break
            except Failure:
                continue
        else:
            raise Failure("startup", "server never became ready")
        alpha, beta = (probe.issue(admin, "public macOS QA") for admin in admins)
        check(alpha != beta, "setup", "duplicate account keys")
        control = "Control " + secrets.token_hex(12)
        probe.put_text(beta, control)
        probe.put_text(alpha, "Starting " + secrets.token_hex(10))
        print("PASS: published server running on loopback with two distinct disposable accounts", flush=True)
        test = subprocess.run(["/usr/bin/sandbox-exec", "-f", str(root / "local.sb"), "/usr/bin/nc",
                               "-z", "-w", "3", "127.0.0.1", "5033"], capture_output=True, timeout=8)
        check(test.returncode == 0, "network", "the restricted profile could not reach loopback")
        identity = probe.object("resolve synthetic account", "GET", "/api/account/usage", auth=alpha)
        configure(root / "client", alpha, identity)
        initial = "Initial synthetic clipboard " + secrets.token_hex(10)
        pasteboard(initial)
        check(pasteboard() == initial, "pasteboard", "hosted pasteboard did not retain the initial test marker")
        with product(root, "desktop", [str(desktop_binary(root))],
                     {"EASYLINK_APPDATA_DIR": str(root / "client"),
                      # Keep .NET's dual-mode sockets on the same IPv4 loopback
                      # path as Kestrel and the sandbox preflight, not ::ffff:.
                      "DOTNET_SYSTEM_NET_DISABLEIPV6": "1"}) as app:
            # Allow the desktop to finish first-launch database setup before
            # injecting a fresh value; the client ignores stale startup state.
            time.sleep(15)
            ensure_running(app, service)
            print("PASS: launched the verified EasyLink.app executable in an isolated profile", flush=True)
            check_directions(probe, alpha, beta, control, app, service)


def client_diagnostics(root: Path) -> None:
    # Only fixed state labels and counts are logged. Investigate launch vs.
    # authentication vs. notification delivery without disclosing the fixtures.
    path = root / "client/SyncClipboard.json"
    try:
        settings = json.loads(path.read_text(encoding="utf-8-sig"))
        flags = settings.get("SyncService") or {}
        print("INFO: desktop sync flags (master, pull, push):",
              [flags.get(name) is True for name in ("SyncSwitchOn", "PullSwitchOn", "PushSwitchOn")])
        user = (settings.get("SavedAccounts") or {}).get("SyncClipboard", {}).get("1", {})
        print("INFO: disposable account settings (loopback, key, resolved identity):",
              user.get("RemoteURL", "").rstrip("/") == ORIGIN,
              bool(user.get("ApiKey")), bool(user.get("ResolvedUserId")))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        print("INFO: application configuration not available")
    logs = [f for f in (root / "client/log").rglob("*") if f.is_file() and not f.is_symlink()]
    print("INFO: app profile opened:", (root / "client/data").is_dir(), "log count:", len(logs))
    for path in logs[:3]:
        data = path.read_bytes()[:500000].lower()
        categories = ("invalid", "http", "401", "403", "404", "500", "authorization", "signalr", "timeout",
                      "socket", "connected", "disconnect", "localhost", "127.0.0.1", "denied", "clipboard",
                      "download", "upload", "sync", "auth", "identity", "exception", "fail", "permission",
                      "error", "unsupported", "empty", "cancelled", "unavailable", "network", "expired",
                      "connection refused", "operation not permitted", "unauthorized", "disabled", "not found",
                      "permission denied", "address family", "socketexception", "network is unreachable", "ipv6",
                      "language", "command arg", "account", "start", "running", "stop", "config", "version",
                      "appcore", "user", "macos", "mac os", "net", "proxy", "ready", "proxy", "certificate",
                      "settings", "hotkey", "history", "service", "startup", "notification", "warning", "ui ",
                      "server", "desktop", "connection", "failed", "unhandled", "resolve", "avalonia", "appkit")
        print("INFO: application log size and line count:", len(data), len(data.splitlines()))
        print("INFO: app diagnostic categories:", ", ".join(s for s in categories if s.encode() in data) or "none")


def diagnostics(root: Path) -> None:
    client_diagnostics(root)
    # Only fixed categories are ever exported, never raw product logs, window
    # titles, API keys, pasteboard data, screenshots or exception messages.
    for label, path in [("server", root / "server.log"), ("desktop", root / "desktop.log")]:
        if path.is_file():
            raw = path.read_bytes()[:500000]
            data = raw.lower()
            if label == "server":
                for endpoint in ("syncclipboard.json", "/api/account/usage", "negotiate", "/api/version"):
                    for verb in ("get", "post", "put"):
                        count = sum(1 for line in data.splitlines() if b"request starting" in line
                                    and endpoint.encode() in line and (" " + verb + " ").encode() in line)
                        if count:
                            print("INFO: observed", count, verb, endpoint)
            # Types only, not error messages: a hard startup crash may precede
            # the HTTP endpoint. Match standard managed exception identifiers.
            classes = set(re.findall(rb"\bSystem\.(?:[A-Za-z]+\.)*([A-Za-z]{3,48}Exception)\b", raw))
            print("INFO:", label, "managed error types:", ", ".join(sorted(t.decode() for t in classes)) or "none")
            for library in ("easylink.server.core", "easylink.server", "easylink.shared", "libe_sqlite3"):
                if library.encode() in data:
                    print("INFO:", label, "recognized assembly:", library)
            tags = ("dllnotfound", "sqlite", "unauthorized", "connection refused", "operation not permitted",
                    "access denied", "coreclr", "unhandled exception", "bind", "sandbox-exec", "permission",
                    "file not found", "badimageformat", "timeout", "icu", "not supported", "apphost",
                    "could not load", "not found", "no such file", "format", "tcp", "socket", "unable to load",
                    "provider", "kestrel", "platform", "crypto", "permission", "http", "dotnet", "configuration",
                    "runtime", "json", "path", "arm64", "segment", "memory", "libhost", "ssl", "address", "database",
                    "system.net", "microsoft.entityframeworkcore", "lifetime", "keychain", "file system")
            print("INFO:", label, "log categories:", ", ".join(s for s in tags if s.encode() in data) or "none")


if __name__ == "__main__":
    if (len(sys.argv) != 2 or sys.platform != "darwin" or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted"
            or os.getenv("GITHUB_ACTIONS") != "true"):
        sys.exit("BLOCKED: only run on a disposable GitHub-hosted macOS machine")
    folder = Path(sys.argv[1]).resolve()
    try:
        run(folder)
    except Failure as exc:
        print(f"FAIL: {exc.phase}: {exc.reason}", flush=True)
        diagnostics(folder)
        sys.exit(1)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print("FAIL: macOS test harness:", type(exc).__name__, flush=True)
        diagnostics(folder)
        sys.exit(1)
    finally:
        with contextlib.suppress(Exception):
            pasteboard("")
