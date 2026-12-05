"""Event recordings in mpv.

A recording is downloaded through the pinned HTTPS connection into the user's runtime
directory (in memory), played from there, and deleted when its mpv window closes. mpv never
sees the NAS address, a session id or a password.
"""

from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path

from . import live, syno

MAX_BYTES = 512 * 1024 * 1024
MAX_OPEN = 3

PLAYER = [
    "mpv",
    "--force-window=immediate",
    "--keep-open=yes",
    "--load-scripts=no",
    "--resume-playback=no",
    "--save-position-on-quit=no",
    "--really-quiet",
]


class Busy(RuntimeError):
    pass


def player_argv(title: str, path: Path) -> list[str]:
    return [*PLAYER, f"--title={title}", f"--force-media-title={title}", "--", str(path)]


class Recordings:
    """Recordings being downloaded or open in mpv, by event id."""

    def __init__(self, directory: Path, limit: int = MAX_BYTES):
        self.dir = directory
        self.limit = limit
        self._lock = threading.Lock()
        self._open: dict[str, subprocess.Popen] = {}
        self._loading: set[str] = set()
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Left over from a daemon that did not get to clean up.
        for stale in self.dir.glob("*.mp4*"):
            try:
                stale.unlink()
            except OSError:
                pass

    def path(self, event_id: str) -> Path:
        if not event_id.isdigit():
            raise ValueError("invalid event id")
        return self.dir / f"{event_id}.mp4"

    def play(self, session: syno.Session, event: syno.Event, title: str, progress=None) -> bool:
        """Downloads and opens a recording; True when it was already open and got focus."""
        path = self.path(event.id)
        with self._lock:
            running = self._open.get(event.id)
            if running and running.poll() is None:
                live.focus(running.pid)
                return True
            if event.id in self._loading:
                raise Busy("already loading")
            alive = sum(1 for p in self._open.values() if p.poll() is None)
            if alive + len(self._loading) >= MAX_OPEN:
                raise RuntimeError(f"close a recording first (at most {MAX_OPEN} at a time)")
            self._loading.add(event.id)
        part = path.with_suffix(".mp4.part")
        try:
            fd = os.open(part, os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w+b") as dest:
                session.download_recording(event, dest, self.limit, progress)
            os.replace(part, path)
            process = self._start(title, path)
        except BaseException:
            for leftover in (part, path):
                try:
                    leftover.unlink()
                except OSError:
                    pass
            raise
        finally:
            with self._lock:
                self._loading.discard(event.id)
        with self._lock:
            self._open[event.id] = process
        live.focus_when_mapped(process.pid)
        return False

    def _start(self, title: str, path: Path) -> subprocess.Popen:
        try:
            process = subprocess.Popen(player_argv(title, path), stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       start_new_session=True)
        except OSError as err:
            raise RuntimeError(f"cannot start mpv: {err.strerror or err}") from None

        def cleanup():
            process.wait()
            try:
                path.unlink()
            except OSError:
                pass

        threading.Thread(target=cleanup, daemon=True).start()
        return process
