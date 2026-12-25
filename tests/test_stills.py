import io
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from stationeye import daemon, stills, syno


class Interval(unittest.TestCase):
    def test_follows_the_users_interval_within_budget(self):
        self.assertEqual(stills.interval(3.0, 9, 800_000), 3.0)       # 9 x 0.8 MB / 3 s ≈ 19 Mbit/s
        self.assertEqual(stills.interval(10.0, 9, 800_000), 10.0)

    def test_grows_with_many_stills(self):
        # 30 stills of 0.8 MB at 20 Mbit/s take 9.6 s.
        self.assertAlmostEqual(stills.interval(3.0, 30, 800_000), 9.6)
        self.assertAlmostEqual(stills.interval(3.0, 64, 800_000), 20.48)
        self.assertEqual(stills.interval(30.0, 64, 800_000), 30.0)    # a slower choice stays

    def test_unknown_size_or_nothing_shown(self):
        self.assertEqual(stills.interval(3.0, 64, 0), 3.0)
        self.assertEqual(stills.interval(3.0, 0, 800_000), 3.0)


class Schedule(unittest.TestCase):
    def test_never_fetched_stills_are_due_in_panel_order(self):
        self.assertEqual(stills.due(["1", "2", "3"], set(), {}, 100.0, 3.0, 10.0), ["1", "2", "3"])

    def test_motion_cameras_come_first_and_follow_the_short_interval(self):
        last = {"1": 96.0, "2": 96.0, "3": 96.0}
        # 4 s later: only the camera with motion is due (3 s); the others wait for 10 s.
        self.assertEqual(stills.due(["1", "2", "3"], {"3"}, last, 100.0, 3.0, 10.0), ["3"])
        self.assertEqual(stills.due(["1", "2", "3"], {"3"}, last, 106.0, 3.0, 10.0), ["3", "1", "2"])

    def test_wait_until_the_next_still_is_due(self):
        last = {"1": 100.0, "2": 98.0}
        self.assertAlmostEqual(stills.wait(["1", "2"], set(), last, 100.0, 3.0, 10.0), 8.0)
        self.assertAlmostEqual(stills.wait(["1", "2"], {"1"}, last, 100.0, 3.0, 10.0), 3.0)
        self.assertEqual(stills.wait(["1"], set(), {"1": 0.0}, 100.0, 3.0, 10.0), stills.MIN_WAIT)

    def test_nothing_shown_waits_for_the_panel(self):
        self.assertIsNone(stills.wait([], {"1"}, {}, 100.0, 3.0, 10.0))
        self.assertEqual(stills.due([], {"1"}, {}, 100.0, 3.0, 10.0), [])


class DaemonStills(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        patcher = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)
        self.d = daemon.Daemon(daemon.Out(io.StringIO()), Path(self.tmp.name) / "env")
        self.d.session = mock.Mock()
        self.d.cameras = [syno.Camera(str(i), f"C{i}", True, True, 1) for i in range(1, 6)]

    def test_watch_names_the_shown_cameras(self):
        self.d.handle({"cmd": "watch", "on": True, "interval": 3, "cameras": ["2", 3, "../x"]})
        self.assertEqual(self.d.visible, {"2", "3"})
        self.d.handle({"cmd": "watch", "on": True, "interval": 3})
        self.assertIsNone(self.d.visible)                       # an older panel: all cameras
        self.d.handle({"cmd": "watch", "on": True, "interval": 3, "cameras": []})
        self.assertEqual(self.d.visible, set())

    def run_round(self, active=()):
        """One round of the loop; returns the cameras fetched, in order."""
        fetched = []
        for camera_id in active:
            self.d.known[f"e{camera_id}"] = syno.Event(f"e{camera_id}", camera_id, "motion", 1, 0, True)

        def fetch(cam):
            fetched.append(cam.id)
            return 800_000

        def stop_after_round(timeout=None):
            self.d.stopping = True
            self.d.watching = False
            return False

        with mock.patch.object(self.d, "fetch_snapshot", side_effect=fetch), \
             mock.patch.object(daemon, "SNAPSHOT_WORKERS", 1):
            self.d.watching = True
            self.d.watch_event.set()
            real_wait = self.d.watch_event.wait
            calls = {"n": 0}

            def wait(timeout=None):
                calls["n"] += 1
                if calls["n"] == 1:
                    return real_wait(0)               # the first wake-up: start the round
                return stop_after_round(timeout)

            with mock.patch.object(self.d.watch_event, "wait", side_effect=wait):
                loop = threading.Thread(target=self.d.snapshot_loop, daemon=True)
                loop.start()
                loop.join(10)
        return fetched

    def test_only_shown_cameras_are_fetched(self):
        self.d.visible = {"2", "4"}
        self.assertEqual(self.run_round(), ["2", "4"])
        self.assertEqual(self.d.still_bytes, 800_000)

    def test_motion_cameras_first(self):
        self.d.visible = None
        self.assertEqual(self.run_round(active=["5"]), ["5", "1", "2", "3", "4"])

    def test_nothing_shown_fetches_nothing(self):
        self.d.visible = set()
        self.assertEqual(self.run_round(), [])


if __name__ == "__main__":
    unittest.main()
