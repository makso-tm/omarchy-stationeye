"""`stationeye watch`: the long-running half that Service.qml starts.

It talks JSON lines: commands arrive on stdin, state leaves on stdout. Only one message
type ever carries a secret, and only inbound: `setup.save` with the password the user
typed into the connect form. Nothing secret is ever written to stdout.

    stdin   {"cmd": "watch", "on": true, "interval": 3, "cameras": ["7", "8"]}
            {"cmd": "live", "camera": "7"}
            {"cmd": "wall", "action": "open", "grid": [2, 2], "monitors": ["DP-1", "eDP-1"]}
            ("open" | "motion" | "next" | "prev" | "update" | "close"; "motion" also takes
            "linger" seconds and the "waiting" text of an empty motion wall)
            {"cmd": "snapshot", "camera": "7"}
            {"cmd": "reload"}
            {"cmd": "setup.load"} / {"cmd": "setup.probe", "host": …} / {"cmd": "setup.save", …}
    stdout  {"t": "hello"} {"t": "status"} {"t": "cameras"} {"t": "snapshot"}
            {"t": "setup"} {"t": "live"} {"t": "wall"} {"t": "log"}
"""

from __future__ import annotations

import json
import os
import queue
import re
import signal
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import PROTOCOL, VERSION, config, eventlog, playback, keyring, live, net, notify, stills, syno, wall

CAMERA_REFRESH = 30.0      # seconds between camera list refreshes (also a keep-alive)
EVENT_POLL = 3.0           # seconds between checks for new recordings
EVENT_BACKOFF_MAX = 60.0   # seconds: longest wait between event checks that keep failing
EVENT_PAGE = 30            # recordings asked for per check
OLDER_PAGE = 100           # recordings per page when looking for a running one further back
OLDER_PAGES = 5            # pages looked through before a missing running recording counts as ended
HISTORY = 20               # past alerts sent to the panel after connecting
KNOWN_EVENTS = 400         # finished events remembered; running ones do not count
PANEL_HISTORY = 20         # newest finished events the panel can offer to play (Service.qml)
MUTE_WAIT = 5.0            # seconds an alert of a camera new to the list waits for its mute
EVENT_IMAGES = 20          # notification stills kept
LATE_ALERT = 120_000       # ms: an event first seen after it ended still alerts if this recent
BACKOFF_MIN, BACKOFF_MAX = 2.0, 60.0
SNAPSHOT_WORKERS = 3
LOGOUT_WAIT = 3.0           # seconds a daemon stopped by a signal gives the logout (#94)
WALL_STOP_WAIT = 10.0       # seconds a stopping daemon waits for a wall change in flight
WALL_POLL = 1.0             # seconds between checks whether the wall's windows are still open
MAX_LINE = 64 * 1024
MAX_MUTED = 1000           # muted camera ids read from the panel (fits well within MAX_LINE)
_CAMERA_ID = re.compile(r"^\d{1,9}$")


