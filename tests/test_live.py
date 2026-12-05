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
