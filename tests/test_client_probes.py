"""Negative controls for the public client harnesses. No product binaries run here."""
import io
from contextlib import redirect_stdout
import unittest
from unittest.mock import MagicMock, patch

from qa.android_public_e2e import probe as android
from qa.macos_public_e2e import probe as mac
from qa.service_probe import CLIPBOARD, Failure


class DesktopChecks(unittest.TestCase):
    def exercise(self, *, decoy=False, stale=False, stopped=False):
        app, service, probe = MagicMock(), MagicMock(), MagicMock()
        app.poll.return_value = 1 if stopped else None
        service.poll.return_value = None
        clipboard = ["initial"]
        remote = ["seed"]
        control = "other"

        def put(key, value):
            self.assertEqual(key, "alpha")
            self.assertNotIn(value, ["seed", "initial", control])
            remote[0] = value
            clipboard[0] = control if decoy else value

        def paste(text=None):
            if text is not None:
                clipboard[0] = text
                if not stale:
                    remote[0] = text
            return clipboard[0]

        probe.put_text.side_effect = put
        probe.object.side_effect = lambda *a, **k: {"type": "Text", "text": remote[0]}
        # No wall-clock wait for the negative case.
        with patch.object(mac, "pasteboard", paste), patch.object(mac, "time") as clock, redirect_stdout(io.StringIO()):
            clock.monotonic.side_effect = [0, 10, 100]
            mac.check_directions(probe, "alpha", "beta", control, app, service)
        self.assertEqual(probe.put_text.call_count, 1)
        self.assertNotEqual(remote[0], probe.put_text.call_args.args[1])
        self.assertEqual(remote[0], clipboard[0])
        probe.object.assert_called_once_with("desktop upload", "GET", CLIPBOARD, auth="alpha")
        self.assertEqual([c.args[:2] for c in probe.read_text.call_args_list if c.args[0] == "beta"],
                         [("beta", control), ("beta", control)])

    def test_only_desktop_can_supply_fresh_reverse_marker(self):
        self.exercise()

    def test_reject_control_account_clipboard(self):
        with self.assertRaises(Failure) as result:
            self.exercise(decoy=True)
        self.assertEqual(result.exception.phase, "download")

    def test_reject_local_copy_without_remote_upload(self):
        with self.assertRaises(Failure) as result:
            self.exercise(stale=True)
        self.assertEqual(result.exception.phase, "upload")

    def test_reject_exited_client(self):
        with self.assertRaises(Failure) as result:
            self.exercise(stopped=True)
        self.assertEqual(result.exception.phase, "desktop")


class AndroidChecks(unittest.TestCase):
    def exercise(self, value):
        device, server = MagicMock(), MagicMock()
        server.object.return_value = {"type": "Text", "text": value}
        with patch.object(android, "time") as clock, redirect_stdout(io.StringIO()):
            clock.monotonic.side_effect = [0, 1, 60]
            android.verify_text_upload(device, server, "A", "B", "phone-only", "control")
        device.tap.assert_called_once_with(device.ui.return_value)
        server.object.assert_called_once_with("read Android upload", "GET", CLIPBOARD, auth="A")
        self.assertNotEqual(server.put_text.call_args.args[1], "phone-only")
        self.assertEqual(server.read_text.call_args.args[:2], ("B", "control"))

    def test_real_button_requires_independent_readback(self):
        self.exercise("phone-only")

    def test_stale_server_marker_must_fail(self):
        with self.assertRaises(android.TestFailure):
            self.exercise("stale")