class Out:
    """Serialized JSON lines on stdout; the snapshot worker and commands both write."""

    def __init__(self, stream=None):
        self.stream = stream or sys.stdout
        self.lock = threading.Lock()

    def __call__(self, message_type: str, /, **fields) -> None:
        line = json.dumps({"t": message_type, **fields}, ensure_ascii=False, separators=(",", ":"))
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
        self.visible: set[str] | None = None    # cameras the panel shows; None: all
        self.last_still: dict[str, float] = {}  # camera id -> monotonic time of the last fetch
        self.still_bytes = 0.0                  # running average size of a still
        self.next_refresh = 0.0
        self.backoff = BACKOFF_MIN
        self.players = live.Players()
        self.wall = wall.Wall()
        self.wall_lock = threading.Lock()     # one change of the wall at a time
        self.wall_watched = 0                 # the wall opening whose windows are watched
        self.wall_opens = 0                   # opens asked for, in order (#85)
        self.wall_options = {"grid": (2, 2), "names": [], "linger": 30.0, "waiting": "Waiting for motion"}
        self.stopping = False
        self.stop_requested = False           # set by the signal handler (#84)
        self.stop_pipe: tuple[int, int] | None = None   # the handler wakes the stopper (#88)
        # Alerts: what the panel wants notified, and the recordings already seen.
        self.event_dir = config.runtime_dir() / "events"
        self.event_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.notifier = notify.Notifier(self.event_dir)
        self.desktop = True
        self.silenced = False
        self.muted: set[str] = set()
        self.cameras_rev = 0                  # counts camera lists sent to the panel
        self.unconfirmed: set[str] = set()    # cameras new to the list, mutes not yet answered
        self.unconfirmed_until = 0.0
        self.deferred: list[syno.Event] = []  # their alerts, held meanwhile
        self.labels = {"motion": "Motion", "event": "Event"}
        self.known: dict[str, syno.Event] = {}
        self.seeded = False
        self.next_events = float("inf")
        self.event_backoff = EVENT_POLL
        self.event_error = ""
        # Home Mode as last read (None: unknown, or this NAS has none), and the event log.
        self.home: bool | None = None
        self.log_events = False
        self.event_log = eventlog.EventLog(config.state_dir())
        self.recordings = playback.Recordings(config.runtime_dir() / "recordings")

    # ------------------------------------------------------------ output

    def status(self, state: str, message: str = "", **extra) -> None:
        self.state = state
        self.out("status", state=state, message=message, **extra)

    def log(self, message: str) -> None:
        self.out("log", message=message)

    def snapshot_path(self, camera_id: str) -> str:
        return str(self.snap_dir / f"{camera_id}.jpg")

    def publish_cameras(self) -> None:
        self.cameras_rev += 1
        self.out("cameras", rev=self.cameras_rev, cameras=[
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
            self.offline(str(err), abandoned=session)
            return
        self.backoff = BACKOFF_MIN
        self.next_refresh = time.monotonic() + CAMERA_REFRESH
        via = str(session.host) if session.host != self.cfg.host else ""
        self.status("online", "", version=info["version"], via=via)
        self.publish_cameras()
        self.watch_event.set()
        self.home = None
        self.read_home()
        # Start the event history afresh: the first check sends what the NAS has now
        # (seeded, without alerts), even for events seen before the reconnect.
        self.known.clear()
        self.seeded = False
        self.event_error = ""
        self.event_backoff = EVENT_POLL
        self.poll_events()

    def disconnect(self) -> None:
        if self.session:
            session, self.session = self.session, None
            threading.Thread(target=session.logout, daemon=True).start()

    def offline(self, message: str, abandoned: syno.Session | None = None) -> None:
        """Goes offline and retries later. The session being given up is logged out in the
        background, so the NAS does not keep it and a slow logout never delays the retry.
        (Not after a certificate change: the session id must not go to another server.)"""
        session = abandoned or self.session
        self.session = None
        if session:
            threading.Thread(target=session.logout, daemon=True).start()
        self.next_events = float("inf")
        self.status("offline", message)
        self.next_refresh = time.monotonic() + self.backoff
        self.backoff = min(self.backoff * 2, BACKOFF_MAX)

    # ------------------------------------------------------------ alerts

    def camera_name(self, camera_id: str) -> str:
        cam = self.camera(camera_id)
        return cam.name if cam else camera_id

    def emit_event(self, ev: syno.Event, phase: str, seed: bool = False) -> None:
        self.out("event", phase=phase, id=ev.id, camera=ev.camera, kind=ev.kind,
                 start=ev.start, end=ev.end or None, seed=seed)
        # The panel's history after connecting is old news; the log has it already.
        if self.log_events and not seed:
            try:
                self.event_log.write(phase, ev.id, ev.camera, self.camera_name(ev.camera),
                                     ev.kind, ev.start, ev.end)
            except OSError as err:
                self.log(f"event log: {err.strerror or err}")

    def poll_events(self) -> None:
        """Turns new and finished recordings into alerts. The first check after connecting
        only fills the panel's history: nothing that happened before pops up."""
        session = self.session
        if not session:
            return
        try:
            # Continuous recordings fill most of a page; look further back the first time.
            limit = EVENT_PAGE if self.seeded else 100
            events, sent = session.events_page(limit)
        except net.CertMismatch as err:
            self.cert_mismatch(err)
            return
        except (net.NetError, syno.ApiError) as err:
            # Only alerts are affected: cameras, stills and live view keep the session.
            # A network error may mean the NAS is gone: check the camera list right away,
            # which goes offline if that fails too.
            if isinstance(err, net.NetError):
                self.next_refresh = time.monotonic()
            message = str(err)
            if message != self.event_error:
                self.event_error = message
                self.log(f"events: {message}; retrying in {self.event_backoff:g}s")
                # Tell the panel: it looks healthy otherwise, while no alert can come.
                self.out("events", ok=False, message=message)
            self.next_events = time.monotonic() + self.event_backoff
            self.event_backoff = min(self.event_backoff * 2, EVENT_BACKOFF_MAX)
            return
        if self.event_error:
            self.log("events: working again")
            self.event_error = ""
            self.out("events", ok=True)
        self.event_backoff = EVENT_POLL
        self.next_events = time.monotonic() + EVENT_POLL
        now = int(time.time() * 1000)
        seeding = not self.seeded
        listed = set()
        # When seeding, the newest few alerting events go to the panel's history.
        newest = [e.id for e in events if e.alerting][:HISTORY] if seeding else []
        for ev in reversed(events):            # oldest first
            listed.add(ev.id)
            if not ev.alerting:
                continue
            before = self.known.get(ev.id)
            self.known[ev.id] = ev
            if before is None:
                if seeding:
                    if ev.recording or ev.id in newest:
                        self.emit_event(ev, "start" if ev.recording else "end", seed=True)
                    continue
                self.emit_event(ev, "start" if ev.recording else "end")
                if ev.recording or now - ev.end < LATE_ALERT:
                    self.alert(ev)
            elif before.recording and not ev.recording:
                self.emit_event(ev, "end")
        # A recording still running when it dropped off the page may only have been pushed
        # down by newer ones: ask the NAS how it stands before ending it (#44).
        missing = {ev.id for ev in self.known.values() if ev.recording and ev.id not in listed}
        if missing:
            # A short page is the whole list: nothing older to look through.
            self.check_older(session, missing, sent if sent >= limit else None, now)
        self.trim_known(listed)
        self.seeded = True

    def cert_mismatch(self, err: net.CertMismatch) -> None:
        """Another certificate than the pinned one: drop the session, stop asking, tell the panel."""
        self.session = None
        self.status("cert", f"Not your NAS: {err}")
        self.next_refresh = self.next_events = float("inf")

    def trim_known(self, listed: set[str]) -> None:
        """Forgets the oldest finished events past KNOWN_EVENTS of them. Running recordings
        do not count and stay until their end is seen, however old (#50); an event on the
        page just read stays, as it would otherwise come back as new on the next check; and
        so do the newest PANEL_HISTORY finished ones, which the panel may still offer to play
        (#56). The history may then stay over the limit for a while."""
        finished = sorted((ev for ev in self.known.values() if not ev.recording),
                          key=lambda ev: (ev.start, ev.id))
        excess = len(finished) - KNOWN_EVENTS
        if excess <= 0:
            return
        offered = {ev.id for ev in finished[-PANEL_HISTORY:]}
        for ev in finished:                    # oldest first
            if excess <= 0:
                break
            if ev.id in listed or ev.id in offered:
                continue
            del self.known[ev.id]
            excess -= 1

    def check_older(self, session: syno.Session, missing: set[str], offset: int | None,
                    now: int) -> None:
        """Looks further back, from `offset` on, for running recordings the newest page left
        out (#44). One the NAS reports finished ends with its own end time; one still
        recording stays running. One no longer listed (deleted, or further back than
        OLDER_PAGES pages) has ended. offset None: the list has nothing further back."""
        pages = 0
        while missing and offset is not None:
            if pages == OLDER_PAGES:
                self.log(f"events: {len(missing)} running recording(s) not among the newest "
                         f"{offset}; counted as ended")
                break
            try:
                page, sent = session.events_page(OLDER_PAGE, offset)
            except net.CertMismatch as err:
                self.cert_mismatch(err)
                return
            except (net.NetError, syno.ApiError) as err:
                # Unknown: they stay running, and the next check asks again.
                self.log(f"events: cannot check older recordings: {err}")
                return
            pages += 1
            for ev in page:
                if ev.id in missing:
                    missing.discard(ev.id)
                    self.known[ev.id] = ev
                    if not ev.recording:
                        self.emit_event(ev, "end")
            offset = offset + sent if sent >= OLDER_PAGE else None
        for event_id in missing:
            ev = self.known[event_id]
            ended = syno.Event(ev.id, ev.camera, ev.kind, ev.start, now, False)
            self.known[event_id] = ended
            self.emit_event(ended, "end")

    def alert(self, ev: syno.Event) -> None:
        # A camera new to the list may be muted beyond the ids the panel sent before it saw
        # that camera: hold its alert until the panel answers the new list (#56).
        if ev.camera in self.unconfirmed and time.monotonic() < self.unconfirmed_until:
            self.deferred.append(ev)
            return
        if not self.desktop or self.silenced or ev.camera in self.muted:
            return
        session = self.session
        label = self.labels.get(ev.kind) or ev.kind
        title = f"{label} · {self.camera_name(ev.camera)}"
        body = notify.clock(ev.start)

        def run():
            image = None
            if session and _CAMERA_ID.match(ev.camera):
                try:
                    data = session.snapshot(ev.camera)
                    if data.startswith(b"\xff\xd8"):
                        path = self.event_dir / f"{ev.id}.jpg"
                        path.write_bytes(data)
                        image = str(path)
                        self.prune_event_images()
                except (net.NetError, syno.ApiError, OSError) as err:
                    self.log(f"event {ev.id}: no still: {err}")
            try:
                self.notifier.notify(ev.id, ev.camera, title, body, image)
            except (RuntimeError, ValueError) as err:
                self.log(f"event {ev.id}: {err}")

        threading.Thread(target=run, daemon=True).start()

    def prune_event_images(self) -> None:
        images = sorted(self.event_dir.glob("*.jpg"), key=lambda p: p.stat().st_mtime)
        for old in images[:-EVENT_IMAGES]:
            try:
                old.unlink()
            except OSError:
                pass

    def set_alerts(self, msg: dict) -> None:
        self.desktop = msg.get("desktop") is not False
        self.silenced = msg.get("silenced") is True
        muted = msg.get("muted") if isinstance(msg.get("muted"), list) else []
        self.muted = {str(m) for m in muted[:MAX_MUTED] if _CAMERA_ID.match(str(m))}
        self.log_events = msg.get("log") is True
        # The mutes now cover the camera list the panel last saw; once that is the newest
        # one sent, held alerts are decided with them.
        try:
            seen = int(msg.get("camerasRev", -1))
        except (TypeError, ValueError):
            seen = -1
        if seen >= self.cameras_rev:
            self.release_alerts()
        labels = msg.get("labels") if isinstance(msg.get("labels"), dict) else {}
        for kind in ("motion", "event"):
            if isinstance(labels.get(kind), str) and labels[kind].strip():
                self.labels[kind] = labels[kind].strip()[:40]

    def release_alerts(self) -> None:
        """Decides the alerts held for cameras new to the list (#56)."""
        held, self.deferred = self.deferred, []
        self.unconfirmed = set()
        for ev in held:
            self.alert(ev)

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
        self.read_home()
        if [c.to_json() for c in cams] != [c.to_json() for c in self.cameras]:
            new = {c.id for c in cams} - {c.id for c in self.cameras}
            if new:
                self.unconfirmed |= new
                self.unconfirmed_until = time.monotonic() + MUTE_WAIT
            self.cameras = cams
            self.publish_cameras()

    # ------------------------------------------------------------ Home Mode

    def publish_home(self, message: str = "") -> None:
        available = bool(self.session and self.session.has(syno.HOME_MODE))
        self.out("home", available=available, on=self.home, message=message)

    def read_home(self) -> None:
        """Reads Home Mode; a failure here never takes the connection down."""
        session = self.session
        if not session:
            return
        try:
            on = session.home_mode()
        except (net.NetError, syno.ApiError) as err:
            self.log(f"home mode: {err}")
            return
        if on != self.home:
            self.home = on
            self.publish_home()

    def switch_home(self, on) -> None:
        session = self.session
        if not session or not isinstance(on, bool):
            self.publish_home("Not connected" if not session else "")
            return
        try:
            session.set_home_mode(on)
            self.home = session.home_mode()
        except net.CertMismatch as err:
            self.session = None
            self.status("cert", f"Not your NAS: {err}")
            self.next_refresh = self.next_events = float("inf")
            return
        except (net.NetError, syno.ApiError) as err:
            message = str(err)
            if isinstance(err, syno.ApiError) and err.code == 105:
                message = ("Surveillance Station does not allow this account to switch Home Mode; "
                           "allow it in the account's privilege profile")
            self.publish_home(message)
            return
        self.publish_home()

    # ------------------------------------------------------------ snapshots

    def fetch_snapshot(self, camera: syno.Camera) -> int:
        """Fetches and saves one still; returns its size in bytes, 0 when none came."""
        session = self.session
        if not session or not camera.online or not _CAMERA_ID.match(camera.id):
            return 0
        try:
            data = session.snapshot(camera.id)
        except (net.NetError, syno.ApiError) as err:
            self.log(f"snapshot {camera.id}: {err}")
            return 0
        if not data.startswith(b"\xff\xd8"):
            self.log(f"snapshot {camera.id}: not a JPEG")
            return 0
        path = Path(self.snapshot_path(camera.id))
        tmp = path.with_suffix(".tmp")
        try:
            self.snap_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            tmp.write_bytes(data)
            os.replace(tmp, path)
        except OSError as err:
            # Only this still is lost; the next round tries again.
            self.log(f"snapshot {camera.id}: cannot save: {err.strerror or err}")
            try:
                tmp.unlink()
            except OSError:
                pass
            return len(data)
        seq = self.seq.get(camera.id, 0) + 1
        self.seq[camera.id] = seq
        self.out("snapshot", camera=camera.id, seq=seq)
        return len(data)

    def motion_cameras(self) -> set[str]:
        """Cameras with a motion recording running now."""
        return {ev.camera for ev in list(self.known.values()) if ev.recording and ev.alerting}

    def snapshot_loop(self) -> None:
        """Refreshes the stills the panel shows while it is open, a few at a time: cameras
        with motion at the user's interval, the others at one that keeps the traffic within
        budget (#60)."""
        with ThreadPoolExecutor(SNAPSHOT_WORKERS) as pool:
            while not self.stopping:
                self.watch_event.wait()
                self.watch_event.clear()
                while self.watching and self.session and not self.stopping:
                    visible = self.visible
                    targets = {c.id: c for c in list(self.cameras) if visible is None or c.id in visible}
                    ids = list(targets)
                    active = self.motion_cameras()
                    longer = stills.interval(self.interval, len(ids), self.still_bytes)
                    now = time.monotonic()
                    due = stills.due(ids, active, self.last_still, now, self.interval, longer)
                    for camera_id, future in [(c, pool.submit(self.fetch_snapshot, targets[c])) for c in due]:
                        try:
                            size = future.result()
                        except Exception as err:  # one camera's failure must not end the loop
                            self.log(f"snapshot: {type(err).__name__}: {err}")
                            size = 0
                        # From the round's start, as the interval counts from the request;
                        # also after a failure, so an offline camera waits its turn.
                        self.last_still[camera_id] = now
                        if size:
                            self.still_bytes = size if not self.still_bytes else 0.8 * self.still_bytes + 0.2 * size
                    pause = stills.wait(ids, active, self.last_still, time.monotonic(), self.interval, longer)
                    if self.watch_event.wait(pause):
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
            # The cameras whose tiles the panel shows; without the field, all of them.
            shown = msg.get("cameras")
            self.visible = ({str(c) for c in shown[:256] if _CAMERA_ID.match(str(c))}
                            if isinstance(shown, list) else None)
            self.watch_event.set()
        elif cmd == "snapshot":
            cam = self.camera(msg.get("camera"))
            if cam:
                threading.Thread(target=self.fetch_snapshot, args=(cam,), daemon=True).start()
        elif cmd == "live":
            self.open_live(msg.get("camera"))
        elif cmd == "wall":
            self.wall_command(msg)
        elif cmd == "alerts":
            self.set_alerts(msg)
        elif cmd == "play":
            self.play(msg)
        elif cmd == "home":
            self.switch_home(msg.get("on"))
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

    # ------------------------------------------------------------ camera wall

    def wall_command(self, msg: dict) -> None:
        """open | motion | next | prev | close the wall of live feeds (#61, #62). Opening
        and paging ask the NAS for stream addresses, so they run off the command thread."""
        action = msg.get("action")
        if action == "close":
            with self.wall_lock:
                self.wall.close()
            self.wall_state()
            return
        if action not in ("open", "motion", "next", "prev", "update"):
            return
        if action == "update" and not self.wall.is_open():
            return
        grid = msg.get("grid")
        try:
            columns, rows = (max(1, min(wall.MAX_SIDE, int(v))) for v in grid[:2])
        except (TypeError, ValueError, IndexError):
            columns, rows = 2, 2
        try:
            linger = max(0.0, min(600.0, float(msg.get("linger", 30))))
        except (TypeError, ValueError):
            linger = 30.0
        names = msg.get("monitors")
        names = [str(n)[:64] for n in names[:4] if isinstance(n, str) and n] if isinstance(names, list) else []
        waiting = msg.get("waiting")
        if action == "update":
            # New settings for the open wall (#75): it stays on its monitor and page.
            names = self.wall_options["names"]
        self.wall_options = {"grid": (columns, rows), "names": names, "linger": linger,
                             "waiting": waiting[:100] if isinstance(waiting, str) else "Waiting for motion"}
        # The monitors an open asks for travel with it: a later command may replace the
        # shared settings before this one gets the wall (#81).
        if action in ("open", "motion"):
            # Opens are numbered in the order they came; one overtaken by a newer open
            # while it waited for the wall is skipped, so the wall ends where the user
            # asked last (#85).
            self.wall_opens += 1
        threading.Thread(target=self.change_wall, args=(action, names, self.wall_opens),
                         daemon=True).start()

    def wall_state(self, message: str = "") -> None:
        """Tells the panel how the wall stands."""
        if not self.wall.is_open():
            self.out("wall", open=False, message=message)
            return
        self.out("wall", open=True, mode=self.wall.mode, page=self.wall.page, pages=self.wall.pages,
                 monitor=self.wall.monitor, cameras=self.wall.shown(), slots=self.wall.slots(),
                 message=message)

    def motion_slots(self, options: dict) -> list[str | None]:
        """The slots of the motion wall for `options`: cameras with motion keep their slots,
        new ones take free slots."""
        columns, rows = options["grid"]
        online = [c.id for c in list(self.cameras) if c.online]
        # Only cameras that can show a feed compete for the slots (#70).
        events = [ev for ev in list(self.known.values()) if ev.camera in online]
        wanted = wall.motion_cameras(events, self.muted, int(time.time() * 1000),
                                     options["linger"], columns * rows, online)
        current = self.wall.slots() if self.wall.mode == "motion" and self.wall.grid == (columns, rows) else []
        return wall.assign_slots(current, wanted, columns * rows)

    def change_wall(self, action: str, names: list[str] | None = None, opens: int | None = None) -> None:
        """open | motion (from the user: the wall goes to the monitor asked for), next | prev
        (pages, in place), update (new settings, in place), follow (motion, in place)."""
        with self.wall_lock:
            # One set of settings for the whole change: a command may replace them meanwhile,
            # and the grid and its slots must agree (#77).
            options = self.wall_options
            columns, rows = options["grid"]
            size = columns * rows
            if self.stopping:
                return
            if action in ("open", "motion") and opens is not None and opens != self.wall_opens:
                return
            session = self.session
            if action in ("next", "prev") and (not self.wall.is_open() or self.wall.mode != "all"):
                self.wall_state()
                return
            if action in ("update", "follow"):
                if not self.wall.is_open():
                    return
                action = {"motion": "motion", "all": "page"}.get(self.wall.mode, "")
                relocate = False
            else:
                relocate = action in ("open", "motion")
            target = names if names is not None else options["names"]
            cameras = [c for c in list(self.cameras) if c.online]
            by_id = {c.id: c for c in cameras}
            try:
                if not session:
                    raise RuntimeError("Not connected")
                if action == "motion":
                    slots = self.motion_slots(options)
                    self.wall.show(session, [by_id.get(c) if c else None for c in slots], (columns, rows),
                                   target, "motion", options["waiting"], relocate)
                else:
                    if not cameras:
                        raise RuntimeError("no camera online")
                    total = wall.pages(len(cameras), size)
                    page = 0
                    if action in ("next", "prev"):
                        # Wraps around, so one key can cycle through the pages.
                        page = (self.wall.page + (1 if action == "next" else -1)) % total
                    elif action == "page":
                        page = min(self.wall.page, total - 1)
                    slots = wall.page_slots([c.id for c in cameras], page, size)
                    self.wall.show(session, [by_id.get(c) if c else None for c in slots], (columns, rows),
                                   target, "all", relocate=relocate)
                    self.wall.page, self.wall.pages = page, total
            except (RuntimeError, net.NetError, syno.ApiError) as err:
                message = str(err)
                if isinstance(err, syno.ApiError) and err.code == 105:
                    message = ("Surveillance Station does not allow this account to open live "
                               "streams; give it a Manager privilege profile")
                self.wall_state(message)
                return
            if self.stopping:
                # The daemon began to stop while the wall opened: leave nothing behind (#72).
                self.wall.close()
                return
            self.wall_state()
            generation = self.wall.generation
            fresh = generation != self.wall_watched
            self.wall_watched = generation
        if fresh:
            threading.Thread(target=self.watch_wall, args=(generation,), daemon=True).start()

    def follow_motion(self) -> None:
        """After each check for recordings: lets an open motion wall follow the cameras with
        motion. Skipped while the wall is being changed; the next check catches up."""
        if self.wall.mode != "motion" or not self.session or not self.wall.is_open():
            return
        if self.motion_slots(self.wall_options) == self.wall.slots() or self.wall_lock.locked():
            return
        threading.Thread(target=self.change_wall, args=("follow",), daemon=True).start()

    def watch_wall(self, generation: int) -> None:
        """Reports the wall closed once the user has closed all of its windows by hand."""
        while not self.stopping:
            time.sleep(WALL_POLL)
            with self.wall_lock:
                if self.wall.generation != generation:
                    return
                if not self.wall.is_open():
                    self.wall.close()
                    self.wall_state()
                    return

    # ------------------------------------------------------------ recordings

    def latest_event(self, camera_id: str) -> syno.Event | None:
        """The newest finished event of a camera that the daemon has seen."""
        found = None
        for ev in self.known.values():
            if ev.camera == camera_id and not ev.recording and (found is None or ev.start > found.start):
                found = ev
        return found

    def play(self, msg: dict) -> None:
        """Plays an event's recording ({"event": id}) or a camera's latest ({"camera": id}).
        An event still being recorded opens the live feed instead."""
        event_id = str(msg.get("event") or "")
        camera_id = str(msg.get("camera") or "")
        if event_id:
            ev = self.known.get(event_id) if event_id.isdigit() and len(event_id) <= 12 else None
        elif _CAMERA_ID.match(camera_id):
            ev = self.latest_event(camera_id)
            if ev is None:
                self.out("play", phase="error", id="", camera=camera_id,
                         message="No recorded event for this camera yet")
                return
        else:
            ev = None
        if ev is None:
            self.out("play", phase="error", id=event_id, camera=camera_id, message="Unknown event")
            return
        if ev.recording:
            self.open_live(ev.camera)
            return
        session = self.session
        if not session:
            self.out("play", phase="error", id=ev.id, camera=ev.camera, message="Not connected")
            return
        title = f"{self.camera_name(ev.camera)} · {notify.clock(ev.start)} · Stationeye"
        shown = [-1]

        def progress(done: int, total: int) -> None:
            percent = int(done * 100 / total) if total else -1
            if percent != shown[0] and (percent < 0 or percent - shown[0] >= 5 or percent == 100):
                shown[0] = percent
                self.out("play", phase="loading", id=ev.id, camera=ev.camera, percent=percent)

        def run():
            self.out("play", phase="loading", id=ev.id, camera=ev.camera, percent=0)
            try:
                self.recordings.play(session, ev, title, progress)
            except playback.Busy:
                return
            except (RuntimeError, ValueError, OSError, net.NetError, syno.ApiError) as err:
                message = str(err)
                if isinstance(err, syno.ApiError) and err.code == 105:
                    message = ("Surveillance Station does not allow this account to play "
                               "recordings; allow it in the account's privilege profile")
                elif isinstance(err, syno.ApiError) and err.code == 117:
                    message = "Surveillance Station no longer has this recording"
                self.out("play", phase="error", id=ev.id, camera=ev.camera, message=message)
                return
            self.out("play", phase="open", id=ev.id, camera=ev.camera)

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

    def tick(self) -> None:
        now = time.monotonic()
        if self.deferred and now >= self.unconfirmed_until:
            self.release_alerts()               # an older panel never answers; alert as before
        if now >= self.next_refresh:
            self.refresh()
        if self.session and time.monotonic() >= self.next_events:
            self.poll_events()
            self.follow_motion()

    def guarded(self, step, *args) -> None:
        """Runs one step of the loop; a bug in it is reported, and the daemon keeps going
        (a restart by the shell would only hit it again)."""
        try:
            step(*args)
        except Exception as err:
            name = args[0].get("cmd") if args and isinstance(args[0], dict) else step.__name__
            self.log(f"{name}: {type(err).__name__}: {err}")
            if self.next_refresh <= time.monotonic():
                self.next_refresh = time.monotonic() + self.backoff
                self.backoff = min(self.backoff * 2, BACKOFF_MAX)
            if self.next_events <= time.monotonic():
                self.next_events = time.monotonic() + EVENT_POLL

    def stop_on_signal(self, signum, frame) -> None:
        """The shell stops the daemon with a signal when it restarts or the plugin is
        disabled. The handler takes no lock, starts no thread and interrupts nothing (#78,
        #82, #84): it sets a flag and writes a byte to a pipe, both safe wherever the main
        thread is. The stopper thread reads it and closes the wall at once, also while the
        main thread waits for the NAS (#88)."""
        self.stop_requested = True
        try:
            os.write(self.stop_pipe[1], b"x")
        except (OSError, TypeError):           # pipe full (a stop is on its way) or not made
            pass

    def stopper(self, read_end: int) -> None:
        """Waits for a stop asked by a signal; then stops every wall player, also those of a
        change still under way (#90), gives the logout at most LOGOUT_WAIT seconds (#94),
        and ends the process. The main thread may sit in a NAS request for seconds
        and is not waited for."""
        try:
            os.read(read_end, 1)
        except OSError:
            return
        self.stopping = True
        self.watch_event.set()
        try:
            self.wall.shutdown()
            session = self.session
            if session:
                # A fixed deadline for the whole logout, however the NAS answers (#94).
                out = threading.Thread(target=session.logout, daemon=True)
                out.start()
                out.join(LOGOUT_WAIT)
        except Exception:
            pass
        finally:
            os._exit(0)

    def run(self) -> int:
        read_end, write_end = os.pipe()
        os.set_blocking(write_end, False)
        self.stop_pipe = (read_end, write_end)
        threading.Thread(target=self.stopper, args=(read_end,), daemon=True).start()
        for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            try:
                signal.signal(signum, self.stop_on_signal)
            except (ValueError, OSError):     # not the main thread, as in some tests
                pass
        try:
            self.serve()
        finally:
            self.shut_down()
        return 0

    def serve(self) -> None:
        self.out("hello", version=VERSION, protocol=PROTOCOL)
        threading.Thread(target=self.read_stdin, daemon=True).start()
        threading.Thread(target=self.snapshot_loop, daemon=True).start()
        self.guarded(self.connect)
        while not self.stop_requested:
            # tick only polls events while connected. An expired event deadline
            # from a disconnected session must not keep the command queue spinning.
            event_deadline = self.next_events if self.session else float("inf")
            held_deadline = self.unconfirmed_until if self.deferred else float("inf")
            timeout = max(0.0, min(self.next_refresh, event_deadline, held_deadline) - time.monotonic())
            try:
                msg = self.commands.get(timeout=min(timeout, 3600))
            except queue.Empty:
                msg = False
            if msg is None:
                break
            if msg:
                self.guarded(self.handle, msg)
            self.guarded(self.tick)

    def shut_down(self) -> None:
        self.stopping = True
        self.watch_event.set()
        # The wall's feeds belong to the panel that opened them; none is left behind. A
        # change in flight finishes first (or gives up), then closes what it started (#72).
        if self.wall_lock.acquire(timeout=WALL_STOP_WAIT):
            self.wall_lock.release()
        self.wall.shutdown()
        if self.session:
            self.session.logout()


def main() -> int:
    return Daemon(Out()).run()
