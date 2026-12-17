"""Drive the released Android app's real clipboard and attachment UI; print only fixed evidence."""
from __future__ import annotations

import re
import json
import secrets
import subprocess
import sys
import time
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from qa.service_probe import ACCOUNTS, CLIPBOARD, Failure as ServerFailure, Probe, basic, sha256


APP = "cn.ppps.forwarder.easylink"
DUMP = "/data/local/tmp/public-easylink-qa.xml"
API_URL = "http://127.0.0.1:5033"
BOUNDS = re.compile(r"^\[(\d+),(\d+)\]\[(\d+),(\d+)\]$")
SAFE_ID = re.compile(r"^[A-Za-z0-9_.]+:id/[A-Za-z0-9_]+$")
SAFE_INPUT = re.compile(r"^[A-Za-z0-9_./:-]+$")
SAFE_LABELS = {
    "Agree", "同意", "Confirm", "确认", "Continue", "继续", "我知道了", "OK", "确定",
    "EasyLink", "Add API Key", "添加 API Key", "API Key Alias", "Server Address",
    "Download Clipboard", "下载剪贴板", "Clipboard Preview", "剪贴板预览", "Settings",
    "Dismiss", "Not now", "Cancel", "取消", "Don't allow", "Use this API Key",
    "Notification access", "Allow notification access", "Allow restricted settings", "App info",
    "Display over other apps", "Allow display over other apps", "Skip", "跳过", "No thanks", "以后再说",
}


class TestFailure(Exception):
    pass


