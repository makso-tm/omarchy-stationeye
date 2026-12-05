"""Desktop notifications through `notify-send`, which talks to Omarchy's notification server.

Omarchy's server reads three hints: a Nerd Font glyph, an image, and an argv it runs when
the notification is clicked (here: open that camera's live feed through the shell's IPC).
While Do Not Disturb is on, it files notifications straight into its history.
"""

from __future__ import annotations

import json
import re
import subprocess
import threading
import time
from collections import OrderedDict
from pathlib import Path

TIMEOUT = 5.0
REMEMBERED_IDS = 64
GLYPH = "\U000f07ae"   # md-cctv
LIVE_ARGV = ["omarchy-shell", "io.github.makso-tm.stationeye", "live"]
_CAMERA_ID = re.compile(r"^\d{1,9}$")


def clean(text: str, limit: int = 120) -> str:
    """Notification text is shown as markup by some servers; keep it plain and short."""
    text = re.sub(r"[\x00-\x1f\x7f]", " ", str(text or ""))
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")[:limit]


def clock(ms: int) -> str:
    return time.strftime("%H:%M:%S", time.localtime(ms / 1000)) if ms else ""


class Notifier:
    def __init__(self, image_dir: Path):
        self.image_dir = image_dir
        self._ids: OrderedDict[str, int] = OrderedDict()
        self._lock = threading.Lock()

    def _image(self, image: str | None) -> str | None:
        if not image:
            return None
        path = Path(image)
        if path.parent != self.image_dir or path.suffix != ".jpg" or path.is_symlink() or not path.is_file():
            return None
        return str(path)

    def command(self, event_id: str, camera_id: str, title: str, body: str,
                image: str | None = None) -> list[str]:
        if not _CAMERA_ID.match(camera_id):
            raise ValueError("invalid camera id")
        argv = [
            "notify-send", "--print-id", "--app-name=Stationeye", "--urgency=normal",
            f"--hint=string:omarchy-glyph:{GLYPH}",
            f"--hint=string:omarchy-exec-argv:{json.dumps([*LIVE_ARGV, camera_id])}",
        ]
        if path := self._image(image):
            argv.append(f"--hint=string:image-path:{path}")
        if replaces := self._ids.get(event_id):
            argv.append(f"--replace-id={replaces}")
        # `--` keeps a camera name that starts with a dash from reading as an option.
        return argv + ["--", clean(title), clean(body)]

    def notify(self, event_id: str, camera_id: str, title: str, body: str,
               image: str | None = None) -> None:
        """Shows the notification for an event, or updates the one already shown."""
        with self._lock:
            argv = self.command(event_id, camera_id, title, body, image)
            try:
                done = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                                      timeout=TIMEOUT, check=False)
            except OSError as err:
                raise RuntimeError(f"cannot run notify-send: {err.strerror or err}") from None
            except subprocess.TimeoutExpired:
                raise RuntimeError(f"notify-send timed out after {TIMEOUT:g}s") from None
            if done.returncode != 0:
                raise RuntimeError(f"notify-send failed: {done.stderr.decode(errors='replace').strip()}")
            try:
                notification_id = int(done.stdout.split()[0])
            except (IndexError, ValueError):
                return
            self._ids.pop(event_id, None)
            self._ids[event_id] = notification_id
            while len(self._ids) > REMEMBERED_IDS:
                self._ids.popitem(last=False)
