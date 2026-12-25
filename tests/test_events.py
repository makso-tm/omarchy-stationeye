import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from stationeye import daemon, net, notify, syno


def raw(event_id, camera, label, recording, start=1_000, stop=0):
    return {"eventId": event_id, "cameraId": camera, "trigger_label": [label, 0],
            "recording": recording, "startTime": start, "stopTime": stop}


class Parse(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(syno.parse_event(raw(1, 7, 258, True)).kind, "motion")
        self.assertEqual(syno.parse_event(raw(1, 7, 2, True)).kind, "motion")
        self.assertEqual(syno.parse_event(raw(1, 7, 1, True)).kind, "continuous")
        self.assertEqual(syno.parse_event(raw(1, 7, 257, False)).kind, "continuous")
        self.assertEqual(syno.parse_event(raw(1, 7, 4, False)).kind, "event")

    def test_times_and_state(self):
        ev = syno.parse_event(raw(5, 7, 258, False, start=100, stop=130))
        self.assertEqual((ev.id, ev.camera, ev.start, ev.end, ev.recording), ("5", "7", 100_000, 130_000, False))
        self.assertEqual(syno.parse_event(raw(5, 7, 258, True, start=100, stop=130)).end, 0)

    def test_rejects_garbage(self):
        for bad in (None, [], {"eventId": "x", "cameraId": 7}, {"eventId": 1}):
            self.assertIsNone(syno.parse_event(bad))


class Polling(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        patcher = mock.patch.dict("os.environ", {"XDG_RUNTIME_DIR": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)
        self.stream = io.StringIO()
        self.d = daemon.Daemon(daemon.Out(self.stream), Path(self.tmp.name) / "env")
        self.d.session = mock.Mock()
        self.d.cameras = [syno.Camera("7", "Gate", True, True, 1), syno.Camera("8", "Garden", True, True, 1)]
        self.alerts = []
        self.d.alert = lambda ev: self.alerts.append(ev.id)

    def poll(self, *events, older=None):
        """One check: `events` is the newest page; `older` the pages further back, as the
        NAS would send them, or an exception the NAS answers with when asked for them."""
        pages = {0: list(events)}
        at = len(events)
        for older_page in older if isinstance(older, list) else []:
            pages[at] = older_page
            at += len(older_page)

        def page(limit, offset=0):
            if offset and isinstance(older, Exception):
                raise older
            raw_page = pages.get(offset, [])
            return [syno.parse_event(r) for r in raw_page], len(raw_page)

        self.d.session.events_page.side_effect = page
        self.d.poll_events()

    def events(self):
        return [m for m in map(json.loads, self.stream.getvalue().splitlines()) if m["t"] == "event"]

    def test_first_poll_only_seeds_newest(self):
        page = [raw(100 + i, 7, 258, False, start=2000 - i, stop=2010 - i) for i in range(30)]
        page.insert(0, raw(200, 8, 258, True, start=2100))
        page.append(raw(50, 7, 1, False, start=10, stop=310))
        self.poll(*page)
        sent = self.events()
        self.assertEqual(self.alerts, [])
        self.assertTrue(all(m["seed"] for m in sent))
        ids = {m["id"] for m in sent}
        self.assertIn("200", ids)                       # still recording
        self.assertIn("100", ids)                       # the newest finished one
        self.assertNotIn("129", ids)                    # older than the newest 20
        self.assertNotIn("50", ids)                     # continuous recording
        self.assertEqual(len(ids), daemon.HISTORY)

    def test_new_motion_alerts_and_ends(self):
        self.poll(raw(1, 7, 1, True))
        self.poll(raw(2, 7, 258, True, start=2000), raw(1, 7, 1, True))
        self.assertEqual(self.alerts, ["2"])
        self.assertEqual(self.events()[-1]["phase"], "start")
        self.poll(raw(2, 7, 258, False, start=2000, stop=2030), raw(1, 7, 1, True))
        last = self.events()[-1]
        self.assertEqual((last["phase"], last["id"], last["end"]), ("end", "2", 2_030_000))
        self.assertEqual(self.alerts, ["2"])            # no second alert

    def test_running_event_that_drops_off_the_page_ends(self):
        self.poll(raw(2, 7, 258, True))
        self.poll(raw(3, 8, 1, True))
        self.assertEqual(self.events()[-1]["phase"], "end")

    # #44: a full newest page that leaves out a running recording only means newer ones
    # pushed it down. Continuous recordings from camera 8 fill the pages here.
    @staticmethod
    def filler(first, count):
        return [raw(first + i, 8, 1, False, start=5000 - i, stop=5001 - i) for i in range(count)]

    def ends(self, event_id="2"):
        return [m for m in self.events() if m["id"] == event_id and m["phase"] == "end"]

    def test_running_recording_pushed_down_stays_running(self):
        self.poll(raw(2, 7, 258, True))
        self.poll(*self.filler(1000, daemon.EVENT_PAGE), older=[[raw(2, 7, 258, True)]])
        self.assertEqual(self.ends(), [])
        self.assertTrue(self.d.known["2"].recording)
        offsets = [c.args[1] if len(c.args) > 1 else 0
                   for c in self.d.session.events_page.call_args_list[1:]]
        self.assertEqual(offsets, [0, daemon.EVENT_PAGE])
        # The next check finds it there again: still running, still no end.
        self.poll(*self.filler(1000, daemon.EVENT_PAGE), older=[[raw(2, 7, 258, True)]])
        self.assertEqual(self.ends(), [])

    def test_pushed_down_recording_ends_once_with_the_nas_end_time(self):
        self.poll(raw(2, 7, 258, True))
        finished = raw(2, 7, 258, False, start=1000, stop=1500)
        self.poll(*self.filler(1000, daemon.EVENT_PAGE), older=[[finished]])
        [end] = self.ends()
        self.assertEqual(end["end"], 1_500_000)
        self.poll(*self.filler(1000, daemon.EVENT_PAGE), older=[[finished]])
        self.assertEqual(len(self.ends()), 1)

    def test_running_recording_stays_while_older_pages_fail(self):
        self.poll(raw(2, 7, 258, True))
        self.poll(*self.filler(1000, daemon.EVENT_PAGE), older=syno.ApiError("SYNO.SurveillanceStation.Event", 117, "busy"))
        self.assertEqual(self.ends(), [])
        self.assertTrue(self.d.known["2"].recording)

    def test_running_recording_missing_from_the_whole_list_ends(self):
        self.poll(raw(2, 7, 258, True))
        self.poll(*self.filler(1000, daemon.EVENT_PAGE), older=[self.filler(2000, 5)])
        self.assertEqual(len(self.ends()), 1)
        self.assertFalse(self.d.known["2"].recording)

    def test_running_recording_beyond_the_pages_looked_through_ends(self):
        self.poll(raw(2, 7, 258, True))
        older = [self.filler(2000 + n * daemon.OLDER_PAGE, daemon.OLDER_PAGE)
                 for n in range(daemon.OLDER_PAGES + 1)]
        self.poll(*self.filler(1000, daemon.EVENT_PAGE), older=older)
        self.assertEqual(len(self.ends()), 1)
        # The first check, then the newest page and OLDER_PAGES older ones.
        self.assertEqual(self.d.session.events_page.call_count, 2 + daemon.OLDER_PAGES)


    def test_running_recording_outlives_the_history_limit(self):
        # #50: a running recording, confirmed further back, stays tracked while newer
        # events fill the history past KNOWN_EVENTS, and still gets its one end.
        self.poll(raw(2, 7, 258, True))
        for i in range(daemon.KNOWN_EVENTS):
            self.d.known[str(10_000 + i)] = syno.Event(str(10_000 + i), "7", "motion", 2000, 2001, False)
        self.poll(*self.filler(1000, daemon.EVENT_PAGE), older=[[raw(2, 7, 258, True)]])
        self.assertIn("2", self.d.known)
        # Running recordings do not count against the limit of finished ones (#56).
        self.assertEqual(sum(1 for ev in self.d.known.values() if not ev.recording), daemon.KNOWN_EVENTS)
        finished = raw(2, 7, 258, False, start=1000, stop=1500)
        self.poll(*self.filler(1000, daemon.EVENT_PAGE), older=[[finished]])
        [end] = self.ends()
        self.assertEqual(end["end"], 1_500_000)

    def test_finished_event_on_the_page_is_not_trimmed_while_running_ones_fill_it(self):
        # With KNOWN_EVENTS running recordings tracked, a new finished event on the page
        # must not be forgotten and reported again on the next check.
        for i in range(daemon.KNOWN_EVENTS):
            self.d.known[str(10_000 + i)] = syno.Event(str(10_000 + i), "7", "motion", 2000, 0, True)
        self.d.seeded = True
        running = [raw(10_000 + i, 7, 258, True, start=2) for i in range(daemon.KNOWN_EVENTS)]
        page = [raw(3, 8, 258, False, start=3000, stop=3010)] + running[:daemon.EVENT_PAGE - 1]
        older = [running[daemon.EVENT_PAGE - 1:][n:n + daemon.OLDER_PAGE]
                 for n in range(0, daemon.KNOWN_EVENTS, daemon.OLDER_PAGE)]
        self.poll(*page, older=older)
        self.poll(*page, older=older)
        self.assertEqual(len(self.ends("3")), 1)
        self.assertIn("3", self.d.known)

    def test_finished_event_pushed_off_the_page_can_still_be_played(self):
        # #56: with KNOWN_EVENTS running recordings tracked, a finished event pushed off the
        # newest page by continuous recordings stays, so the panel can still play it.
        for i in range(daemon.KNOWN_EVENTS):
            self.d.known[str(10_000 + i)] = syno.Event(str(10_000 + i), "7", "motion", 2000, 0, True)
        self.d.seeded = True
        running = [raw(10_000 + i, 7, 258, True, start=2) for i in range(daemon.KNOWN_EVENTS)]
        older = [running[n:n + daemon.OLDER_PAGE] for n in range(0, daemon.KNOWN_EVENTS, daemon.OLDER_PAGE)]
        self.poll(raw(3, 8, 258, False, start=3000, stop=3010), *self.filler(1000, daemon.EVENT_PAGE - 1),
                  older=older)
        self.poll(*self.filler(2000, daemon.EVENT_PAGE), older=older)     # 3 is off the page now
        self.assertIn("3", self.d.known)
        with mock.patch("threading.Thread"):
            self.d.play({"event": "3"})
        self.assertNotIn("Unknown event", self.stream.getvalue())

    def test_oldest_finished_events_are_forgotten_first_but_not_those_the_panel_offers(self):
        for i in range(daemon.KNOWN_EVENTS + 30):
            self.d.known[str(20_000 + i)] = syno.Event(str(20_000 + i), "7", "motion", 1000 + i, 1001 + i, False)
        # The newest finished events by time were inserted first, as a late seed would.
        newest = [str(30_000 + i) for i in range(daemon.PANEL_HISTORY)]
        newest_events = {k: syno.Event(k, "8", "motion", 9000 + i, 9001 + i, False) for i, k in enumerate(newest)}
        self.d.known = {**newest_events, **self.d.known}
        self.d.trim_known(set())
        finished = [k for k, ev in self.d.known.items() if not ev.recording]
        self.assertEqual(len(finished), daemon.KNOWN_EVENTS)
        self.assertTrue(all(k in self.d.known for k in newest))
        self.assertNotIn("20000", self.d.known)          # the oldest by time went
        self.assertIn(str(20_000 + daemon.KNOWN_EVENTS + 29), self.d.known)

    def test_certificate_change_on_an_older_page_stops_like_on_the_first(self):
        self.poll(raw(2, 7, 258, True))
        self.poll(*self.filler(1000, daemon.EVENT_PAGE), older=net.CertMismatch("ab" * 32))
        self.assertIsNone(self.d.session)
        self.assertEqual(self.d.next_events, float("inf"))
        self.assertEqual(self.d.next_refresh, float("inf"))
        statuses = [m for m in map(json.loads, self.stream.getvalue().splitlines()) if m["t"] == "status"]
        self.assertEqual(statuses[-1]["state"], "cert")
        self.assertEqual(self.ends(), [])


class Filtering(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        patcher = mock.patch.dict("os.environ", {"XDG_RUNTIME_DIR": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)
        self.d = daemon.Daemon(daemon.Out(io.StringIO()), Path(self.tmp.name) / "env")
        self.ev = syno.Event("9", "7", "motion", 1000, 0, True)

    def started(self):
        with mock.patch("threading.Thread") as thread:
            self.d.alert(self.ev)
        return thread.called

    def test_alerts_by_default(self):
        self.assertTrue(self.started())

    def test_muted_silenced_or_off(self):
        self.d.set_alerts({"muted": ["7"]})
        self.assertFalse(self.started())
        self.d.set_alerts({"silenced": True})
        self.assertFalse(self.started())
        self.d.set_alerts({"desktop": False})
        self.assertFalse(self.started())

    def test_labels_and_bad_ids(self):
        self.d.set_alerts({"labels": {"motion": "Pohyb", "event": 5}, "muted": ["7", "../x", 8]})
        self.assertEqual(self.d.labels["motion"], "Pohyb")
        self.assertEqual(self.d.labels["event"], "Event")
        self.assertEqual(self.d.muted, {"7", "8"})
        # As many ids as the panel sends (Alerts.js DAEMON_MUTES), no more (#51).
        ids = [str(i) for i in range(daemon.MAX_MUTED + 5)]
        self.d.set_alerts({"muted": ids})
        self.assertEqual(self.d.muted, set(ids[:daemon.MAX_MUTED]))
        alerts_js = (Path(__file__).parent.parent / "Alerts.js").read_text()
        self.assertIn(f"var DAEMON_MUTES = {daemon.MAX_MUTED}\n", alerts_js)


class NewCameraMutes(unittest.TestCase):
    """#56: a camera new to the list may be muted beyond the ids the panel sent; its alert
    waits until the panel answers the new list."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        patcher = mock.patch.dict("os.environ", {"XDG_RUNTIME_DIR": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)
        self.stream = io.StringIO()
        self.d = daemon.Daemon(daemon.Out(self.stream), Path(self.tmp.name) / "env")
        self.d.session = mock.Mock()
        self.d.session.home_mode.return_value = False
        self.d.cameras = [syno.Camera("7", "Gate", True, True, 1)]
        self.d.cameras_rev = 1
        self.d.set_alerts({"muted": [str(i) for i in range(1000, 2000)], "camerasRev": 1})   # 1000 others
        self.notified = []

    def alert_started(self, ev):
        with mock.patch("threading.Thread") as thread:
            self.d.alert(ev)
        if thread.called:
            self.notified.append(ev.id)

    def return_camera_9_with_motion(self):
        self.d.session.cameras.return_value = [syno.Camera("7", "Gate", True, True, 1),
                                               syno.Camera("9", "Shed", True, True, 1)]
        self.d.refresh()                                     # the same loop pass ...
        self.alert_started(syno.Event("50", "9", "motion", 1000, 0, True))   # ... as its event

    def test_a_muted_returning_camera_raises_no_alert(self):
        self.return_camera_9_with_motion()
        self.assertEqual(self.notified, [])
        rev = json.loads(self.stream.getvalue().splitlines()[-1])["rev"]
        with mock.patch("threading.Thread") as thread:
            self.d.set_alerts({"muted": ["9"] + [str(i) for i in range(1000, 1999)], "camerasRev": rev})
        self.assertFalse(thread.called)
        self.assertEqual(self.d.deferred, [])

    def test_an_answer_for_an_older_list_does_not_release_it(self):
        self.return_camera_9_with_motion()
        with mock.patch("threading.Thread") as thread:
            self.d.set_alerts({"muted": [], "camerasRev": 1})     # sent before the new list
        self.assertFalse(thread.called)
        self.assertEqual(len(self.d.deferred), 1)

    def test_an_unmuted_camera_alerts_once_the_panel_answers(self):
        self.return_camera_9_with_motion()
        rev = self.d.cameras_rev
        with mock.patch("threading.Thread") as thread:
            self.d.set_alerts({"muted": [], "camerasRev": rev})
        self.assertTrue(thread.called)

    def test_without_an_answer_it_alerts_after_a_while(self):
        self.return_camera_9_with_motion()
        self.d.next_refresh = self.d.next_events = float("inf")
        self.d.unconfirmed_until = 0                          # the wait is over
        with mock.patch("threading.Thread") as thread:
            self.d.tick()
        self.assertTrue(thread.called)

    def test_known_cameras_alert_at_once(self):
        self.return_camera_9_with_motion()
        self.alert_started(syno.Event("51", "7", "motion", 1000, 0, True))
        self.assertEqual(self.notified, ["51"])


class Notification(unittest.TestCase):
    def test_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            n = notify.Notifier(Path(tmp))
            image = Path(tmp) / "9.jpg"
            image.write_bytes(b"\xff\xd8")
            argv = n.command("9", "7", "Motion · <b>Gate</b>", "22:01:02", str(image))
            self.assertIn('--hint=string:omarchy-exec-argv:["omarchy-shell", "io.github.makso-tm.stationeye", "live", "7"]', argv)
            self.assertIn(f"--hint=string:image-path:{image}", argv)
            self.assertEqual(argv[-3:], ["--", "Motion · &lt;b&gt;Gate&lt;/b&gt;", "22:01:02"])
            # Images outside the event folder are dropped.
            self.assertFalse(any("image-path" in a for a in n.command("9", "7", "t", "b", "/etc/passwd")))
            with self.assertRaises(ValueError):
                n.command("9", "7; rm", "t", "b")


if __name__ == "__main__":
    unittest.main()