class Device:
    def __init__(self, adb: str, serial: str):
        self.command = (adb, "-s", serial)
        self.nodes: list[ET.Element] = []

    def call(self, *parts: str, timeout: int = 16) -> bytes:
        try:
            result = subprocess.run((*self.command, *parts), stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired):
            raise TestFailure("ADB command interrupted or timed out") from None
        if result.returncode:
            raise TestFailure("ADB command failed")
        return result.stdout

    def shell(self, *parts: str) -> None:
        self.call("shell", *parts)

    def refresh(self) -> list[ET.Element]:
        try:
            result = self.call("shell", "uiautomator", "dump", DUMP, timeout=14)
            if b"ERROR" in result:
                return []
            xml = self.call("exec-out", "cat", DUMP)
            nodes = list(ET.fromstring(xml).iter("node"))
        except (ET.ParseError, TestFailure):
            return []
        if nodes:
            self.nodes = nodes
        return nodes

    @staticmethod
    def named(nodes, ids=(), labels=()):
        for node in nodes:
            attr = node.attrib
            resource = attr.get("resource-id", "")
            label = attr.get("text", "")
            description = attr.get("content-desc", "")
            if (resource.rsplit("/", 1)[-1] in ids or label in labels or description in labels) and BOUNDS.fullmatch(attr.get("bounds", "")):
                if attr.get("enabled") != "false":
                    yield node

    def tap(self, node: ET.Element) -> None:
        match = BOUNDS.fullmatch(node.attrib.get("bounds", ""))
        if match is None:
            raise TestFailure("The selected UI control has no screen bounds")
        x1, y1, x2, y2 = map(int, match.groups())
        if x1 >= x2 or y1 >= y2:
            raise TestFailure("The selected UI control is off screen")
        self.shell("input", "tap", str((x1+x2)//2), str((y1+y2)//2))
        time.sleep(0.5)

    def ui(self, ids=(), labels=(), *, timeout=20, scroll=False, clean_launch=False):
        cutoff = time.monotonic() + timeout
        attempts = 0
        settings_backs = 0
        while time.monotonic() < cutoff:
            nodes = self.refresh()
            match = next(self.named(nodes, ids, labels), None)
            if match is not None:
                return match
            if clean_launch and nodes:
                waiting = next(self.named(nodes, ids=("aerr_wait",)), None)
                if waiting is not None:
                    # Never dismiss or retry through a real product ANR. Only
                    # recognized Android system components can be asked to wait.
                    title = next((n.attrib.get("text", "").casefold() for n in nodes
                                  if n.attrib.get("resource-id") == "android:id/alertTitle"), "")
                    if "easylink" in title or not any(label in title for label in
                                                     ("system ui", "android system", "launcher", "system process",
                                                      "process system", "系统界面", "系统进程")):
                        raise TestFailure("Unrecognized or product ANR blocked the app")
                    if attempts >= 2:
                        raise TestFailure("Repeated Android system ANR during launch")
                    self.tap(waiting)
                    attempts += 1
                    print("INFO: waited for busy AOSP system component, not the app", flush=True)
                    time.sleep(2)
                    continue
                packages = {n.attrib.get("package", "") for n in nodes}
                if "com.android.settings" in packages and APP not in packages and settings_backs < 4:
                    # The clipboard test does not need SMS, overlay, notification listener, or battery privileges.
                    self.shell("input", "keyevent", "4")
                    settings_backs += 1
                    print("INFO: returned from Android Settings without changing permissions", flush=True)
                    time.sleep(0.8)
                    continue
                notice = next(self.named(nodes,
                    ("permission_deny_button", "permission_deny_and_dont_ask_again_button"),
                    ("Agree", "同意", "Not now", "Don't allow", "Skip", "跳过", "No thanks", "以后再说")), None)
                if notice is not None:
                    self.tap(notice)
                    continue
                app_nodes = [n for n in nodes if n.attrib.get("package") == APP]
                entry = next(self.named(app_nodes, labels=("EasyLink",)), None)
                if entry is not None and not any(n.attrib.get("resource-id","").endswith("/tv_easylink_header") for n in nodes):
                    self.tap(entry)
                    continue
            if scroll and nodes and attempts < 4:
                self.shell("input", "swipe", "600", "1720", "600", "720", "500")
                attempts += 1
            time.sleep(0.4)
        raise TestFailure("Expected UI control was not visible")

    def fill(self, ident: str, value: str, *, fill_scroll: bool = False) -> None:
        if SAFE_INPUT.fullmatch(value) is None:
            raise TestFailure("Synthetic field value is not safe for Android input")
        control = self.ui(ids=(ident,), timeout=12, scroll=fill_scroll)
        self.tap(control)
        self.shell("input", "keycombination", "113", "29")
        self.shell("input", "keyevent", "67")
        self.shell("input", "text", value)

    def hide_ime(self) -> None:
        report = self.call("shell", "dumpsys", "input_method")
        if b"mInputShown=true" in report or b"mShowRequested=true" in report:
            self.shell("input", "keyevent", "4")

    def safe_snapshot(self) -> None:
        # Resource identifiers and a fixed public label whitelist only: no EditText
        # contents, URLs, clipboard fixture, device IDs, screenshots or logcat.
        nodes = self.refresh() or self.nodes
        ids = sorted({n.attrib.get("resource-id", "") for n in nodes
                      if SAFE_ID.fullmatch(n.attrib.get("resource-id", ""))})
        labels = sorted({n.attrib.get("text", "") for n in nodes if n.attrib.get("text", "") in SAFE_LABELS})
        print("CONTROL IDS:", ", ".join(ids[:60]), flush=True)
        print("PUBLIC UI LABELS:", ", ".join(labels), flush=True)


def copy_synthetic_text(device: Device) -> str:
    # AOSP's stock editor provides copy + paste without a helper APK, root
    # clipboard service or permission changes. Never select an API-key field.
    marker = "AndroidQA" + secrets.token_hex(8)
    device.fill("et_alias", marker)
    device.shell("input", "keycombination", "113", "29")  # Ctrl+A
    device.shell("input", "keyevent", "278")  # KEYCODE_COPY
    time.sleep(0.4)
    device.shell("input", "keycombination", "113", "29")
    device.shell("input", "keyevent", "67")
    device.shell("input", "keyevent", "279")  # KEYCODE_PASTE
    pasted = device.ui(ids=("et_alias",), timeout=10)
    if pasted.attrib.get("text") != marker:
        raise TestFailure("Synthetic clipboard marker was not pasted back by the stock editor")
    # Remove the marker from the submitted form. Only Upload Clipboard will
    # be able to send it to the server, not the account setup itself.
    device.fill("et_alias", "Public-QA")
    if device.ui(ids=("et_alias",), timeout=10).attrib.get("text") != "Public-QA":
        raise TestFailure("Synthetic marker not cleared from account form")
    return marker


def verify_text_upload(device: Device, server: Probe, active: str, decoy: str,
                       marker: str, other: str) -> None:
    before = "Server sentinel " + secrets.token_hex(10)
    server.put_text(active, before)
    server.read_text(active, before, "before Android upload")
    device.tap(device.ui(ids=("btn_upload_clipboard",), timeout=20, scroll=True))
    deadline = time.monotonic() + 35
    while time.monotonic() < deadline:
        profile = server.object("read Android upload", "GET", CLIPBOARD, auth=active)
        if profile.get("type") == "Text" and profile.get("text") == marker:
            server.read_text(decoy, other, "control scope after Android text upload")
            print("PASS: Android Upload Clipboard sent a fresh OS clipboard marker; independent GET matched; control unchanged",
                  flush=True)
            return
        time.sleep(0.6)
    raise TestFailure("Android upload was not observed in the active account")


def verify_file_upload(device: Device, server: Probe, active: str, decoy: str, other: str) -> None:
    # v1.0.25 exports a share target for application/* but not a visible
    # file-picker button on every screen. Use a normal, read-only file share.
    name = "qa" + secrets.token_hex(4) + ".json"
    payload = json.dumps({"qa": secrets.token_hex(4096), "label": "测试文件"},
                         ensure_ascii=False).encode()
    remote = "/sdcard/Download/" + name
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / name
        path.write_bytes(payload)
        device.call("push", str(path), remote)
    device.shell("am", "broadcast", "-a", "android.intent.action.MEDIA_SCANNER_SCAN_FILE", "-d",
                 "file://" + remote)
    deadline = time.monotonic() + 30
    media = "content://media/external/file"
    while time.monotonic() < deadline:
        listing = device.call("shell", "content", "query", "--uri", media, "--projection", "_id:_display_name")
        row = re.search(rb"\b_id=(\d+), _display_name=" + re.escape(name.encode()) + rb"(?:\s|$)", listing)
        if row:
            uri = media + "/" + row.group(1).decode()
            break
        time.sleep(0.8)
    else:
        raise TestFailure("AOSP MediaStore did not index the disposable JSON file")
    result = device.call("shell", "am", "start", "-W", "-a", "android.intent.action.SEND",
                         "-t", "application/json", "-d", uri, "--eu", "android.intent.extra.STREAM", uri,
                         "--grant-read-uri-permission", "-p", APP, timeout=30)
    if b"Status: ok" not in result or APP.encode() not in result:
        raise TestFailure("Android did not route the file to the EasyLink share target")
    print("PASS: Android delivered the read-only MediaStore URI to the released app's share target", flush=True)
    deadline = time.monotonic() + 55
    while time.monotonic() < deadline:
        profile = server.object("published Android file profile", "GET", CLIPBOARD, auth=active)
        if profile.get("type") == "File":
            if profile.get("dataName") != name:
                raise TestFailure("Android did not preserve the selected file name")
            route = "/file/" + name
            content = server.response("read uploaded file", "GET", route, auth=active)
            if len(content) != len(payload) or sha256(content) != sha256(payload):
                raise TestFailure("Android file bytes did not match the device fixture")
            server.response("deny cross-account attachment", "GET", route, auth=decoy, status=(404,))
            server.read_text(decoy, other, "control scope after Android file upload")
            print("PASS: Android share to EasyLink file upload; file size and SHA-256 matched; control got 404",
                  flush=True)
            return
        time.sleep(0.8)
    raise TestFailure("No Android file profile reached the server")


def wait_for_launcher(device: Device) -> int:
    # sys.boot_completed may precede a responsive launcher by several seconds.
    # Exercise the accessibility tree twice before installing any product.
    deadline = time.monotonic() + 85
    ready = 0
    anr_waits = 0
    while time.monotonic() < deadline:
        nodes = device.refresh()
        alert = next(device.named(nodes, ids=("aerr_wait",)), None)
        if alert is not None and anr_waits < 2:
            device.tap(alert)
            anr_waits += 1
            print("INFO: waited for pre-install AOSP startup", flush=True)
            ready = 0
        elif alert is None and any("launcher" in n.attrib.get("package", "").lower() for n in nodes):
            ready += 1
            if ready >= 2:
                print("PASS: disposable AOSP launcher responsive before APK installation", flush=True)
                return 0
        else:
            ready = 0
        time.sleep(2)
    device.safe_snapshot()
    print("FAIL: pre-install Android launcher was not responsive", flush=True)
    return 1


def run(device: Device, password_file: Path) -> int:
    phase = "isolated service readiness"
    server = Probe()
    try:
        passwords = password_file.read_text().splitlines()
        if len(passwords) != 2 or any(len(p) < 32 for p in passwords):
            raise TestFailure("Expected two disposable test accounts")
        admins = [basic(account, password) for account, password in zip(ACCOUNTS, passwords)]
        server.ready(admins[0], 35)
        active, decoy = [server.issue(admin, "published Android QA") for admin in admins]
        if active == decoy:
            raise TestFailure("The isolated server issued the same key to both scopes")
        print("PASS: isolated service and two disposable account keys", flush=True)

        phase = "open EasyLink account setup"
        add = device.ui(ids=("btn_add_api_key_inline",), labels=("Add API Key", "添加 API Key"),
                        timeout=70, clean_launch=True)
        device.tap(add)
        phase = "configure the real Android client account"
        device.fill("et_api_key", active.removeprefix("Bearer "))
        device.hide_ime()
        phase = "prepare a fresh device clipboard value"
        outbound = copy_synthetic_text(device)
        device.hide_ime()
        phase = "save the disposable account"
        device.fill("et_server_address", API_URL, fill_scroll=True)
        device.hide_ime()
        device.tap(device.ui(ids=("btn_save",), labels=("Confirm", "确认"), scroll=True))
        device.ui(ids=("btn_download_clipboard",), labels=("Download Clipboard", "下载剪贴板"),
                  timeout=35, scroll=True)
        print("PASS: released app completed its account form and reached the clipboard page", flush=True)

        phase = "seed and verify distinct server clipboard data"
        marker = secrets.token_hex(8)
        expected = "EasyLink device E2E · " + marker + " · 剪贴板"
        other = "Different synthetic account · " + marker
        if any(n.attrib.get("text") in (expected, other) for n in device.refresh()):
            raise TestFailure("Fresh fixture appeared before seeding the server")
        server.put_text(decoy, other)
        phase = "upload through the Android clipboard button"
        verify_text_upload(device, server, active, decoy, outbound, other)
        phase = "seed the independent Android download"
        server.put_text(active, expected)
        server.read_text(active, expected, "active account seed readback")
        server.read_text(decoy, other, "decoy account seed readback")

        phase = "download through the published Android app"
        device.tap(device.ui(ids=("btn_download_clipboard",),
                             labels=("Download Clipboard", "下载剪贴板"), timeout=20, scroll=True))
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            nodes = device.refresh()
            previews = [n.attrib.get("text", "") for n in
                        device.named(nodes, ids=("tv_clipboard_preview",))]
            if other in previews:
                raise TestFailure("Real Android displayed the other account's text")
            if expected in previews:
                print("PASS: published Android client downloaded exactly the isolated server UTF-8 clipboard fixture", flush=True)
                break
            time.sleep(0.5)
        else:
            raise TestFailure("Expected server fixture never appeared in the Android clipboard preview")
        phase = "upload via the Android share target"
        verify_file_upload(device, server, active, decoy, other)
        return 0
    except ServerFailure as exc:
        print(f"FAIL: {phase}; service check {exc.phase}: {exc.reason}", flush=True)
    except TestFailure as exc:
        print(f"FAIL: {phase}; {exc}", flush=True)
    except (OSError, ValueError, TypeError):
        print(f"FAIL: {phase}; lab inputs or response shape", flush=True)
    device.safe_snapshot()
    return 1


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[2] != "emulator-5554":
        print("FAIL: invalid Android lab invocation", file=sys.stderr)
        sys.exit(2)
    device = Device(sys.argv[1], sys.argv[2])
    if sys.argv[3] == "--before-install":
        sys.exit(wait_for_launcher(device))
    sys.exit(run(device, Path(sys.argv[3])))
