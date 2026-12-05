import json
import unittest
from unittest import mock

from stationeye import config, net, syno


def resp(data, ctype="application/json"):
    return net.Response(200, ctype, json.dumps(data).encode() if not isinstance(data, bytes) else data)


INFO = {"success": True, "data": {
    "SYNO.API.Auth": {"minVersion": 1, "maxVersion": 7, "path": "entry.cgi"},
    "SYNO.SurveillanceStation.Info": {"minVersion": 1, "maxVersion": 8, "path": "entry.cgi"},
    "SYNO.SurveillanceStation.Camera": {"minVersion": 1, "maxVersion": 9, "path": "entry.cgi"},
    "SYNO.SurveillanceStation.Event": {"minVersion": 1, "maxVersion": 5, "path": "entry.cgi"},
}}


class Session(unittest.TestCase):
    def session(self):
        return syno.Session([config.parse_host("nas.lan")], ":".join(["AA"] * 32), "viewer", "pw")

    def test_login_posts_the_password_in_the_body(self):
        calls = []

        def request(host, pin, method, path, body=None, headers=None, timeout=0, limit=0):
            calls.append((method, path, body))
            if path.endswith("query.cgi"):
                return resp(INFO)
            return resp({"success": True, "data": {"sid": "S"}})

        s = self.session()
        with mock.patch.object(net, "request", side_effect=request):
            s.login()
        self.assertEqual(s.sid, "S")
        method, path, body = calls[-1]
        self.assertEqual((method, path), ("POST", "/webapi/entry.cgi"))
        self.assertIn(b"passwd=pw", body)
        self.assertIn(b"version=6", body)

    def test_auth_errors(self):
        def request(host, pin, method, path, body=None, headers=None, **kw):
            if path.endswith("query.cgi"):
                return resp(INFO)
            return resp({"success": False, "error": {"code": 403}})

        s = self.session()
        with mock.patch.object(net, "request", side_effect=request), self.assertRaises(syno.AuthError) as ctx:
            s.login()
        self.assertTrue(ctx.exception.needs_otp)

    def test_relogin_on_expired_session(self):
        answers = [resp(INFO), resp({"success": True, "data": {"sid": "A"}}),
                   resp({"success": False, "error": {"code": 119}}),
                   resp(INFO), resp({"success": True, "data": {"sid": "B"}}),
                   resp({"success": True, "data": {"cameras": [
                       {"id": 7, "newName": "Garden", "status": 1, "enabled": True},
                       {"id": 8, "newName": "Gate", "status": 3, "enabled": True},
                       {"id": 9, "name": "Off", "status": 7, "enabled": False}]}})]
        s = self.session()
        with mock.patch.object(net, "request", side_effect=answers):
            cams = s.cameras()
        self.assertEqual(s.sid, "B")
        self.assertEqual([(c.id, c.name, c.online, c.enabled) for c in cams],
                         [("7", "Garden", True, True), ("8", "Gate", False, True), ("9", "Off", False, False)])

    def test_no_surveillance_station(self):
        info = {"success": True, "data": {"SYNO.API.Auth": INFO["data"]["SYNO.API.Auth"]}}
        s = self.session()
        with mock.patch.object(net, "request", return_value=resp(info)), self.assertRaises(net.NetError):
            s.login()


if __name__ == "__main__":
    unittest.main()
