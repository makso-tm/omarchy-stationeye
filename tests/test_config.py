import tempfile
import unittest
from pathlib import Path

from stationeye import config


class ParseHost(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(config.parse_host("nas.lan"), config.Host("nas.lan", 5001))
        self.assertEqual(config.parse_host("https://10.0.0.5:5443/"), config.Host("10.0.0.5", 5443))
        self.assertEqual(config.parse_host("[fd00::5]:5001"), config.Host("fd00::5", 5001))
        self.assertEqual(str(config.parse_host("nas.lan:5001")), "nas.lan")
        self.assertEqual(str(config.parse_host("nas.lan:5443")), "nas.lan:5443")

    def test_rejects(self):
        for bad in ("", "http://nas.lan", "nas lan", "nas.lan:99999", "nas.lan:x", "nas;rm -rf",
                    "<img src=x>", "[fd00::5", "x" * 300):
            with self.subTest(bad=bad), self.assertRaises(config.ConfigError):
                config.parse_host(bad)


class Fingerprint(unittest.TestCase):
    def test_normalize(self):
        raw = "ab" * 32
        self.assertEqual(config.normalize_fingerprint(raw), ":".join(["AB"] * 32))
        self.assertEqual(config.normalize_fingerprint(":".join(["ab"] * 32)), ":".join(["AB"] * 32))
        self.assertEqual(config.normalize_fingerprint("abc"), "")


class RoundTrip(unittest.TestCase):
    def test_save_and_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "env"
            cfg = config.Config(config.parse_host("nas.lan"), [config.parse_host("nas.ts.net:5443")],
                                ":".join(["0F"] * 32), "viewer")
            config.save(cfg, path)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            loaded = config.load(path)
            self.assertEqual(loaded, cfg)
            self.assertTrue(loaded.configured)
            self.assertNotIn("password", path.read_text().lower().replace("# written by stationeye's connect form. secrets are in the keyring, not here.", ""))

    def test_missing_file(self):
        self.assertFalse(config.load(Path("/nonexistent/stationeye/env")).configured)

    def test_bad_pin(self):
        with self.assertRaises(config.ConfigError):
            config.parse("STATIONEYE_HOST=nas\nSTATIONEYE_CERT_SHA256=nope\n")

    def test_comments_and_quotes(self):
        cfg = config.parse('# x\nexport STATIONEYE_HOST="nas.lan"\nSTATIONEYE_USER=\'v\'\n')
        self.assertEqual(str(cfg.host), "nas.lan")
        self.assertEqual(cfg.user, "v")



class Unreadable(unittest.TestCase):
    """#8: a settings file that cannot be read is a ConfigError, not a crash."""

    def test_invalid_utf8(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "env"
            path.write_bytes(b"STATIONEYE_USER=\xff\n")
            with self.assertRaises(config.ConfigError) as ctx:
                config.load(path)
            self.assertIn("UTF-8", str(ctx.exception))

    def test_read_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "env"
            path.mkdir()                      # reading a directory fails with EISDIR
            with self.assertRaises(config.ConfigError):
                config.load(path)


if __name__ == "__main__":
    unittest.main()
