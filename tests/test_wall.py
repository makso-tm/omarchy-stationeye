"""The camera wall's geometry (#61): grid shape, cells and the monitor's usable area."""

import textwrap
from pathlib import Path
import unittest
from unittest import mock

from stationeye import syno, wall


def monitor(name="DP-1", width=1920, height=1080, scale=1.0, transform=0, x=0, y=0,
            reserved=(0, 30, 0, 0), focused=False, workspace=1, **extra):
    return {"name": name, "x": x, "y": y, "width": width, "height": height, "scale": scale,
            "transform": transform, "reserved": list(reserved), "focused": focused,
            "activeWorkspace": {"id": workspace}, **extra}


# Landscape and portrait monitors of different sizes and scales.
MONITORS = [
    monitor("laptop", 2736, 1824, scale=2, reserved=(0, 26, 0, 0)),
    monitor("full-hd", 1920, 1080),
    monitor("4k", 3840, 2160, scale=1.5, x=1368),
    monitor("ultrawide", 3440, 1440),
    monitor("portrait", 2560, 1440, transform=1, y=900),
    monitor("portrait-hidpi", 3840, 2160, scale=2, transform=3, reserved=(0, 0, 0, 30)),
]


GRIDS = [(2, 2), (3, 2), (3, 3), (4, 3), (4, 4), (1, 1), (5, 5)]


