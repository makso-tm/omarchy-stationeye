import unittest

from stationeye import config, live, syno


class FakeSession:
    def __init__(self, host, paths):
        self.host = config.parse_host(host)
        self._paths = paths

    def live_path_list(self, camera_id):
        return self._paths


CAM = syno.Camera("7", "Garden", True, True, 1)


class StreamUrl(unittest.TestCase):
    def test_keeps_lan_address(self):
        s = FakeSession("10.0.0.5", [{"id": "7", "rtspPath": "rtsp://u:p@10.0.0.5:554/Sms=7.unicast"}])
        self.assertEqual(live.stream_url(s, CAM), "rtsp://u:p@10.0.0.5:554/Sms=7.unicast")

    def test_rewrites_to_the_address_in_use(self):
        s = FakeSession("nas.ts.net", [{"id": "7", "rtspPath": "rtsp://u:p@10.0.0.5:554/Sms=7.unicast"}])
        self.assertEqual(live.stream_url(s, CAM), "rtsp://u:p@nas.ts.net:554/Sms=7.unicast")

    def test_rejects_other_schemes(self):
        for bad in ("http://10.0.0.5/x", "", "rtsp://u:p@10.0.0.5/x\nfile:///etc/passwd", "file:///etc/passwd"):
            s = FakeSession("10.0.0.5", [{"id": "7", "rtspPath": bad}])
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                live.stream_url(s, CAM)

    def test_url_never_on_the_command_line(self):
        argv = live.player_argv("Garden · Stationeye")
        self.assertIn("--playlist=-", argv)
        self.assertFalse(any("rtsp://" in a for a in argv))
        self.assertIn("--load-scripts=no", argv)


if __name__ == "__main__":
    unittest.main()


class Concurrent(unittest.TestCase):
    """#10: overlapping requests for one camera start one player."""

    def setUp(self):
        import threading
        from unittest import mock
        from stationeye import live, syno
        self.live, self.syno, self.threading, self.mock = live, syno, threading, mock
        self.players = live.Players()
        self.started = []
        self.gate = threading.Event()
        self.lookups = 0
        self.fail_first = False

        def url(session, camera):
            self.lookups += 1
            self.gate.wait(5)
            if self.fail_first and self.lookups == 1:
                raise RuntimeError("no stream")
            return f"rtsp://x/{camera.id}"

        def start(u, title):
            proc = mock.Mock(pid=1000 + len(self.started))
            proc.poll.return_value = None
            self.started.append(u)
            return proc

        for target, fake in (("stream_url", url), ("open_player", start),
                             ("focus_when_mapped", lambda pid: None), ("focus", lambda pid: None)):
            patcher = mock.patch.object(live, target, side_effect=fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_all(self, cameras):
        errors = []

        def run(cam):
            try:
                self.players.open(None, cam)
            except RuntimeError as err:
                errors.append(str(err))

        threads = [self.threading.Thread(target=run, args=(c,)) for c in cameras]
        for t in threads:
            t.start()
        self.threading.Event().wait(0.2)        # all of them are waiting on the lookup
        self.gate.set()
        for t in threads:
            t.join(5)
        return errors

    def cam(self, cid):
        return self.syno.Camera(cid, f"Cam {cid}", True, True, 1)

    def test_same_camera_starts_one_player(self):
        self.run_all([self.cam("7"), self.cam("7"), self.cam("7")])
        self.assertEqual(self.started, ["rtsp://x/7"])

    def test_different_cameras_open_independently(self):
        self.run_all([self.cam("7"), self.cam("8")])
        self.assertEqual(sorted(self.started), ["rtsp://x/7", "rtsp://x/8"])

    def test_a_failed_opening_frees_the_camera(self):
        self.fail_first = True
        errors = self.run_all([self.cam("7"), self.cam("7")])
        self.assertEqual(errors, ["no stream"])
        self.assertEqual(self.started, ["rtsp://x/7"])     # the waiting request retried
