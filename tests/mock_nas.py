"""A fake Synology NAS with Surveillance Station, for tests.

It speaks the parts of the Web API that Stationeye uses, over TLS on 127.0.0.1 with a
certificate made for the test run, and its state (cameras, events, Home Mode, errors) can be
changed while the daemon talks to it. Needs `openssl` to make the certificate.
"""

from __future__ import annotations

import json
import shutil
import ssl
import subprocess
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

JPEG = b"\xff\xd8\xff\xe0" + b"stationeye-test-still" + b"\xff\xd9"
MP4 = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 4096

APIS = {
    "SYNO.API.Auth": (1, 7),
    "SYNO.SurveillanceStation.Info": (1, 8),
    "SYNO.SurveillanceStation.Camera": (1, 9),
    "SYNO.SurveillanceStation.Event": (1, 5),
    "SYNO.SurveillanceStation.HomeMode": (1, 1),
    "SYNO.SurveillanceStation.Recording": (1, 6),
}


def have_openssl() -> bool:
    return shutil.which("openssl") is not None


def make_cert(directory: Path, name: str = "nas") -> tuple[Path, Path]:
    key, cert = directory / f"{name}.key", directory / f"{name}.crt"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
         "-subj", "/CN=stationeye-test", "-keyout", str(key), "-out", str(cert)],
        check=True, capture_output=True)
    return cert, key


def fingerprint(cert: Path) -> str:
    der = ssl.PEM_cert_to_DER_cert(cert.read_text())
    import hashlib
    digest = hashlib.sha256(der).hexdigest().upper()
    return ":".join(digest[i:i + 2] for i in range(0, 64, 2))


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.user, self.password = "viewer", "secret"
        self.otp_required = False
        self.otp = "123456"
        self.device_ids: set[str] = set()
        self.sids: set[str] = set()
        self.next_sid = 0
        self.cameras = [
            {"id": 7, "newName": "Garden", "status": 1, "enabled": True, "vendor": "Test", "model": "C1"},
            {"id": 8, "newName": "Gate", "status": 1, "enabled": True, "vendor": "Test", "model": "C2"},
        ]
        self.events: list[dict] = []        # newest first, as Surveillance Station lists them
        self.home = False
        self.home_allowed = True
        self.recordings: dict[str, bytes] = {}
        self.cut_short: set[str] = set()            # recordings sent with only half their body
        self.unsized: set[str] = set()              # recordings sent without a Content-Length
        self.snapshots: dict[str, bytes] = {}       # camera id -> JPEG; JPEG otherwise
        self.errors: dict[tuple[str, str], int] = {}   # (api, method) -> error code, once
        self.failing: dict[tuple[str, str], int] = {}  # (api, method) -> error code, until cleared
        self.calls: list[tuple[str, str]] = []
        self.event_offsets: list[int] = []  # offset of each Event.List request
        self.logouts: list[str] = []        # session ids logged out
        self.logout_delay = 0.0

    def add_event(self, event_id: int, camera: int, start: int, recording: bool = True,
                  stop: int = 0, label: int = 258) -> None:
        with self.lock:
            self.events.insert(0, {"eventId": event_id, "cameraId": camera, "trigger_label": [label, 0],
                                   "recording": recording, "startTime": start, "stopTime": stop})

    def end_event(self, event_id: int, stop: int) -> None:
        with self.lock:
            for ev in self.events:
                if ev["eventId"] == event_id:
                    ev["recording"], ev["stopTime"] = False, stop

    def expire_sessions(self) -> None:
        with self.lock:
            self.sids.clear()