class Cells(unittest.TestCase):
    def test_every_slot_fits_its_monitor_without_overlap(self):
        for mon in MONITORS:
            area = wall.monitor_area([mon])["area"]
            ax, ay, aw, ah = area
            for columns, rows in GRIDS:
                for bar in (0, 30):
                    with self.subTest(monitor=mon["name"], grid=(columns, rows), bar=bar):
                        rects = wall.cells(columns, rows, area, bar)
                        self.assertEqual(len(rects), columns * rows)
                        for x, y, w, h in rects:
                            self.assertGreaterEqual(x, ax)
                            self.assertGreaterEqual(y - bar, ay)
                            self.assertLessEqual(x + w, ax + aw)
                            self.assertLessEqual(y + h, ay + ah)
                            self.assertEqual(h, w * 9 // 16)       # 16:9 feeds
                        for i, a in enumerate(rects):
                            for b in rects[i + 1:]:
                                # Title bars included: each window reaches `bar` above its top.
                                apart = (a[0] + a[2] <= b[0] or b[0] + b[2] <= a[0]
                                         or a[1] + a[3] <= b[1] - bar or b[1] + b[3] <= a[1] - bar)
                                self.assertTrue(apart, f"{a} overlaps {b}")

    def test_slots_go_row_by_row(self):
        rects = wall.cells(3, 2, (0, 0, 1904, 1034))
        self.assertEqual([r[1] for r in rects[:3]], [rects[0][1]] * 3)
        self.assertLess(rects[0][0], rects[1][0])
        self.assertGreater(rects[3][1], rects[0][1])
        self.assertEqual(rects[3][0], rects[0][0])

    def test_a_single_slot_fills_the_area_and_is_centred(self):
        [(x, y, w, h)] = wall.cells(1, 1, (8, 38, 1904, 1500))     # as wide as the area
        self.assertEqual((x, w, h), (8, 1904, 1071))
        self.assertAlmostEqual(y - 38, 38 + 1500 - (y + h), delta=1)
        [(x, y, w, h)] = wall.cells(1, 1, (8, 38, 1904, 1034))     # as high as the area
        self.assertEqual(w, 1838)
        self.assertAlmostEqual(x - 8, 8 + 1904 - (x + w), delta=1)

    def test_nothing_to_show(self):
        self.assertEqual(wall.cells(0, 2, (0, 0, 1920, 1080)), [])


class Slots(unittest.TestCase):
    def test_pages_of_the_all_cameras_wall(self):
        ids = ["1", "2", "3", "4", "5"]
        self.assertEqual(wall.page_slots(ids, 0, 4), ["1", "2", "3", "4"])
        self.assertEqual(wall.page_slots(ids, 1, 4), ["5", None, None, None])

    def test_new_cameras_take_the_first_free_slots(self):
        self.assertEqual(wall.assign_slots([], ["2", "5"], 4), ["2", "5", None, None])

    def test_cameras_keep_their_slots(self):
        slots = ["2", "5", None, None]
        self.assertEqual(wall.assign_slots(slots, ["5"], 4), [None, "5", None, None])   # 2 left
        self.assertEqual(wall.assign_slots([None, "5", None, None], ["3", "5"], 4), ["3", "5", None, None])
        self.assertEqual(wall.assign_slots(["2", "5", "1", "4"], ["4", "1", "2", "5"], 4), ["2", "5", "1", "4"])

    def test_no_more_than_the_grid_holds(self):
        self.assertEqual(wall.assign_slots(["1", None], ["1", "2", "3"], 2), ["1", "2"])

    def test_a_smaller_grid_drops_slots_past_its_end(self):
        self.assertEqual(wall.assign_slots(["1", "2", "3", "4"], ["4", "1"], 2), ["1", "4"])


class Pages(unittest.TestCase):
    def test_pages(self):
        self.assertEqual([wall.pages(n, 4) for n in (0, 1, 4, 5, 9, 30)], [1, 1, 1, 2, 3, 8])
        self.assertEqual(wall.pages(5, 0), 5)                # at least one per page


class MonitorArea(unittest.TestCase):
    def test_logical_size_without_the_bar(self):
        found = wall.monitor_area([monitor("eDP-1", 2736, 1824, scale=2, reserved=(0, 26, 0, 0),
                                           focused=True, workspace=4)])
        self.assertEqual(found["name"], "eDP-1")
        self.assertEqual(found["workspace"], 4)
        g = wall.GAP
        self.assertEqual(found["area"], (g, 26 + g, 1368 - 2 * g, 912 - 26 - 2 * g))

    def test_rotated_and_offset(self):
        found = wall.monitor_area([monitor("side", 2560, 1440, transform=1, x=1920, y=0, reserved=(0, 0, 0, 0))])
        g = wall.GAP
        self.assertEqual(found["area"], (1920 + g, g, 1440 - 2 * g, 2560 - 2 * g))

    def test_choice_of_monitor(self):
        mons = [monitor("eDP-1", focused=True), monitor("DP-1"), monitor("DP-2", disabled=True)]
        self.assertEqual(wall.monitor_area(mons, ["DP-1", "eDP-1"])["name"], "DP-1")      # pinned
        self.assertEqual(wall.monitor_area(mons, ["HDMI-A-1", "DP-1"])["name"], "DP-1")   # pinned one missing
        self.assertEqual(wall.monitor_area(mons, ["DP-2"])["name"], "eDP-1")             # disabled: focused
        self.assertEqual(wall.monitor_area(mons)["name"], "eDP-1")
        self.assertEqual(wall.monitor_area([monitor("A"), monitor("B")])["name"], "A")   # none focused
        self.assertIsNone(wall.monitor_area([]))


def ev(camera, start, end=0, kind="motion", event_id=None):
    """An event; times in seconds, as epoch ms. end 0: still recording."""
    return syno.Event(event_id or f"{camera}-{start}", str(camera), kind, start * 1000, end * 1000, end == 0)


ORDER = ["1", "2", "3", "4", "5", "6"]


def motion(events, now, muted=(), linger=30, limit=4):
    return wall.motion_cameras(events, set(muted), now * 1000, linger, limit, ORDER)


class MotionWall(unittest.TestCase):
    def test_a_camera_joins_when_motion_starts(self):
        self.assertEqual(motion([], 100), [])
        self.assertEqual(motion([ev(2, 90)], 100), ["2"])

    def test_it_lingers_after_the_motion_ends_then_leaves(self):
        events = [ev(2, 90, end=100)]
        self.assertEqual(motion(events, 110), ["2"])
        self.assertEqual(motion(events, 129), ["2"])
        self.assertEqual(motion(events, 131), [])
        self.assertEqual(motion(events, 101, linger=0), [])

    def test_new_motion_within_the_linger_keeps_it(self):
        events = [ev(2, 90, end=100), ev(2, 120)]
        self.assertEqual(motion(events, 200), ["2"])            # the second recording still runs
        events = [ev(2, 90, end=100), ev(2, 120, end=125)]
        self.assertEqual(motion(events, 150), ["2"])            # 25 s after the second one ended
        self.assertEqual(motion(events, 156), [])

    def test_beyond_the_page_the_newest_motion_wins_in_camera_order(self):
        events = [ev(c, 100 + i) for i, c in enumerate([5, 1, 6, 3, 2])]   # 2 began last
        self.assertEqual(motion(events, 200, limit=3), ["2", "3", "6"])
        self.assertEqual(motion(events, 200, limit=9), ["1", "2", "3", "5", "6"])

    def test_muted_cameras_and_continuous_recordings_stay_off(self):
        events = [ev(1, 90), ev(2, 90), ev(3, 90, kind="continuous")]
        self.assertEqual(motion(events, 100, muted=["1"]), ["2"])

    def test_a_camera_not_in_the_list_goes_last(self):
        self.assertEqual(motion([ev(9, 95), ev(1, 90)], 100), ["1", "9"])


class Placeholder(unittest.TestCase):
    def test_text_cannot_break_out_of_the_filter(self):
        url = wall.placeholder_url("Čaká sa na pohyb")
        self.assertIn("text='Čaká sa na pohyb'", url)
        url = wall.placeholder_url("a':b,c;d\\e[f]=g%h")
        self.assertIn("text='abcdefgh'", url)
        self.assertEqual(url.count("'"), 2)
        self.assertNotIn("drawtext", wall.placeholder_url("::"))      # nothing left to say
        self.assertNotIn("drawtext", wall.placeholder_url(""))


class MotionSlotsInTheDaemon(unittest.TestCase):
    def test_offline_cameras_do_not_take_slots(self):
        """#70: a camera that cannot show a feed does not push out one that can."""
        import io
        import os
        import tempfile
        from pathlib import Path
        from stationeye import daemon
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp}):
            d = daemon.Daemon(daemon.Out(io.StringIO()), Path(tmp) / "env")
            d.cameras = [syno.Camera("7", "Gate", True, True, 1), syno.Camera("8", "Shed", True, False, 1)]
            d.wall_options = {"grid": (1, 1), "names": [], "linger": 30.0, "waiting": ""}
            d.known = {"a": ev(7, 100), "b": ev(8, 200)}           # 8 moved last, but is offline
            with mock.patch.object(daemon.time, "time", lambda: 300):
                self.assertEqual(d.motion_slots(d.wall_options), ["7"])


