"""A small client for the DSM and Surveillance Station Web API.

Every call is a form POST to /webapi/<path>, so the password never ends up in a URL or
a web server log. The session id travels as `_sid`.
"""

from __future__ import annotations

import json
import threading
import urllib.parse
from dataclasses import dataclass

from . import net
from .config import Host

DEVICE_NAME = "Stationeye"

# The versions this client was written against; the NAS may offer newer ones.
WANTED = {
    "SYNO.API.Auth": 6,
    "SYNO.SurveillanceStation.Info": 8,
    "SYNO.SurveillanceStation.Camera": 9,
    "SYNO.SurveillanceStation.Event": 5,
}
# Used when the NAS has them; Stationeye works without.
OPTIONAL = {
    "SYNO.SurveillanceStation.HomeMode": 1,
    "SYNO.SurveillanceStation.Recording": 6,
}
HOME_MODE = "SYNO.SurveillanceStation.HomeMode"
RECORDING = "SYNO.SurveillanceStation.Recording"

# Codes every API shares.
COMMON_ERRORS = {
    100: "unknown error",
    101: "invalid parameter",
    102: "the API does not exist",
    103: "the method does not exist",
    104: "this API version is not supported",
    105: "the account has no permission for this",
    106: "the session timed out",
    107: "the session was interrupted by another login",
    119: "the session is not valid",
}
SESSION_ERRORS = {106, 107, 119}

AUTH_ERRORS = {
    400: "wrong user name or password",
    401: "the account is disabled",
    402: "the account may not use Surveillance Station",
    403: "a 2-step verification code is required",
    404: "the 2-step verification code is wrong",
    406: "DSM requires 2-step verification for this account; set it up in DSM first",
    407: "DSM has blocked this computer's address after failed logins",
    408: "the password has expired",
    409: "the password has expired",
    410: "the password must be changed in DSM first",
}
OTP_REQUIRED = 403
OTP_WRONG = 404


class ApiError(RuntimeError):
    def __init__(self, api: str, code: int, message: str):
        super().__init__(message)
        self.api = api
        self.code = code


class AuthError(ApiError):
    """The NAS refused the login itself (not a network problem)."""

    @property
    def needs_otp(self) -> bool:
        return self.code in (OTP_REQUIRED, OTP_WRONG)


@dataclass
class Camera:
    id: str
    name: str
    enabled: bool
    online: bool
    status: int
    model: str = ""

    def to_json(self) -> dict:
        return {"id": self.id, "name": self.name, "enabled": self.enabled,
                "online": self.online, "status": self.status, "model": self.model}


# Camera.List `status`: 1 normal; anything else means no picture right now
# (disconnected, disabled, unauthorized, RTSP error, …).
CAMERA_OK = {1}

# Event.List `trigger_label[0]`: the low byte says what started the recording
# (1 continuous, 2 motion); 0x100 is set on recordings split around another one.
TRIGGER_CONTINUOUS = 1
TRIGGER_MOTION = 2


@dataclass
class Event:
    """A recording Surveillance Station started, as Event.List reports it."""
    id: str
    camera: str
    kind: str          # motion | event | continuous
    start: int         # epoch ms
    end: int           # epoch ms; 0 while it is still recording
    recording: bool

    @property
    def alerting(self) -> bool:
        return self.kind != "continuous"


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def parse_event(raw) -> Event | None:
    if not isinstance(raw, dict):
        return None
    event_id = _int(raw.get("eventId", raw.get("id")), -1)
    camera = _int(raw.get("cameraId"), -1)
    if event_id < 0 or camera < 0:
        return None
    labels = raw.get("trigger_label")
    trigger = _int(labels[0]) if isinstance(labels, list) and labels else 0
    low = trigger & 0xFF
    kind = "continuous" if low in (0, TRIGGER_CONTINUOUS) else ("motion" if low == TRIGGER_MOTION else "event")
    recording = raw.get("recording") is True
    start = _int(raw.get("startTime")) * 1000
    stop = _int(raw.get("stopTime")) * 1000
    return Event(str(event_id), str(camera), kind, start, 0 if recording else max(stop, start), recording)


