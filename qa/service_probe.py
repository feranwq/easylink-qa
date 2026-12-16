"""Loopback-only black-box checks for the public EasyLink server image."""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import sys
import time
import uuid


PORT = 5033
MAX_RESPONSE = 512 * 1024
ACCOUNTS = ("public-qa-alpha", "public-qa-beta")
CLIPBOARD = "/SyncClipboard.json"
KEYS = "/admin/api-keys/keys"
FILE_NAME = "public-qa-attachment.txt"
FILE_PATH = "/file/" + FILE_NAME
FILE_CONTENT = ("EasyLink public QA fixture — no user data\n" * 2048).encode()
TEXT_ALPHA = "EasyLink smoke: α / 合成数据 / 📋"
TEXT_BETA = "EasyLink smoke: β / independently stored"


class Failure(Exception):
    def __init__(self, phase: str, reason: str):
        self.phase = phase
        self.reason = reason


def check(condition: bool, phase: str, reason: str) -> None:
    if not condition:
        raise Failure(phase, reason)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def basic(username: str, password: str) -> str:
    return "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()


class Probe:
    def __init__(self, port: int = PORT, *, emit=print):
        # The runner may change only the port in fixture tests, never the host.
        self.port = port
        self.emit = emit

    def response(
        self,
        phase: str,
        method: str,
        route: str,
        *,
        auth: str | None = None,
        payload=None,
        status: tuple[int, ...] = (200,),
        admin: bool = False,
    ) -> bytes:
        headers = {"Accept": "application/json, application/octet-stream"}
        if auth is not None:
            headers["Authorization"] = auth
        if admin:
            headers["Origin"] = f"http://127.0.0.1:{self.port}"
            headers["X-EasyLink-Admin-Request"] = "1"
        if payload is not None and not isinstance(payload, bytes):
            headers["Content-Type"] = "application/json"
            payload = json.dumps(payload, ensure_ascii=False).encode()
        elif isinstance(payload, bytes):
            headers["Content-Type"] = "application/octet-stream"

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
        try:
            conn.request(method, route, body=payload, headers=headers)
            response = conn.getresponse()
            check(response.status in status, phase, f"unexpected HTTP status {response.status}")
            result = response.read(MAX_RESPONSE + 1)
            check(len(result) <= MAX_RESPONSE, phase, "response exceeded limit")
            return result
        except (OSError, http.client.HTTPException):
            raise Failure(phase, "loopback request failed") from None
        finally:
            conn.close()

    def object(self, phase: str, *args, **kwargs) -> dict:
        data = self.response(phase, *args, **kwargs)
        try:
            value = json.loads(data)
        except (UnicodeError, ValueError):
            raise Failure(phase, "invalid JSON response") from None
        check(isinstance(value, dict), phase, "expected a JSON object")
        return value

    def ready(self, auth: str, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        failure = Failure("service startup", "readiness timed out")
        while time.monotonic() < deadline:
            try:
                self.response("service startup", "GET", KEYS, auth=auth)
                return
            except Failure as exc:
                failure = exc
                time.sleep(0.3)
        raise failure

    def issue(self, auth: str, label: str) -> str:
        result = self.object(
            "local API key issuance",
            "POST",
            KEYS,
            auth=auth,
            admin=True,
            payload={"name": label},
            status=(200, 201),
        )
        key = result.get("apiKey")
        check(isinstance(key, str) and key.startswith("sk-") and len(key) >= 16,
              "local API key issuance", "missing valid key shape")
        return f"Bearer {key}"

    def put_text(self, key: str, value: str) -> None:
        self.response(
            "write UTF-8 clipboard",
            "PUT",
            CLIPBOARD,
            auth=key,
            payload={
                "type": "Text",
                "text": value,
                "hasData": False,
                "size": len(value.encode()),
                "hash": sha256(value.encode()),
                "sourceDeviceId": "public-qa-cli",
            },
            status=(200, 204),
        )

    def read_text(self, key: str, expected: str, phase: str) -> None:
        value = self.object(phase, "GET", CLIPBOARD, auth=key)
        check(value.get("type") == "Text" and value.get("text") == expected,
              phase, "clipboard did not match scope fixture")

    def upload(self, key: str) -> None:
        self.response("attachment collection", "MKCOL", "/file", auth=key, status=(200, 201, 204, 405))
        tag = str(uuid.uuid4())
        result = self.object(
            "attachment upload",
            "PUT",
            f"{FILE_PATH}?transferId={tag}",
            auth=key,
            payload=FILE_CONTENT,
            status=(200, 201),
        )
        check(result.get("transferId") == tag, "attachment upload", "transfer reference changed")
        self.response(
            "publish attachment profile",
            "PUT",
            CLIPBOARD,
            auth=key,
            payload={
                "type": "File",
                "text": FILE_NAME,
                "dataName": FILE_NAME,
                "hasData": True,
                "size": len(FILE_CONTENT),
                "hash": sha256(f"{FILE_NAME}|{sha256(FILE_CONTENT)}".encode()),
                "sourceDeviceId": "public-qa-cli",
                "transferId": tag,
            },
            status=(200, 204),
        )

    def read_file_scopes(self, alpha: str, beta: str) -> None:
        value = self.object("attachment profile", "GET", CLIPBOARD, auth=alpha)
        check(value.get("type") == "File" and value.get("dataName") == FILE_NAME,
              "attachment profile", "profile did not reference expected attachment")
        data = self.response("download attachment", "GET", FILE_PATH, auth=alpha)
        check(len(data) == len(FILE_CONTENT) and sha256(data) == sha256(FILE_CONTENT),
              "download attachment", "attachment length or SHA-256 differed")
        self.response("cross-account attachment guard", "GET", FILE_PATH, auth=beta, status=(404,))
        self.read_text(beta, TEXT_BETA, "attachment did not replace other account clipboard")

    def run(self, passwords: tuple[str, str], *, restart: bool = False, readiness: float = 60) -> None:
        admins = tuple(basic(user, password) for user, password in zip(ACCOUNTS, passwords, strict=True))
        self.ready(admins[0], readiness)
        suffix = "after restart" if restart else "before restart"
        alpha, beta = (self.issue(admin, f"public QA {suffix} {i}") for i, admin in enumerate(admins))
        check(alpha != beta, "local API key issuance", "accounts received the same key")
        self.emit("PASS: loopback server ready; issued two disposable API keys")

        if not restart:
            self.response("version endpoint", "GET", "/api/version", auth=alpha)
            for credential in (None, admins[0], "Bearer sk-public-qa-invalid-key"):
                self.response("client API authentication", "GET", CLIPBOARD,
                              auth=credential, status=(401,))
            self.emit("PASS: version responds; missing, Basic-only, and bogus credentials denied")
            self.put_text(beta, TEXT_BETA)
            self.put_text(alpha, TEXT_ALPHA)
            self.read_text(alpha, TEXT_ALPHA, "first account UTF-8 roundtrip")
            self.read_text(beta, TEXT_BETA, "second account UTF-8 roundtrip")
            self.emit("PASS: two independent UTF-8 clipboards")
            self.upload(alpha)

        self.read_file_scopes(alpha, beta)
        if restart:
            self.emit("PASS: restart preserved attachment bytes and account isolation")
        else:
            self.emit("PASS: attachment SHA-256 and account isolation")


def main() -> int:
    mode = sys.argv[1:]
    if mode not in (["initial"], ["after-restart"]):
        print("FAIL: Invalid probe mode", file=sys.stderr)
        return 2
    passwords = (os.environ.get("PUBLIC_QA_PASSWORD_ALPHA", ""), os.environ.get("PUBLIC_QA_PASSWORD_BETA", ""))
    if any(len(password) < 32 for password in passwords) or passwords[0] == passwords[1]:
        print("FAIL: Disposable fixture configuration", file=sys.stderr)
        return 2
    try:
        Probe().run(passwords, restart=mode == ["after-restart"])
    except Failure as exc:
        # Never print headers, response bodies, or exception reprs in a public run.
        print(f"FAIL: {exc.phase}: {exc.reason}", file=sys.stderr)
        return 1
    except (TypeError, ValueError, KeyError):
        print("FAIL: Unexpected response shape", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

