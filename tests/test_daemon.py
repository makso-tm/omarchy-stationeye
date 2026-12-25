import io
import json
import queue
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


class EventDeadlines(Harness):
    def test_reload_without_session_waits_and_reconnect_resumes_polling(self):
        # Start from a connected session with a scheduled event poll. The first
        # reload finds no configuration; the second simulates restoring it.
        now = 0.0
        first_session = mock.Mock()
        restored_session = mock.Mock()
        restored_session.events_page.return_value = ([], 0)
        self.d.session = first_session
        self.d.next_refresh = daemon.CAMERA_REFRESH
        self.d.next_events = daemon.EVENT_POLL
        real_connect = self.d.connect
        connections = 0

        def connect():
            nonlocal connections
            connections += 1
            if connections == 2:
                real_connect()
                self.assertIsNone(self.d.session)
            elif connections == 3:
                self.d.session = restored_session
                self.d.next_refresh = now + daemon.CAMERA_REFRESH
                self.d.poll_events()

        waits = []

        def read_command(*, timeout):
            nonlocal now
            waits.append(timeout)
            if len(waits) == 1:
                now = daemon.EVENT_POLL + 1
                return {"cmd": "reload"}
            if len(waits) == 2:
                return {"cmd": "reload"}
            if len(waits) == 3:
                now += daemon.EVENT_POLL
                raise queue.Empty
            return None

        # The loop also wakes every STOP_POLL seconds to see a stop asked by a signal
        # (#84); a long cap shows the deadline it computes.
        with mock.patch.object(daemon.time, "monotonic", side_effect=lambda: now), \
             mock.patch.object(daemon, "STOP_POLL", 3600), \
             mock.patch.object(daemon.threading, "Thread"), \
             mock.patch.object(self.d, "connect", side_effect=connect), \
             mock.patch.object(self.d.commands, "get", side_effect=read_command):
            self.assertEqual(self.d.run(), 0)

        self.assertEqual(waits, [daemon.EVENT_POLL, 3600, daemon.EVENT_POLL, daemon.EVENT_POLL])
        self.assertEqual(restored_session.events_page.call_count, 2)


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


class SnapshotFailures(unittest.TestCase):
    """#6: a still that cannot be saved does not stop the refresh."""

    def setUp(self):
        import io, os, tempfile
        from pathlib import Path
        from unittest import mock
        from stationeye import daemon, syno
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp.name, "XDG_STATE_HOME": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.stream = io.StringIO()
        self.d = daemon.Daemon(daemon.Out(self.stream), Path(tmp.name) / "env")
        self.d.session = mock.Mock()
        self.d.session.snapshot.return_value = b"\xff\xd8still"
        self.cams = [syno.Camera("7", "A", True, True, 1), syno.Camera("8", "B", True, True, 1)]

    def snapshots(self):
        import json
        return [m["camera"] for m in map(json.loads, self.stream.getvalue().splitlines()) if m["t"] == "snapshot"]

    def test_one_camera_failing_to_save_spares_the_others_and_recovers(self):
        import os
        from unittest import mock
        real = os.replace

        def replace(src, dst):
            if str(dst).endswith("/7.jpg"):
                raise OSError(28, "No space left on device")
            return real(src, dst)

        with mock.patch("os.replace", side_effect=replace):
            for cam in self.cams:
                self.d.fetch_snapshot(cam)
        self.assertEqual(self.snapshots(), ["8"])
        self.assertFalse(any(p.suffix == ".tmp" for p in self.d.snap_dir.iterdir()))
        self.d.fetch_snapshot(self.cams[0])            # storage is writable again
        self.assertEqual(self.snapshots(), ["8", "7"])

    def test_the_refresh_loop_survives_an_unexpected_error(self):
        import threading
        from unittest import mock
        self.d.cameras = self.cams
        self.d.interval = 1.0
        calls = []

        def fetch(cam):
            calls.append(cam.id)
            if len(calls) == 1:
                raise RuntimeError("boom")
            if len(calls) >= 4:
                self.d.watching = False
                self.d.stopping = True
                self.d.watch_event.set()

        with mock.patch.object(self.d, "fetch_snapshot", side_effect=fetch):
            self.d.watching = True
            self.d.watch_event.set()
            loop = threading.Thread(target=self.d.snapshot_loop, daemon=True)
            loop.start()
            loop.join(10)
        self.assertGreaterEqual(len(calls), 4, "the loop went on after the error")


class AbandonedSessions(unittest.TestCase):
    """#18: a camera refresh that fails logs the session out and keeps the retry schedule."""

    def test_refresh_failure_logs_out(self):
        import io, os, tempfile, time
        from pathlib import Path
        from unittest import mock
        from stationeye import daemon, syno
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp, "XDG_STATE_HOME": tmp}):
            d = daemon.Daemon(daemon.Out(io.StringIO()), Path(tmp) / "env")
            session = mock.Mock()
            session.cameras.side_effect = syno.ApiError("SYNO.SurveillanceStation.Camera", 117, "no")
            d.session = session
            with mock.patch("threading.Thread") as thread:
                d.refresh()
            self.assertIsNone(d.session)
            self.assertEqual(d.state, "offline")
            thread.assert_called_once()
            self.assertIs(thread.call_args.kwargs["target"], session.logout)
            self.assertGreater(d.next_refresh, time.monotonic())
            self.assertEqual(d.backoff, daemon.BACKOFF_MIN * 2)

    def test_certificate_change_sends_no_logout(self):
        import io, os, tempfile
        from pathlib import Path
        from unittest import mock
        from stationeye import daemon, net
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp, "XDG_STATE_HOME": tmp}):
            d = daemon.Daemon(daemon.Out(io.StringIO()), Path(tmp) / "env")
            session = mock.Mock()
            session.cameras.side_effect = net.CertMismatch("AA:BB")
            d.session = session
            d.refresh()
            session.logout.assert_not_called()
            self.assertEqual(d.state, "cert")
