"""An optional record of events as JSON Lines, for `tail -f`, `jq` and scripts.

One object per line; nothing about how to reach the NAS (no addresses, credentials or stream
addresses). The file is private to the user and never grows past MAX_BYTES: when it would,
the older half is dropped, so it is the only file and the disk never fills up.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

MAX_BYTES = 5 * 1024 * 1024
FILENAME = "events.jsonl"


class EventLog:
    def __init__(self, directory: Path, max_bytes: int = MAX_BYTES):
        self.directory = directory
        self.path = directory / FILENAME
        self.max_bytes = max_bytes
        self._lock = threading.Lock()

    @staticmethod
    def line(phase: str, event_id: str, camera: str, camera_name: str, kind: str,
             start: int, end: int, ts: float | None = None) -> str:
        record = {
            "ts": int((time.time() if ts is None else ts) * 1000),
            "phase": phase, "id": event_id, "camera": camera,
            "camera_name": camera_name[:64], "kind": kind,
            "start": start, "end": end or None,
        }
        return json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"

    def _trim(self, incoming: int) -> None:
        """Keeps the newest whole lines, about half the limit, when the next line would not fit."""
        try:
            size = self.path.stat().st_size
        except FileNotFoundError:
            return
        if size + incoming <= self.max_bytes:
            return
        fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as f:
            f.seek(max(0, size - self.max_bytes // 2))
            tail = f.read()
        cut = tail.find(b"\n")
        tail = tail[cut + 1:] if cut >= 0 else b""
        tmp = self.path.with_name(FILENAME + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(tail)
        os.replace(tmp, self.path)

    def write(self, *args, **kwargs) -> None:
        data = self.line(*args, **kwargs).encode()
        with self._lock:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.chmod(self.directory, 0o700)
            self._trim(len(data))
            # O_APPEND writes one whole line at a time; a reader never sees half of one.
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            try:
                os.fchmod(fd, 0o600)
                os.write(fd, data)
            finally:
                os.close(fd)
