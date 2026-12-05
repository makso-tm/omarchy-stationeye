import io
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stationeye import config, daemon, eventlog, net, syno
from tests.test_syno import INFO, resp

HOME = {"minVersion": 1, "maxVersion": 1, "path": "entry.cgi"}


def nas(answers, home=True):
    """A fake NAS: discovery and login, then the given answers in order; records the calls."""
    info = json.loads(json.dumps(INFO))
    if home:
        info["data"][syno.HOME_MODE] = HOME
    calls = []
    queue = list(answers)

    def request(host, pin, method, path, body=None, headers=None, **kw):
        calls.append(body.decode() if body else "")
        if path.endswith("query.cgi"):
            return resp(info)
        if b"SYNO.API.Auth" in (body or b""):
            return resp({"success": True, "data": {"sid": "S"}})
        return resp(queue.pop(0))

    return request, calls


def session():
    return syno.Session([config.parse_host("nas.lan")], ":".join(["AA"] * 32), "viewer", "pw")


class HomeModeApi(unittest.TestCase):
    def test_reads_and_switches(self):
        request, calls = nas([{"success": True, "data": {"on": True, "notify_on": False}},
                              {"success": True}])
        s = session()
        with mock.patch.object(net, "request", side_effect=request):
            self.assertTrue(s.home_mode())
            s.set_home_mode(False)
        self.assertIn("method=GetInfo", calls[-2])
        self.assertIn("method=Switch", calls[-1])
        self.assertIn("on=false", calls[-1])

    def test_missing_home_mode_is_optional(self):
        request, _ = nas([], home=False)
        s = session()
        with mock.patch.object(net, "request", side_effect=request):
            s.login()
            self.assertIsNone(s.home_mode())
            with self.assertRaises(syno.ApiError):
                s.set_home_mode(True)


class HomeModeDaemon(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp.name, "XDG_STATE_HOME": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.stream = io.StringIO()
        self.d = daemon.Daemon(daemon.Out(self.stream), Path(tmp.name) / "env")
        self.d.session = mock.Mock()
        self.d.session.has.return_value = True

    def sent(self, kind):
        return [m for m in map(json.loads, self.stream.getvalue().splitlines()) if m["t"] == kind]

    def test_publishes_only_changes(self):
        self.d.session.home_mode.return_value = False
        self.d.read_home()
        self.d.read_home()
        self.d.session.home_mode.return_value = True
        self.d.read_home()
        self.assertEqual([m["on"] for m in self.sent("home")], [False, True])

    def test_read_failure_keeps_the_connection(self):
        self.d.session.home_mode.side_effect = net.NetError("timed out")
        self.d.read_home()
        self.assertIsNotNone(self.d.session)
        self.assertEqual(self.sent("home"), [])

    def test_switch_without_permission_explains(self):
        self.d.session.set_home_mode.side_effect = syno.ApiError(syno.HOME_MODE, 105, "no")
        self.d.handle({"cmd": "home", "on": True})
        self.assertIn("privilege profile", self.sent("home")[-1]["message"])

    def test_switch_rejects_non_booleans(self):
        self.d.handle({"cmd": "home", "on": "yes"})
        self.d.session.set_home_mode.assert_not_called()

    def test_switch_reads_back(self):
        self.d.session.home_mode.return_value = True
        self.d.handle({"cmd": "home", "on": True})
        self.d.session.set_home_mode.assert_called_once_with(True)
        self.assertEqual(self.sent("home")[-1], {"t": "home", "available": True, "on": True, "message": ""})


class EventLog(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / "stationeye"

    def test_line_and_permissions(self):
        log = eventlog.EventLog(self.dir)
        log.write("end", "9", "7", "Gate", "motion", 1000, 2000, ts=3)
        log.write("start", "10", "7", "Gate", "motion", 4000, 0, ts=5)
        lines = [json.loads(line) for line in log.path.read_text().splitlines()]
        self.assertEqual(lines[0], {"ts": 3000, "phase": "end", "id": "9", "camera": "7",
                                    "camera_name": "Gate", "kind": "motion", "start": 1000, "end": 2000})
        self.assertIsNone(lines[1]["end"])
        self.assertEqual(stat.S_IMODE(log.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.dir.stat().st_mode), 0o700)

    def test_stays_one_file_under_the_limit(self):
        log = eventlog.EventLog(self.dir, max_bytes=1000)
        for i in range(100):
            log.write("end", str(i), "7", "Gate", "motion", 1, 2)
            self.assertLessEqual(log.path.stat().st_size, 1000)
        self.assertEqual([p.name for p in self.dir.iterdir()], ["events.jsonl"])
        lines = [json.loads(line) for line in log.path.read_text().splitlines()]
        self.assertEqual(lines[-1]["id"], "99")              # the newest are kept, whole
        self.assertEqual([int(r["id"]) for r in lines], list(range(100 - len(lines), 100)))
        self.assertEqual(stat.S_IMODE(log.path.stat().st_mode), 0o600)

    def test_refuses_a_symlink(self):
        self.dir.mkdir()
        target = self.dir.parent / "elsewhere"
        target.write_text("")
        (self.dir / "events.jsonl").symlink_to(target)
        with self.assertRaises(OSError):
            eventlog.EventLog(self.dir).write("end", "1", "7", "Gate", "motion", 1, 2)
        self.assertEqual(target.read_text(), "")


class DaemonLogging(unittest.TestCase):
    def test_only_live_events_when_enabled(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp, "XDG_STATE_HOME": tmp}):
            d = daemon.Daemon(daemon.Out(io.StringIO()), Path(tmp) / "env")
            ev = syno.Event("9", "7", "motion", 1000, 0, True)
            d.emit_event(ev, "start")
            path = Path(tmp) / "stationeye" / "events.jsonl"
            self.assertFalse(path.exists())
            d.set_alerts({"log": True})
            d.emit_event(ev, "start", seed=True)
            self.assertFalse(path.exists())
            d.emit_event(ev, "start")
            self.assertEqual(len(path.read_text().splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
