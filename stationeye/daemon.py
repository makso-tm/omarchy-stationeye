"""`stationeye watch`: the long-running half that Service.qml starts.

It talks JSON lines: commands arrive on stdin, state leaves on stdout. Only one message
type ever carries a secret, and only inbound: `setup.save` with the password the user
typed into the connect form. Nothing secret is ever written to stdout.

    stdin   {"cmd": "watch", "on": true, "interval": 3}
            {"cmd": "live", "camera": "7"}
            {"cmd": "snapshot", "camera": "7"}
            {"cmd": "reload"}
            {"cmd": "setup.load"} / {"cmd": "setup.probe", "host": …} / {"cmd": "setup.save", …}
    stdout  {"t": "hello"} {"t": "status"} {"t": "cameras"} {"t": "snapshot"}
            {"t": "setup"} {"t": "live"} {"t": "log"}
"""

from __future__ import annotations

import json
import os
import queue
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import PROTOCOL, VERSION, config, keyring, live, net, syno

CAMERA_REFRESH = 30.0      # seconds between camera list refreshes (also a keep-alive)
BACKOFF_MIN, BACKOFF_MAX = 2.0, 60.0
SNAPSHOT_WORKERS = 3
MAX_LINE = 64 * 1024
_CAMERA_ID = re.compile(r"^\d{1,9}$")


class Out:
    """Serialized JSON lines on stdout; the snapshot worker and commands both write."""

    def __init__(self, stream=None):
        self.stream = stream or sys.stdout
        self.lock = threading.Lock()

    def __call__(self, kind: str, **fields) -> None:
        line = json.dumps({"t": kind, **fields}, ensure_ascii=False, separators=(",", ":"))
        with self.lock:
            try:
                self.stream.write(line + "\n")
                self.stream.flush()
            except (BrokenPipeError, ValueError):
                os._exit(0)