class Handler(BaseHTTPRequestHandler):
    server: "MockNas"

    def log_message(self, *args):
        pass

    def answer(self, body: bytes, ctype: str = "application/json", sent: int | None = None,
               sized: bool = True) -> None:
        """Answers with `body`; `sent` bytes of it (all by default), then the connection ends."""
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        if sized:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body[:len(body) if sent is None else sent])

    def ok(self, data=None) -> None:
        self.answer(json.dumps({"success": True, "data": data} if data is not None else {"success": True}).encode())

    def fail(self, code: int) -> None:
        self.answer(json.dumps({"success": False, "error": {"code": code}}).encode())

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        form = {k: v[0] for k, v in urllib.parse.parse_qs(self.rfile.read(length).decode()).items()}
        state = self.server.state
        api, method = form.get("api", ""), form.get("method", "")
        state.calls.append((api, method))
        if self.path == "/webapi/query.cgi":
            return self.ok({name: {"minVersion": lo, "maxVersion": hi, "path": "entry.cgi"}
                            for name, (lo, hi) in APIS.items()})
        with state.lock:
            code = state.errors.pop((api, method), None) or state.failing.get((api, method))
        if code is not None:
            return self.fail(code)
        if api == "SYNO.API.Auth":
            return self.auth(form, method)
        if form.get("_sid") not in state.sids:
            return self.fail(119)
        handler = getattr(self, f"{api.rsplit('.', 1)[-1]}_{method}", None)
        if handler is None:
            return self.fail(103)
        return handler(form)

    # ---------------------------------------------------------------- APIs

    def auth(self, form, method):
        state = self.server.state
        if method == "logout":
            if state.logout_delay:
                time.sleep(state.logout_delay)
            state.logouts.append(form.get("_sid", ""))
            state.sids.discard(form.get("_sid"))
            return self.ok()
        if form.get("account") != state.user or form.get("passwd") != state.password:
            return self.fail(400)
        did = ""
        if state.otp_required and form.get("device_id") not in state.device_ids:
            if not form.get("otp_code"):
                return self.fail(403)
            if form.get("otp_code") != state.otp:
                return self.fail(404)
            if form.get("enable_device_token") == "yes":
                did = f"device-{len(state.device_ids) + 1}"
                state.device_ids.add(did)
        with state.lock:
            state.next_sid += 1
            sid = f"sid-{state.next_sid}"
            state.sids.add(sid)
        return self.ok({"sid": sid, **({"did": did} if did else {})})

    def Info_GetInfo(self, form):
        return self.ok({"version": {"major": 9, "minor": 3, "build": "1"}, "hostname": "mock"})

    def Camera_List(self, form):
        return self.ok({"cameras": self.server.state.cameras})

    def Camera_GetSnapshot(self, form):
        still = self.server.state.snapshots.get(form.get("id", ""), JPEG)
        return self.answer(still, "image/jpeg")

    def Camera_GetLiveViewPath(self, form):
        cam = form.get("idList", "")
        return self.ok([{"id": int(cam), "rtspPath": f"rtsp://stream:key@127.0.0.1:554/{cam}"}])

    def Event_List(self, form):
        limit = int(form.get("limit", 30))
        offset = int(form.get("offset", 0))
        with self.server.state.lock:
            self.server.state.event_offsets.append(offset)
            page = self.server.state.events[offset:offset + limit]
            return self.ok({"events": [dict(e) for e in page]})

    def HomeMode_GetInfo(self, form):
        return self.ok({"on": self.server.state.home})

    def HomeMode_Switch(self, form):
        state = self.server.state
        if not state.home_allowed:
            return self.fail(105)
        state.home = form.get("on") == "true"
        return self.ok()

    def Recording_Download(self, form):
        data = self.server.state.recordings.get(form.get("id", ""))
        if data is None:
            return self.fail(117)
        rid = form.get("id", "")
        state = self.server.state
        return self.answer(data, "video/mpeg4", sent=len(data) // 2 if rid in state.cut_short else None,
                           sized=rid not in state.unsized)


class MockNas(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, cert: Path, key: Path, port: int = 0):
        super().__init__(("127.0.0.1", port), Handler)
        self.state = State()
        self.use_cert(cert, key)
        self._thread: threading.Thread | None = None

    def use_cert(self, cert: Path, key: Path) -> None:
        """Present another certificate from the next connection on."""
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        self.context = context

    def get_request(self):
        sock, addr = self.socket.accept()
        return self.context.wrap_socket(sock, server_side=True), addr

    def handle_error(self, request, client_address):
        pass   # clients that hang up mid-handshake (certificate checks) are expected

    @property
    def port(self) -> int:
        return self.server_address[1]

    def start(self) -> "MockNas":
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self.shutdown()
        self.server_close()


def temp_cert() -> tuple[tempfile.TemporaryDirectory, Path, Path]:
    tmp = tempfile.TemporaryDirectory()
    cert, key = make_cert(Path(tmp.name))
    return tmp, cert, key
