"""Independent real Windows clipboard round-trip for the published x64 app."""
from __future__ import annotations

import base64, contextlib, json, os, re, secrets, subprocess, sys, time
from pathlib import Path
from qa.macos_public_e2e import probe as common
from qa.service_probe import ACCOUNTS, CLIPBOARD, Failure, Probe, basic, check


def clipboard(text: str | None = None) -> str:
    script = "$ErrorActionPreference='Stop'; Add-Type -AssemblyName System.Windows.Forms; "
    if text is None:
        script += ("$t=[Windows.Forms.Clipboard]::GetText([Windows.Forms.TextDataFormat]::UnicodeText); "
                   "[Console]::Write([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($t)))")
    elif not text:
        script += "[Windows.Forms.Clipboard]::Clear()"
    else:
        payload = base64.b64encode(text.encode()).decode()
        script += ("$t=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('" + payload + "')); "
                   "[Windows.Forms.Clipboard]::SetText($t,[Windows.Forms.TextDataFormat]::UnicodeText)")
    encoded = base64.b64encode(script.encode("utf-16-le")).decode()
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-STA", "-EncodedCommand", encoded],
                            capture_output=True, check=False, timeout=12)
    check(result.returncode == 0, "clipboard station", "native Unicode clipboard access failed")
    return base64.b64decode(result.stdout.strip(), validate=True).decode()


@contextlib.contextmanager
def product(root: Path, kind: str, command: list[str], settings: dict[str, str]):
    allowed = {"systemroot", "windir", "temp", "tmp", "localappdata", "appdata", "userprofile", "username",
               "userdomain", "homedrive", "homepath", "programdata", "programfiles", "programfiles(x86)",
               "programw6432", "computername", "comspec", "path", "pathext"}
    env = {key: val for key, val in os.environ.items() if key.lower() in allowed}
    env.update(DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_SYSTEM_NET_DISABLEIPV6="1", **settings)
    with (root / (kind + ".log")).open("wb") as log:
        location = root / "data" if kind == "server" else Path(command[0]).parent
        p = subprocess.Popen(command, cwd=location, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env)
        try:
            yield p
        finally:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(timeout=5)


def e2e(root: Path, dotnet: str, client: str) -> None:
    first = "Windows native test " + secrets.token_hex(9)
    clipboard(first)
    check(clipboard() == first, "clipboard station", "hosted runner did not retain the native test value")
    print("PASS: native Windows Unicode clipboard works in the runner desktop session", flush=True)
    (root / "data").mkdir()
    (root / "client").mkdir()
    (root / "data/appsettings.json").write_text(json.dumps({
        "Kestrel": {"Endpoints": {"http": {"Url": common.ORIGIN}}},
        "AppSettings": {"Database": {"Provider": "sqlite", "SqlitePath": str(root / "data/local.db")},
                        "ObjectStorage": {"Enabled": False}, "NativeNotification": {"Enabled": False},
                        "ApiKeyAuth": {"Enabled": True}},
    }), encoding="utf-8")
    passwords = tuple(secrets.token_hex(24) for _ in ACCOUNTS)
    admins = tuple(basic(user, password) for user, password in zip(ACCOUNTS, passwords, strict=True))
    probe = Probe()
    command = [dotnet, str(root / "server/EasyLink.Server.dll"), "--contentRoot", str(root / "data")]
    with product(root, "server", command, common.server_environment(passwords)) as service:
        for _ in range(30):
            check(service.poll() is None, "startup", f"service exited with {service.returncode}")
            try:
                probe.ready(admins[0], 1.2)
                break
            except Failure:
                continue
        else:
            raise Failure("startup", "published service did not become ready")
        active, control = (probe.issue(admin, "public Windows QA") for admin in admins)
        check(active != control, "account", "expected distinct disposable keys")
        other = "Control account " + secrets.token_hex(12)
        probe.put_text(control, other)
        probe.put_text(active, "Initial server text " + secrets.token_hex(10))
        print("PASS: published service assemblies on IPv4 loopback with two disposable accounts", flush=True)
        identity = probe.object("resolve synthetic account", "GET", "/api/account/usage", auth=active)
        common.configure(root / "client", active, identity)
        with product(root, "desktop", [client], {"EASYLINK_APPDATA_DIR": str(root / "client")}) as desktop:
            time.sleep(15)
            check(desktop.poll() is None, "application launch", f"desktop exited with {desktop.returncode}")
            inbound = "Windows download · 剪贴板 · " + secrets.token_hex(12)
            outbound = "Windows upload · 双向同步 · " + secrets.token_hex(12)
            check(clipboard() not in (inbound, outbound, other), "setup", "unexpected initial fixture")
            probe.put_text(active, inbound)
            deadline = time.monotonic() + 50
            while True:
                check(desktop.poll() is None, "download", "desktop exited before clipboard arrived")
                actual = clipboard()
                check(actual != other, "download", "other account fixture appeared in client")
                if actual == inbound:
                    break
                check(time.monotonic() < deadline, "download", "service text never reached Windows system clipboard")
                time.sleep(1)
            probe.read_text(control, other, "control after Windows download")
            print("PASS: published service to released Windows app to native clipboard; exact fresh UTF-8 text", flush=True)
            probe.read_text(active, inbound, "before Windows upload")
            clipboard(outbound)
            check(clipboard() == outbound, "upload", "native clipboard did not hold outbound fixture")
            deadline = time.monotonic() + 50
            while True:
                check(desktop.poll() is None, "upload", "desktop exited before independent readback")
                state = probe.object("Windows upload", "GET", CLIPBOARD, auth=active)
                if state.get("type") == "Text" and state.get("text") == outbound:
                    break
                check(time.monotonic() < deadline, "upload", "native clipboard text never reached service")
                time.sleep(0.7)
            probe.read_text(control, other, "control after Windows upload")
            print("PASS: native Windows clipboard to released app to service; exact independent GET; control unchanged", flush=True)


if __name__ == "__main__":
    if (len(sys.argv) != 4 or sys.platform != "win32" or os.getenv("GITHUB_ACTIONS") != "true"
            or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted"):
        sys.exit("BLOCKED: only run on disposable GitHub-hosted Windows")
    root = Path(sys.argv[1]).resolve()
    try:
        e2e(root, sys.argv[2], sys.argv[3])
    except Failure as exc:
        print(f"FAIL: {exc.phase}: {exc.reason}", flush=True)
        common.diagnostics(root)
        sys.exit(1)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print("FAIL: Windows harness:", type(exc).__name__, flush=True)
        common.diagnostics(root)
        sys.exit(1)
    finally:
        with contextlib.suppress(Exception):
            clipboard("")