class Daemon:
    def __init__(self, out: Out, config_path: Path | None = None):
        self.out = out
        self.config_path = config_path
        self.commands: queue.Queue = queue.Queue()
        self.cfg = config.Config()
        self.session: syno.Session | None = None
        self.state = ""
        self.cameras: list[syno.Camera] = []
        self.seq: dict[str, int] = {}
        self.snap_dir = config.runtime_dir() / "snapshots"
        self.snap_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.watching = False
        self.interval = 3.0
        self.watch_event = threading.Event()
        self.next_refresh = 0.0
        self.backoff = BACKOFF_MIN
        self.players = live.Players()
        self.stopping = False

    # ------------------------------------------------------------ output

    def status(self, state: str, message: str = "", **extra) -> None:
        self.state = state
        self.out("status", state=state, message=message, **extra)

    def log(self, message: str) -> None:
        self.out("log", message=message)

    def snapshot_path(self, camera_id: str) -> str:
        return str(self.snap_dir / f"{camera_id}.jpg")

    def publish_cameras(self) -> None:
        self.out("cameras", cameras=[
            {**c.to_json(), "snapshot": self.snapshot_path(c.id), "seq": self.seq.get(c.id, 0)}
            for c in self.cameras])

    # ------------------------------------------------------------ connection

    def load_config(self) -> bool:
        try:
            self.cfg = config.load(self.config_path)
        except config.ConfigError as err:
            self.cfg = config.Config()
            self.status("unconfigured", f"{config.config_path()}: {err}")
            return False
        if not self.cfg.configured:
            self.status("unconfigured", "Not set up yet")
            return False
        return True

    def connect(self) -> None:
        self.disconnect()
        if not self.load_config():
            self.next_refresh = float("inf")
            return
        key = str(self.cfg.host)
        password = keyring.lookup(key, self.cfg.user)
        if not password:
            self.status("auth", "No password in the keyring; open the connect form")
            self.next_refresh = float("inf")
            return
        device = keyring.lookup(key, self.cfg.user, keyring.DEVICE) or ""
        self.status("connecting")
        session = syno.Session(self.cfg.hosts, self.cfg.pin, self.cfg.user, password, device)
        try:
            session.login()
            info = session.info()
            self.session = session
            self.cameras = session.cameras()
        except net.CertMismatch as err:
            self.status("cert", f"Not your NAS: {err}")
            self.next_refresh = float("inf")
            return
        except syno.AuthError as err:
            message = ("The 2-step verification code is needed again; open the connect form"
                       if err.needs_otp else str(err))
            self.status("auth", message)
            self.next_refresh = float("inf")
            return
        except (net.NetError, syno.ApiError) as err:
            self.offline(str(err))
            return
        self.backoff = BACKOFF_MIN
        self.next_refresh = time.monotonic() + CAMERA_REFRESH
        via = str(session.host) if session.host != self.cfg.host else ""
        self.status("online", "", version=info["version"], via=via)
        self.publish_cameras()
        self.watch_event.set()

    def disconnect(self) -> None:
        if self.session:
            session, self.session = self.session, None
            threading.Thread(target=session.logout, daemon=True).start()

    def offline(self, message: str) -> None:
        self.session = None
        self.status("offline", message)
        self.next_refresh = time.monotonic() + self.backoff
        self.backoff = min(self.backoff * 2, BACKOFF_MAX)

    def refresh(self) -> None:
        if not self.session:
            self.connect()
            return
        try:
            cams = self.session.cameras()
        except net.CertMismatch as err:
            self.session = None
            self.status("cert", f"Not your NAS: {err}")
            self.next_refresh = float("inf")
            return
        except (net.NetError, syno.ApiError) as err:
            self.offline(str(err))
            return
        self.next_refresh = time.monotonic() + CAMERA_REFRESH
        if [c.to_json() for c in cams] != [c.to_json() for c in self.cameras]:
            self.cameras = cams
            self.publish_cameras()

    # ------------------------------------------------------------ snapshots

    def fetch_snapshot(self, camera: syno.Camera) -> None:
        session = self.session
        if not session or not camera.online or not _CAMERA_ID.match(camera.id):
            return
        try:
            data = session.snapshot(camera.id)
        except (net.NetError, syno.ApiError) as err:
            self.log(f"snapshot {camera.id}: {err}")
            return
        if not data.startswith(b"\xff\xd8"):
            self.log(f"snapshot {camera.id}: not a JPEG")
            return
        path = Path(self.snapshot_path(camera.id))
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)
        seq = self.seq.get(camera.id, 0) + 1
        self.seq[camera.id] = seq
        self.out("snapshot", camera=camera.id, seq=seq)

    def snapshot_loop(self) -> None:
        """Refreshes every camera's still while the panel is open, a few at a time."""
        with ThreadPoolExecutor(SNAPSHOT_WORKERS) as pool:
            while not self.stopping:
                self.watch_event.wait()
                self.watch_event.clear()
                while self.watching and self.session and not self.stopping:
                    started = time.monotonic()
                    list(pool.map(self.fetch_snapshot, list(self.cameras)))
                    wait = max(0.2, self.interval - (time.monotonic() - started))
                    if self.watch_event.wait(wait):
                        self.watch_event.clear()

    # ------------------------------------------------------------ commands

    def handle(self, msg: dict) -> None:
        cmd = msg.get("cmd")
        if cmd == "watch":
            self.watching = bool(msg.get("on"))
            try:
                self.interval = max(1.0, min(60.0, float(msg.get("interval", 3))))
            except (TypeError, ValueError):
                self.interval = 3.0
            self.watch_event.set()
        elif cmd == "snapshot":
            cam = self.camera(msg.get("camera"))
            if cam:
                threading.Thread(target=self.fetch_snapshot, args=(cam,), daemon=True).start()
        elif cmd == "live":
            self.open_live(msg.get("camera"))
        elif cmd == "reload":
            self.backoff = BACKOFF_MIN
            self.connect()
        elif cmd == "setup.load":
            self.setup_load()
        elif cmd == "setup.probe":
            self.setup_probe(msg)
        elif cmd == "setup.save":
            self.setup_save(msg)

    def camera(self, camera_id) -> syno.Camera | None:
        for cam in self.cameras:
            if cam.id == str(camera_id):
                return cam
        return None

    def open_live(self, camera_id) -> None:
        cam = self.camera(camera_id)
        session = self.session
        if not cam or not session:
            self.out("live", ok=False, camera=str(camera_id or ""), message="Not connected")
            return

        def run():
            try:
                self.players.open(session, cam)
                self.out("live", ok=True, camera=cam.id)
            except (RuntimeError, net.NetError, syno.ApiError) as err:
                message = str(err)
                if isinstance(err, syno.ApiError) and err.code == 105:
                    message = ("Surveillance Station does not allow this account to open live "
                               "streams; give it a Manager privilege profile")
                self.out("live", ok=False, camera=cam.id, message=message)

        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------ setup

    def setup_load(self) -> None:
        try:
            cfg = config.load(self.config_path)
        except config.ConfigError:
            cfg = config.Config()
        key = str(cfg.host) if cfg.host else ""
        has_password = bool(key and cfg.user and keyring.lookup(key, cfg.user))
        has_device = bool(key and cfg.user and keyring.lookup(key, cfg.user, keyring.DEVICE))
        self.out("setup", op="load", configured=cfg.configured, host=key,
                 fallbacks=[str(h) for h in cfg.fallbacks], user=cfg.user, pin=cfg.pin,
                 hasPassword=has_password, hasDevice=has_device)

    def setup_probe(self, msg: dict) -> None:
        text = str(msg.get("host") or "")[:300]
        try:
            host = config.parse_host(text)
            cert = net.fetch_cert(host)
        except (config.ConfigError, net.NetError) as err:
            self.out("setup", op="probe", ok=False, host=text.strip(), message=str(err))
            return
        message = ""
        synology = False
        try:
            probe = syno.Session([host], cert.sha256, "", "")
            probe._discover(host)
            synology = True
        except (net.NetError, syno.ApiError) as err:
            message = str(err)
        try:
            current = config.load(self.config_path)
        except config.ConfigError:
            current = config.Config()
        changed = bool(current.pin and current.host == host and current.pin != cert.sha256)
        self.out("setup", op="probe", ok=True, host=text.strip(), cert=cert.to_json(),
                 synology=synology, message=message, changed=changed,
                 pinned=bool(current.pin and current.pin == cert.sha256))

    def setup_save(self, msg: dict) -> None:
        def fail(message: str, field: str = "", **extra) -> None:
            self.out("setup", op="save", ok=False, field=field, message=message, **extra)

        try:
            host = config.parse_host(str(msg.get("host") or ""))
            user = config.check_user(str(msg.get("user") or ""))
            pin = config.normalize_fingerprint(str(msg.get("pin") or ""))
            raw_fallbacks = msg.get("fallbacks") if isinstance(msg.get("fallbacks"), list) else []
            fallbacks = []
            for item in raw_fallbacks[:config.MAX_HOSTS]:
                try:
                    fallbacks.append(config.parse_host(str(item)))
                except config.ConfigError as err:
                    raise config.ConfigError(str(err), "fallbacks") from None
        except config.ConfigError as err:
            fail(str(err), err.field)
            return
        if not pin:
            fail("Trust the NAS certificate first", "host")
            return

        key = str(host)
        password = str(msg.get("password") or "")
        if not password:
            password = keyring.lookup(key, user) or ""
            if not password:
                fail("Enter the password", "password")
                return
        otp = re.sub(r"\s", "", str(msg.get("otp") or ""))[:16]
        device = "" if otp else (keyring.lookup(key, user, keyring.DEVICE) or "")

        try:
            if net.fetch_cert(host).sha256 != pin:
                fail("The NAS certificate changed while you were setting up; press Find again", "host")
                return
            for extra in fallbacks:
                if extra == host:
                    continue
                try:
                    got = net.fetch_cert(extra).sha256
                except net.NetError as err:
                    fail(f"{extra}: {err}", "fallbacks")
                    return
                if got != pin:
                    fail(f"{extra} presents a different certificate, so it is not the same NAS",
                         "fallbacks")
                    return
            session = syno.Session([host], pin, user, password, device)
            new_device = session.login(otp=otp, remember_device=bool(otp))
            info = session.info()
            session.logout()
        except syno.AuthError as err:
            if err.needs_otp:
                fail(str(err), "otp", needOtp=True)
            else:
                fail(str(err), "password")
            return
        except (net.NetError, syno.ApiError) as err:
            fail(str(err), "host")
            return

        try:
            keyring.store(key, user, password)
            if new_device:
                keyring.store(key, user, new_device, keyring.DEVICE)
            elif otp:
                keyring.clear(key, user, keyring.DEVICE)
            config.save(config.Config(host=host, fallbacks=fallbacks, pin=pin, user=user),
                        self.config_path)
        except (keyring.KeyringError, OSError) as err:
            fail(f"Could not save: {err}")
            return
        self.out("setup", op="save", ok=True, version=info["version"])
        self.backoff = BACKOFF_MIN
        self.connect()

    # ------------------------------------------------------------ main loop

    def read_stdin(self) -> None:
        for line in sys.stdin:
            if len(line) > MAX_LINE:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if isinstance(msg, dict):
                self.commands.put(msg)
        self.commands.put(None)

    def run(self) -> int:
        self.out("hello", version=VERSION, protocol=PROTOCOL)
        threading.Thread(target=self.read_stdin, daemon=True).start()
        threading.Thread(target=self.snapshot_loop, daemon=True).start()
        self.connect()
        while True:
            timeout = max(0.0, self.next_refresh - time.monotonic())
            try:
                msg = self.commands.get(timeout=min(timeout, 3600))
            except queue.Empty:
                self.refresh()
                continue
            if msg is None:
                break
            try:
                self.handle(msg)
            except Exception as err:  # keep the daemon alive; the shell would restart it anyway
                self.log(f"{msg.get('cmd')}: {type(err).__name__}: {err}")
            if time.monotonic() >= self.next_refresh:
                self.refresh()
        self.stopping = True
        self.watch_event.set()
        if self.session:
            self.session.logout()
        return 0


def main() -> int:
    return Daemon(Out()).run()
