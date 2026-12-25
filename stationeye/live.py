"""Live feeds in mpv, one window per camera.

Surveillance Station hands out an RTSP address with stream credentials it generates (not the
DSM password). That address goes to mpv on stdin (`--playlist=-`), so it never shows up in
the process list, and mpv runs without user scripts and without watch-later files, so it is
not written anywhere either. RTSP authenticates with Digest; the video itself is not
encrypted, so use it at home or over a VPN such as Tailscale or WireGuard.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
import urllib.parse

from . import syno

PLAYER = [
    "mpv",
    "--profile=low-latency",
    "--untimed",
    "--rtsp-transport=tcp",
    "--force-window=immediate",
    "--keep-open=no",
    "--load-scripts=no",
    "--resume-playback=no",
    "--save-position-on-quit=no",
    "--really-quiet",
]
MAP_TIMEOUT = 8.0
MAP_POLL = 0.1


def stream_url(session: syno.Session, camera: syno.Camera) -> str:
    """The camera's RTSP address, pointed at the address we reach the NAS by."""
    paths = session.live_path_list(camera.id)
    entry = next((p for p in paths if str(p.get("id")) == camera.id), paths[0] if paths else {})
    url = str(entry.get("rtspPath") or "")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "rtsp" or not parts.hostname or "\n" in url or len(url) > 2048:
        raise RuntimeError("Surveillance Station returned no usable live stream address")
    # The NAS names itself by its LAN address; away from home we reach it by another name.
    if session.host and parts.hostname != session.host.name:
        userinfo = parts.netloc.rpartition("@")[0]
        name = f"[{session.host.name}]" if ":" in session.host.name else session.host.name
        netloc = (userinfo + "@" if userinfo else "") + name + (f":{parts.port}" if parts.port else "")
        url = urllib.parse.urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    return url


def player_argv(title: str, extra: tuple[str, ...] = ()) -> list[str]:
    return [*PLAYER, *extra, f"--title={title}", f"--force-media-title={title}", "--playlist=-"]


def _hyprctl(*args: str) -> str:
    try:
        done = subprocess.run(["hyprctl", *args], capture_output=True, timeout=3, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return (done.stdout or done.stderr).decode(errors="replace").strip()


def _has_window(pid: int) -> bool:
    try:
        clients = json.loads(_hyprctl("clients", "-j") or "[]")
    except ValueError:
        return False
    return any(isinstance(c, dict) and c.get("pid") == pid for c in clients)


def dispatch(lua: str, *classic: str) -> bool:
    """Runs a Hyprland dispatcher: the Lua form (0.55+), else the classic one."""
    if _hyprctl("dispatch", lua) == "ok":
        return True
    return bool(classic) and _hyprctl("dispatch", *classic) == "ok"


def focus(pid: int) -> None:
    """Hyprland 0.55+ takes Lua dispatchers; older versions the classic one."""
    if _hyprctl("dispatch", f'hl.dsp.focus({{ window = "pid:{pid}" }})') != "ok":
        _hyprctl("dispatch", "focuswindow", f"pid:{pid}")


def focus_when_mapped(pid: int) -> None:
    """A new window maps unfocused while the bar panel holds the keyboard; focus it once it
    appears."""
    deadline = time.monotonic() + MAP_TIMEOUT
    while time.monotonic() < deadline:
        if _has_window(pid):
            focus(pid)
            return
        time.sleep(MAP_POLL)


class Players:
    """The open mpv windows, by camera id. Requests for a camera that is still being opened
    wait for that opening instead of starting a second player."""

    OPEN_WAIT = 30.0

    def __init__(self):
        self._lock = threading.Lock()
        self._open: dict[str, subprocess.Popen] = {}
        self._opening: dict[str, threading.Event] = {}

    def open(self, session: syno.Session, camera: syno.Camera) -> None:
        while True:
            with self._lock:
                running = self._open.get(camera.id)
                if running and running.poll() is None:
                    focus(running.pid)
                    return
                pending = self._opening.get(camera.id)
                if pending is None:
                    done = self._opening[camera.id] = threading.Event()
                    break
            # Someone else is opening this camera; then focus their window, or try
            # ourselves if that opening failed.
            if not pending.wait(self.OPEN_WAIT):
                raise RuntimeError("the camera is still being opened")
        try:
            url = stream_url(session, camera)
            process = open_player(url, f"{camera.name} · Stationeye")
            with self._lock:
                self._open[camera.id] = process
        finally:
            with self._lock:
                self._opening.pop(camera.id, None)
            done.set()
        focus_when_mapped(process.pid)


def open_player(url: str, title: str, extra: tuple[str, ...] = ()) -> subprocess.Popen:
    try:
        process = subprocess.Popen(
            player_argv(title, extra), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as err:
        raise RuntimeError(f"cannot start mpv: {err.strerror or err}") from None
    try:
        process.stdin.write(f"{url}\n".encode())
        process.stdin.close()
    except OSError:
        pass
    # Reap it when it exits so it doesn't linger as a zombie.
    threading.Thread(target=process.wait, daemon=True).start()
    return process