def _text(value, limit: int = 120) -> str:
    return str(value if value is not None else "").replace("\n", " ").strip()[:limit]


class Session:
    """A logged-in session against one NAS, reachable at any of `hosts`.

    Thread-safe: the daemon fetches snapshots on a worker while commands run.
    """

    def __init__(self, hosts: list[Host], pin: str, user: str, password: str,
                 device_id: str = "", timeout: float = net.TIMEOUT):
        self.hosts = list(hosts)
        self.pin = pin
        self.user = user
        self.password = password
        self.device_id = device_id
        self.timeout = timeout
        self.host: Host | None = None      # the address that answered last
        self.sid = ""
        self.versions: dict[str, tuple[int, str]] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------ transport

    def _post(self, host: Host, path: str, params: dict, limit: int = net.MAX_JSON,
              timeout: float | None = None) -> net.Response:
        body = urllib.parse.urlencode(params).encode()
        return net.request(host, self.pin, "POST", f"/webapi/{path}", body,
                           {"Content-Type": "application/x-www-form-urlencoded"},
                           timeout=timeout or self.timeout, limit=limit)

    @staticmethod
    def _json(api: str, resp: net.Response) -> dict:
        if resp.status != 200:
            raise net.NetError(f"{api}: HTTP {resp.status}")
        try:
            data = json.loads(resp.body)
        except ValueError:
            raise net.NetError(f"{api}: the NAS did not answer with JSON") from None
        if not isinstance(data, dict):
            raise net.NetError(f"{api}: unexpected answer")
        return data

    @staticmethod
    def _error(api: str, data: dict) -> ApiError:
        error = data.get("error") if isinstance(data.get("error"), dict) else {}
        code = int(error.get("code", 100) or 100) if str(error.get("code", "")).lstrip("-").isdigit() else 100
        if api == "SYNO.API.Auth" and code in AUTH_ERRORS:
            return AuthError(api, code, AUTH_ERRORS[code])
        return ApiError(api, code, f"{api}: {COMMON_ERRORS.get(code, f'error {code}')}")

    # ------------------------------------------------------------ discovery

    def _discover(self, host: Host) -> None:
        resp = self._post(host, "query.cgi", {
            "api": "SYNO.API.Info", "version": 1, "method": "query",
            "query": ",".join([*WANTED, *OPTIONAL]),
        })
        data = self._json("SYNO.API.Info", resp)
        if not data.get("success"):
            raise self._error("SYNO.API.Info", data)
        apis = data.get("data") or {}
        versions = {}
        for name, wanted in [*WANTED.items(), *OPTIONAL.items()]:
            info = apis.get(name)
            if not isinstance(info, dict):
                if name in OPTIONAL:
                    continue
                if name == "SYNO.API.Auth":
                    raise net.NetError("this does not look like a Synology NAS")
                raise net.NetError("Surveillance Station is not installed or not running")
            low, high = int(info.get("minVersion", 1)), int(info.get("maxVersion", 1))
            version = max(low, min(high, wanted))
            path = str(info.get("path") or "entry.cgi")
            if not path.replace(".", "").replace("_", "").isalnum():
                raise net.NetError(f"{name}: unexpected API path")
            versions[name] = (version, path)
        self.versions = versions

    # ------------------------------------------------------------ login

    def login(self, otp: str = "", remember_device: bool = False) -> str:
        """Logs in at the first address that answers. Returns the new 2FA device id when the
        NAS hands one out (remember_device with a code), else ""."""
        errors = []
        for host in self.hosts:
            try:
                self._discover(host)
                return self._login_at(host, otp, remember_device)
            except net.CertMismatch:
                raise
            except net.NetError as err:
                errors.append(f"{host}: {err}")
        raise net.NetError("; ".join(errors) or "no address to try")

    def _login_at(self, host: Host, otp: str, remember_device: bool) -> str:
        version, path = self.versions["SYNO.API.Auth"]
        params = {
            "api": "SYNO.API.Auth", "version": version, "method": "login",
            "account": self.user, "passwd": self.password,
            "session": "SurveillanceStation", "format": "sid",
        }
        if otp:
            params["otp_code"] = otp
            if remember_device:
                params["enable_device_token"] = "yes"
                params["device_name"] = DEVICE_NAME
        elif self.device_id:
            params["device_id"] = self.device_id
            params["device_name"] = DEVICE_NAME
        data = self._json("SYNO.API.Auth", self._post(host, path, params))
        if not data.get("success"):
            raise self._error("SYNO.API.Auth", data)
        result = data.get("data") or {}
        sid = str(result.get("sid") or "")
        if not sid:
            raise net.NetError("the NAS accepted the login but returned no session")
        with self._lock:
            self.sid = sid
            self.host = host
        return str(result.get("did") or result.get("device_id") or "")

    def logout(self) -> None:
        if not self.sid or not self.host or "SYNO.API.Auth" not in self.versions:
            return
        version, path = self.versions["SYNO.API.Auth"]
        try:
            self._post(self.host, path, {"api": "SYNO.API.Auth", "version": version,
                                         "method": "logout", "session": "SurveillanceStation",
                                         "_sid": self.sid}, timeout=3)
        except net.NetError:
            pass
        self.sid = ""

    # ------------------------------------------------------------ calls

    def _params(self, api: str, method: str, params: dict) -> tuple[str, dict]:
        version, path = self.versions[api]
        return path, {"api": api, "version": version, "method": method, "_sid": self.sid, **params}

    def call(self, api: str, method: str, **params) -> dict:
        """A JSON call; logs in again once if the session expired."""
        for attempt in (1, 2):
            if not self.sid or not self.host:
                self.login()
            path, full = self._params(api, method, params)
            data = self._json(api, self._post(self.host, path, full))
            if data.get("success"):
                result = data.get("data")
                return result if isinstance(result, dict) else {}
            err = self._error(api, data)
            if err.code in SESSION_ERRORS and attempt == 1:
                self.sid = ""
                continue
            raise err
        raise AssertionError("unreachable")

    def binary(self, api: str, method: str, limit: int = net.MAX_IMAGE, **params) -> net.Response:
        """A call that answers with a file (a snapshot); JSON means an error."""
        for attempt in (1, 2):
            if not self.sid or not self.host:
                self.login()
            path, full = self._params(api, method, params)
            resp = self._post(self.host, path, full, limit=limit)
            if resp.status == 200 and not resp.content_type.startswith(("application/json", "text/")):
                return resp
            data = self._json(api, resp)
            err = self._error(api, data)
            if err.code in SESSION_ERRORS and attempt == 1:
                self.sid = ""
                continue
            raise err
        raise AssertionError("unreachable")

    # ------------------------------------------------------------ Surveillance Station

    def info(self) -> dict:
        data = self.call("SYNO.SurveillanceStation.Info", "GetInfo")
        return {"version": _version(data.get("version")), "hostname": _text(data.get("hostname"), 64)}

    def cameras(self) -> list[Camera]:
        data = self.call("SYNO.SurveillanceStation.Camera", "List", basic="true", privCamType=1)
        out = []
        for raw in (data.get("cameras") or [])[:64]:
            if not isinstance(raw, dict) or raw.get("id") is None:
                continue
            status = int(raw.get("status", 0) or 0) if str(raw.get("status", "")).isdigit() else 0
            enabled = raw.get("enabled", True) is not False
            name = _text(raw.get("newName") or raw.get("name") or f"Camera {raw.get('id')}", 64)
            out.append(Camera(
                id=_text(raw.get("id"), 16), name=name, enabled=enabled,
                online=enabled and status in CAMERA_OK, status=status,
                model=_text(" ".join(str(raw.get(k) or "") for k in ("vendor", "model")), 64)))
        return out

    def snapshot(self, camera_id: str) -> bytes:
        resp = self.binary("SYNO.SurveillanceStation.Camera", "GetSnapshot", id=camera_id)
        if not resp.content_type.startswith("image/"):
            raise net.NetError(f"snapshot: unexpected {resp.content_type or 'answer'}")
        return resp.body

    def has(self, api: str) -> bool:
        """Whether the NAS offers `api`; learned when logging in."""
        if not self.versions:
            self.login()
        return api in self.versions

    def home_mode(self) -> bool | None:
        """Whether Home Mode is on; None when this NAS has no Home Mode."""
        if not self.has(HOME_MODE):
            return None
        data = self.call(HOME_MODE, "GetInfo", need_mobiles="false")
        return data.get("on") is True

    def set_home_mode(self, on: bool) -> None:
        if not self.has(HOME_MODE):
            raise ApiError(HOME_MODE, 102, "this Surveillance Station has no Home Mode")
        self.call(HOME_MODE, "Switch", on="true" if on else "false")

    def download_recording(self, event: Event, dest, limit: int, progress=None) -> None:
        """Writes an event's recording (MP4) to `dest`, an open binary file."""
        if not self.has(RECORDING):
            raise ApiError(RECORDING, 102, "this Surveillance Station cannot export recordings")
        duration = max(1000, (event.end or event.start) - event.start)
        for attempt in (1, 2):
            if not self.sid or not self.host:
                self.login()
            path, full = self._params(RECORDING, "Download", {
                "id": event.id, "mountId": 0, "offsetTimeMs": 0, "playTimeMs": duration})
            dest.seek(0)
            dest.truncate()
            body = urllib.parse.urlencode(full).encode()
            ctype = net.download(self.host, self.pin, f"/webapi/{path}", body, dest, limit, progress)
            if ctype.startswith(("video/", "application/octet-stream")):
                return
            dest.seek(0)
            try:
                data = json.loads(dest.read() or b"{}")
            except ValueError:
                raise net.NetError(f"{RECORDING}: unexpected {ctype or 'answer'}") from None
            err = self._error(RECORDING, data if isinstance(data, dict) else {})
            if err.code in SESSION_ERRORS and attempt == 1:
                self.sid = ""
                continue
            raise err
        raise AssertionError("unreachable")

    def events_page(self, limit: int, offset: int = 0) -> tuple[list[Event], int]:
        """Recordings newest first, skipping the newest `offset`, and how many entries the
        NAS sent (unreadable ones included), so a caller can tell the list's end from a
        bad entry."""
        data = self.call("SYNO.SurveillanceStation.Event", "List", offset=offset, limit=limit)
        raw = data.get("events") if isinstance(data.get("events"), list) else []
        raw = raw[:limit]
        return [e for e in (parse_event(r) for r in raw) if e is not None], len(raw)

    def live_path_list(self, camera_id: str) -> list[dict]:
        for attempt in (1, 2):
            if not self.sid or not self.host:
                self.login()
            path, full = self._params("SYNO.SurveillanceStation.Camera", "GetLiveViewPath",
                                      {"idList": camera_id})
            data = self._json("GetLiveViewPath", self._post(self.host, path, full))
            if data.get("success"):
                result = data.get("data")
                return [r for r in result if isinstance(r, dict)] if isinstance(result, list) else []
            err = self._error("SYNO.SurveillanceStation.Camera", data)
            if err.code in SESSION_ERRORS and attempt == 1:
                self.sid = ""
                continue
            raise err
        raise AssertionError("unreachable")


def _version(value) -> str:
    if isinstance(value, dict):
        parts = [str(value.get(k, "")) for k in ("major", "minor", "build")]
        text = ".".join(p for p in parts[:2] if p)
        return f"{text}-{parts[2]}" if parts[2] else text
    return _text(value, 32)
