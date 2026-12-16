"""Tests for the QA client, not a substitute for the published-server run."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import unittest
from urllib.parse import parse_qs, urlsplit

from qa.service_probe import (
    ACCOUNTS, CLIPBOARD, FILE_PATH, KEYS, Failure, Probe, basic,
)


PASSWORDS = ("only-a-test-password-for-service-fixture-alpha", "only-a-test-password-for-service-fixture-beta")
ADMINS = dict(zip((basic(u, p) for u, p in zip(ACCOUNTS, PASSWORDS)), ACCOUNTS))
TOKENS = {f"Bearer sk-test-credential-000{i}": owner for i, owner in enumerate(ACCOUNTS)}


class Scenario:
    def __init__(self):
        self.profiles = {}
        self.files = {}
        self.anonymous_allowed = False
        self.cross_account_leak = False
        self.corrupt = False
        self.bad_json = False


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, status, data=None):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_api(self):
        uri = urlsplit(self.path)
        path = uri.path
        auth = self.headers.get("Authorization")
        scenario = self.server.scenario
        if path == KEYS:
            admin = ADMINS.get(auth)
            if admin is None:
                return self.respond(401)
            if self.command == "GET":
                return self.respond(200, {"keys": []})
            if self.headers.get("X-EasyLink-Admin-Request") != "1" or not self.headers.get("Origin"):
                return self.respond(403)
            key = next(token.split()[1] for token, owner in TOKENS.items() if owner == admin)
            return self.respond(200, {"apiKey": key})

        owner = TOKENS.get(auth)
        if owner is None:
            return self.respond(200 if scenario.anonymous_allowed else 401)
        if path == "/api/version":
            return self.respond(200, {"version": "example fixture"})
        if self.command == "MKCOL" and path == "/file":
            return self.respond(201)
        if path == CLIPBOARD:
            if self.command == "PUT":
                body = self.rfile.read(int(self.headers["Content-Length"]))
                scenario.profiles[owner] = json.loads(body)
                return self.respond(200, scenario.profiles[owner])
            if scenario.bad_json:
                return self.respond(200, b"not JSON; do not print this")
            return self.respond(200, scenario.profiles.get(owner, {}))
        if path == FILE_PATH:
            if self.command == "PUT":
                scenario.files[owner] = self.rfile.read(int(self.headers["Content-Length"]))
                return self.respond(201, {"transferId": parse_qs(uri.query)["transferId"][0]})
            if owner in scenario.files or scenario.cross_account_leak:
                data = scenario.files.get(owner) or next(iter(scenario.files.values()))
                return self.respond(200, data[:-1] if scenario.corrupt else data)
        return self.respond(404)

    do_GET = do_PUT = do_POST = do_MKCOL = handle_api


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.results = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.scenario = self.scenario = Scenario()
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()
        self.probe = Probe(self.server.server_port, emit=self.results.append)
        self.addCleanup(self.stop_loopback_server)

    def stop_loopback_server(self):
        self.server.shutdown()
        self.worker.join()
        self.server.server_close()

    def test_two_accounts_and_attachments(self):
        self.probe.run(PASSWORDS, readiness=1)
        self.assertEqual(len(self.results), 4)
        self.assertIn("SHA-256", self.results[-1])

    def test_restart_mode_reads_existing_fixture(self):
        self.probe.run(PASSWORDS, readiness=1)
        self.probe.run(PASSWORDS, readiness=1, restart=True)
        self.assertIn("restart preserved", self.results[-1])

    def test_leak_is_not_counted_as_pass(self):
        self.scenario.cross_account_leak = True
        with self.assertRaises(Failure) as error:
            self.probe.run(PASSWORDS, readiness=1)
        self.assertEqual(error.exception.phase, "cross-account attachment guard")

    def test_unauthenticated_success_is_a_failure(self):
        self.scenario.anonymous_allowed = True
        with self.assertRaises(Failure) as error:
            self.probe.run(PASSWORDS, readiness=1)
        self.assertEqual(error.exception.phase, "client API authentication")

    def test_bad_bytes_fail_digest_check(self):
        self.scenario.corrupt = True
        with self.assertRaises(Failure) as error:
            self.probe.run(PASSWORDS, readiness=1)
        self.assertEqual(error.exception.phase, "download attachment")

    def test_json_parse_error_carries_no_body(self):
        self.scenario.bad_json = True
        with self.assertRaises(Failure) as error:
            self.probe.run(PASSWORDS, readiness=1)
        self.assertEqual(error.exception.reason, "invalid JSON response")
        self.assertNotIn("do not print", str(error.exception))

