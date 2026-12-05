import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stationeye import config, daemon, net, syno


def messages(stream):
    return [json.loads(line) for line in stream.getvalue().splitlines()]


class Harness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        patcher = mock.patch.dict("os.environ", {"XDG_RUNTIME_DIR": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)
        self.stream = io.StringIO()
        self.env = Path(self.tmp.name) / "env"
        self.d = daemon.Daemon(daemon.Out(self.stream), self.env)

    def last(self, kind):
        return [m for m in messages(self.stream) if m["t"] == kind][-1]


class Unconfigured(Harness):
    def test_reports_unconfigured(self):
        self.d.connect()
        self.assertEqual(self.last("status")["state"], "unconfigured")

    def test_setup_load_has_no_secrets(self):
        self.d.setup_load()
        msg = self.last("setup")
        self.assertFalse(msg["configured"])
        self.assertNotIn("password", msg)


class SetupSave(Harness):
    PIN = ":".join(["AA"] * 32)

    def save(self, **fields):
        base = {"host": "nas.lan", "pin": self.PIN, "user": "viewer", "password": "pw", "fallbacks": []}
        base.update(fields)
        self.d.setup_save(base)
        return self.last("setup")

    def test_validates_before_network(self):
        with mock.patch.object(net, "fetch_cert") as fetch:
            self.assertEqual(self.save(host="http://nas.lan")["field"], "host")
            self.assertEqual(self.save(pin="")["field"], "host")
            self.assertEqual(self.save(user="")["field"], "user")
            fetch.assert_not_called()

    def test_certificate_changed_during_setup(self):
        cert = net.CertInfo(":".join(["BB"] * 32), False)
        with mock.patch.object(net, "fetch_cert", return_value=cert):
            msg = self.save()
        self.assertFalse(msg["ok"])
        self.assertEqual(msg["field"], "host")

    def test_asks_for_otp(self):
        cert = net.CertInfo(self.PIN, False)
        err = syno.AuthError("SYNO.API.Auth", 403, "code required")
        with mock.patch.object(net, "fetch_cert", return_value=cert), \
             mock.patch.object(syno.Session, "login", side_effect=err), \
             mock.patch("stationeye.keyring.lookup", return_value=None):
            msg = self.save()
        self.assertEqual(msg["field"], "otp")
        self.assertTrue(msg["needOtp"])
        self.assertFalse(self.env.exists())

    def test_saves_and_remembers_device(self):
        cert = net.CertInfo(self.PIN, False)
        stored = []
        with mock.patch.object(net, "fetch_cert", return_value=cert), \
             mock.patch.object(syno.Session, "login", return_value="device-1") as login, \
             mock.patch.object(syno.Session, "info", return_value={"version": "9.3"}), \
             mock.patch.object(syno.Session, "logout"), \
             mock.patch("stationeye.keyring.lookup", return_value=None), \
             mock.patch("stationeye.keyring.store", side_effect=lambda *a: stored.append(a)), \
             mock.patch.object(daemon.Daemon, "connect"):
            msg = self.save(otp="123 456")
        self.assertTrue(msg["ok"], msg)
        login.assert_called_once_with(otp="123456", remember_device=True)
        self.assertEqual([a[-1] if len(a) == 4 else "password" for a in stored], ["password", "device"])
        cfg = config.load(self.env)
        self.assertEqual((str(cfg.host), cfg.user, cfg.pin), ("nas.lan", "viewer", self.PIN))
        self.assertNotIn("pw", self.env.read_text())
        self.assertNotIn("pw", self.stream.getvalue())

    def test_fallback_with_other_certificate(self):
        def fetch(host):
            return net.CertInfo(self.PIN if host.name == "nas.lan" else ":".join(["CC"] * 32), False)
        with mock.patch.object(net, "fetch_cert", side_effect=fetch):
            msg = self.save(fallbacks=["nas.ts.net"])
        self.assertEqual(msg["field"], "fallbacks")


class Cameras(Harness):
    def test_publish_includes_snapshot_path(self):
        self.d.cameras = [syno.Camera("7", "<b>Garden</b>", True, True, 1)]
        self.d.publish_cameras()
        cam = self.last("cameras")["cameras"][0]
        self.assertEqual(cam["name"], "<b>Garden</b>")  # QML shows it as plain text
        self.assertTrue(cam["snapshot"].endswith("/stationeye/snapshots/7.jpg"))

    def test_snapshot_rejects_odd_ids(self):
        self.d.session = mock.Mock()
        self.d.fetch_snapshot(syno.Camera("../x", "x", True, True, 1))
        self.d.session.snapshot.assert_not_called()


if __name__ == "__main__":
    unittest.main()