class DaemonRaces(unittest.TestCase):
    def setUp(self):
        import io
        import os
        import tempfile
        from pathlib import Path
        from stationeye import daemon
        self.daemon_module = daemon
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.d = daemon.Daemon(daemon.Out(io.StringIO()), Path(tmp.name) / "env")

    def test_a_change_uses_one_set_of_settings(self):
        """#77: settings replaced while a change waits for the wall are read once, under
        the lock, so the grid and its slots agree."""
        import threading
        d = self.d
        d.session = mock.Mock()
        d.cameras = [syno.Camera(str(i), f"C{i}", True, True, 1) for i in range(1, 5)]
        d.wall_options = {"grid": (2, 2), "names": [], "linger": 30.0, "waiting": ""}
        shows = []
        d.wall = mock.Mock(is_open=lambda: True, mode="motion", grid=(2, 2), slots=lambda: [None] * 4,
                           generation=1, page=0, pages=1, monitor="DP-1", shown=lambda: [])
        d.wall.show = lambda session, slots, grid, *a, **k: shows.append((len(slots), grid))
        d.wall_lock.acquire()
        worker = threading.Thread(target=d.change_wall, args=("motion",))
        worker.start()
        d.wall_options = {"grid": (1, 1), "names": [], "linger": 30.0, "waiting": ""}   # meanwhile
        d.wall_lock.release()
        worker.join(5)
        self.assertEqual(shows, [(1, (1, 1))])

    def test_an_open_keeps_its_own_monitors(self):
        """#81: a page command that replaces the shared settings while an open waits for
        the wall does not change where the open puts it."""
        import threading
        d = self.d
        d.session = mock.Mock()
        d.cameras = [syno.Camera(str(i), f"C{i}", True, True, 1) for i in range(1, 5)]
        targets = []
        d.wall = mock.Mock(is_open=lambda: True, mode="all", grid=(2, 2), slots=lambda: [None] * 4,
                           generation=1, page=0, pages=1, monitor="DP-1", shown=lambda: [])
        d.wall.show = lambda session, slots, grid, names, *a, **k: targets.append(names)
        d.wall_lock.acquire()
        with mock.patch.object(self.daemon_module.threading, "Thread") as thread:
            d.wall_command({"action": "open", "grid": [2, 2], "monitors": ["HDMI-A-1"]})
            opening = thread.call_args.kwargs
            d.wall_command({"action": "next", "grid": [2, 2], "monitors": ["eDP-1"]})
        worker = threading.Thread(target=opening["target"], args=opening["args"])
        worker.start()
        d.wall_lock.release()
        worker.join(5)
        self.assertEqual(targets, [["HDMI-A-1"]])

    def test_a_newer_open_wins_over_an_older_one_still_waiting(self):
        """#85: opens that reach the wall out of order leave it where the user asked last."""
        import threading
        d = self.d
        d.session = mock.Mock()
        d.cameras = [syno.Camera(str(i), f"C{i}", True, True, 1) for i in range(1, 5)]
        targets = []
        d.wall = mock.Mock(is_open=lambda: True, mode="all", grid=(2, 2), slots=lambda: [None] * 4,
                           generation=1, page=0, pages=1, monitor="B", shown=lambda: [])
        d.wall.show = lambda session, slots, grid, names, *a, **k: targets.append(names)
        with mock.patch.object(self.daemon_module.threading, "Thread") as thread:
            d.wall_command({"action": "open", "grid": [2, 2], "monitors": ["A"]})
            first = thread.call_args.kwargs
            d.wall_command({"action": "open", "grid": [2, 2], "monitors": ["B"]})
            second = thread.call_args.kwargs
            d.wall_command({"action": "next", "grid": [2, 2], "monitors": ["C"]})
            paging = thread.call_args.kwargs
        for job in (second, first, paging):              # the older open comes last
            worker = threading.Thread(target=job["target"], args=job["args"])
            worker.start()
            worker.join(5)
        self.assertEqual(targets, [["B"], ["C"]])         # paging stays in place (relocate off)

    def test_a_signal_closes_the_wall_while_the_main_thread_waits_for_the_nas(self):
        """#78, #82, #84, #88: the handler takes no lock and starts no thread; the stopper
        closes the wall and ends the process while the main thread is still stuck in a NAS
        request (here holding the command queue's lock too). Runs in a child with a
        timeout, in the runtime folder this test made (#86)."""
        import os
        import select
        import signal
        import subprocess
        import sys
        child = textwrap.dedent("""
            import io, os, sys, threading, time
            from pathlib import Path
            from stationeye import daemon
            d = daemon.Daemon(daemon.Out(io.StringIO()), Path(os.environ["XDG_RUNTIME_DIR"]) / "env")
            class Wall:
                def shutdown(self):
                    print("closed", flush=True)
            d.wall = Wall()
            def stuck():
                start = threading.Thread.start
                def no_thread_from_main(thread):     # the handler (main thread) may start no thread
                    if threading.current_thread() is threading.main_thread():
                        raise RuntimeError("thread started on the main thread")
                    start(thread)
                threading.Thread.start = no_thread_from_main
                with d.commands.mutex:           # nor wait for the queue's lock
                    print("waiting", flush=True)
                    time.sleep(60)               # a NAS request that does not answer
            class Session:
                def logout(self):
                    print("logging out", flush=True)
                    time.sleep(60)               # a NAS that never finishes answering
            d.session = Session()
            daemon.LOGOUT_WAIT = 0.5
            d.serve = stuck
            d.run()
            print("main thread returned", flush=True)
        """)
        root = Path(__file__).resolve().parent.parent
        before = set(os.listdir(os.environ["XDG_RUNTIME_DIR"]))
        proc = subprocess.Popen([sys.executable, "-c", child], cwd=root, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        try:
            # Bounded, so a child stuck before it is ready fails the test instead of
            # hanging the suite (#91).
            ready, _, _ = select.select([proc.stdout], [], [], 10)
            self.assertTrue(ready, "the child never got ready")
            self.assertEqual(proc.stdout.readline().strip(), "waiting")
            proc.send_signal(signal.SIGTERM)
            out, err = proc.communicate(timeout=5)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
        # The logout gets its fixed deadline (#94), then the process ends.
        self.assertEqual((proc.returncode, out.split()), (0, ["closed", "logging", "out"]), err)
        self.assertLessEqual(set(os.listdir(os.environ["XDG_RUNTIME_DIR"])) - before, {"env"})


class ClosingTheWall(unittest.TestCase):
    def test_shutdown_waits_for_a_player_being_started(self):
        """#93: a player created but not yet recorded when shutdown() comes is still stopped:
        creation and recording are one step that shutdown() waits for."""
        import threading
        w = wall.Wall()
        inside, gate, made = threading.Event(), threading.Event(), []

        def create():
            inside.set()
            gate.wait(5)                     # the process exists, not yet recorded
            made.append(FakePlayer())
            return made[-1]

        starter = threading.Thread(target=lambda: w._start(create))
        starter.start()
        self.assertTrue(inside.wait(5))
        stopper = threading.Thread(target=w.shutdown)
        stopper.start()
        stopper.join(0.3)
        self.assertTrue(stopper.is_alive())  # waits for the start to finish
        gate.set()
        starter.join(5)
        stopper.join(5)
        self.assertTrue(made[0].stopped)
        with self.assertRaises(RuntimeError):
            w._start(FakePlayer)             # nothing starts after shutdown

    def test_shutdown_does_not_wait_forever_for_a_stuck_start(self):
        import threading
        import time
        w = wall.Wall()
        gate = threading.Event()
        threading.Thread(target=lambda: _raises(lambda: w._start(lambda: gate.wait(5) and FakePlayer())),
                         daemon=True).start()
        time.sleep(0.1)
        started = time.monotonic()
        w.shutdown(wait=0.2)
        self.assertLess(time.monotonic() - started, 2)
        gate.set()


    def test_shutdown_stops_the_players_of_a_change_under_way(self):
        """#90: a page change that has swapped in the new page but not yet stopped the old
        one, or is still starting players, leaves nothing running after shutdown."""
        import threading
        old = [FakePlayer() for _ in range(4)]
        w = wall.Wall()
        w._slots, w._windows, w._players = ["1", "2", "3", "4"], list(old), set(old)
        w.grid, w.mode, w.monitor, w.workspace = (2, 2), "all", "eDP-1", 1
        gate, reached, late = threading.Event(), threading.Event(), []

        def slow_player(*args, **kwargs):
            process = FakePlayer()
            late.append(process)
            reached.set()
            gate.wait(5)                                   # a slow start, mid-change
            return process

        cams = [syno.Camera(str(i), f"C{i}", True, True, 1) for i in range(5, 9)]
        with mock.patch.object(wall, "monitors", lambda: [monitor("eDP-1", focused=True, workspace=1)]), \
             mock.patch.object(wall, "title_bar", lambda: 0), \
             mock.patch.object(wall.live, "stream_url", lambda session, cam: "rtsp://x"), \
             mock.patch.object(wall.live, "open_player", slow_player), \
             mock.patch.object(wall, "place", lambda *a: None):
            errors = []
            worker = threading.Thread(target=lambda: errors.append(
                _raises(lambda: w.show(None, cams, (2, 2), [], "all", relocate=False))))
            worker.start()
            self.assertTrue(reached.wait(5))
            w.shutdown()                                   # the signal arrives now
            gate.set()
            worker.join(5)
        self.assertEqual(errors, [RuntimeError])
        self.assertTrue(all(p.stopped for p in old + late))
        self.assertFalse(w.is_open())


    def test_a_close_cut_short_leaves_the_rest_tracked(self):
        """#84: players are forgotten only after they were stopped, so a close that is cut
        short leaves the others for the next close."""
        players = [FakePlayer() for _ in range(3)]
        players[1].terminate = mock.Mock(side_effect=KeyboardInterrupt)
        w = wall.Wall()
        w._slots, w._windows = ["1", "2", "3"], list(players)
        with self.assertRaises(KeyboardInterrupt):
            w.close()
        self.assertTrue(w.is_open())
        players[1].terminate = lambda: setattr(players[1], "stopped", True)
        self.assertTrue(w.close())
        self.assertTrue(all(p.stopped for p in players))
        self.assertFalse(w.is_open())


def _raises(call):
    try:
        call()
    except Exception as err:
        return type(err)
    return None


class FakePlayer:
    _next = 1000

    def __init__(self, *args, **kwargs):
        FakePlayer._next += 1
        self.pid = FakePlayer._next
        self.stopped = False

    def poll(self):
        return 0 if self.stopped else None

    def terminate(self):
        self.stopped = True


class StaysPut(unittest.TestCase):
    """#71: updates of an open wall keep its monitor and workspace; only the user's own
    open command moves it, together with the windows it keeps."""

    def setUp(self):
        self.screens = [monitor("eDP-1", focused=True, workspace=1), monitor("DP-1", x=1920, workspace=5)]
        self.placed = []
        patches = [
            mock.patch.object(wall, "monitors", lambda: self.screens),
            mock.patch.object(wall, "title_bar", lambda: 0),
            mock.patch.object(wall.live, "stream_url", lambda session, cam: "rtsp://x"),
            mock.patch.object(wall.live, "open_player", FakePlayer),
            mock.patch.object(wall, "start_placeholder", FakePlayer),
            mock.patch.object(wall, "place", lambda pid, workspace, rect: self.placed.append((pid, workspace, rect[0]))),
            mock.patch.object(wall.threading, "Thread",
                              lambda target, args, daemon: mock.Mock(start=lambda: target(*args))),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.wall = wall.Wall()
        self.cams = [syno.Camera(str(i), f"C{i}", True, True, 1) for i in range(1, 5)]

    def focus(self, name, workspace):
        for m in self.screens:
            m["focused"] = m["name"] == name
            m["activeWorkspace"] = {"id": workspace}

    def test_an_update_stays_where_the_wall_is(self):
        self.wall.show(None, [self.cams[0], None, None, None], (2, 2), [], "motion", "w")
        self.assertEqual((self.wall.monitor, self.wall.workspace), ("eDP-1", 1))
        self.focus("DP-1", 7)                                   # the user moved on
        self.placed.clear()
        self.wall.show(None, [self.cams[0], self.cams[1], None, None], (2, 2), [], "motion", "w", relocate=False)
        self.assertEqual((self.wall.monitor, self.wall.workspace), ("eDP-1", 1))
        self.assertEqual([(ws, x < 1920) for _, ws, x in self.placed], [(1, True)])   # only the new one

    def test_the_users_open_moves_every_window(self):
        self.wall.show(None, [self.cams[0], None, None, None], (2, 2), [], "motion", "w")
        self.focus("DP-1", 7)
        self.placed.clear()
        self.wall.show(None, [self.cams[0], None, None, None], (2, 2), [], "motion", "w", relocate=True)
        self.assertEqual((self.wall.monitor, self.wall.workspace), ("DP-1", 7))
        self.assertEqual(len(self.placed), 4)                   # the kept windows move too
        self.assertTrue(all(ws == 7 and x >= 1920 for _, ws, x in self.placed))

    def test_slots_that_do_not_fit_the_grid_start_nothing(self):
        """#77: a mismatch is refused before any player starts."""
        started = []
        with mock.patch.object(wall.live, "open_player", lambda *a, **k: started.append(1) or FakePlayer()):
            with self.assertRaises(RuntimeError):
                self.wall.show(None, [self.cams[0]] * 4, (1, 1), [], "motion", "w")
        self.assertEqual(started, [])
        self.assertFalse(self.wall.is_open())

    def test_an_update_fails_when_the_walls_monitor_is_gone(self):
        self.wall.show(None, [self.cams[0], None, None, None], (2, 2), ["DP-1"], "motion", "w")
        self.screens.pop()
        with self.assertRaises(RuntimeError):
            self.wall.show(None, [None] * 4, (2, 2), [], "motion", "w", relocate=False)


if __name__ == "__main__":
    unittest.main()
