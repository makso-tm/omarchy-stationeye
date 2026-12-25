"""A wall of live feeds: a fixed grid of mpv windows, columns x rows, on one monitor
(#61, #62).

Every slot of the grid holds one window: a camera's live feed (live.open_player: the RTSP
address goes to mpv on stdin, with hardware or cheaper decoding and without sound), or a
dark placeholder when the slot is empty. A camera keeps its slot while it stays on the
wall, so feeds do not jump around as others come and go. The plugin floats and places the
windows itself from the monitor's geometry, so the wall looks the same whatever layout
the user's Hyprland uses. Surveillance Station hands out no lower live stream (#58), so
the default grid is 2 x 2.
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import threading
import time

from . import live, syno

GAP = 8                     # logical pixels between and around the feeds
MAX_SIDE = 5                # most columns or rows
# Hardware decoding where mpv can use it; otherwise cheaper software decoding, whose small
# loss of detail does not show at wall size (it roughly halved the CPU time of four 4K HEVC
# feeds, which otherwise fell behind and broke up).
WALL_ARGS = ("--hwdec=auto", "--mute=yes", "--vd-lavc-skiploopfilter=all", "--vd-lavc-fast")
PLACE_TIMEOUT = 10.0        # seconds to wait for a window before giving up on placing it
SPAWN_WAIT = 2.0            # seconds shutdown waits for a player being started (#93)

Rect = tuple[int, int, int, int]


def cells(columns: int, rows: int, area: Rect, bar: int = 0) -> list[Rect]:
    """The slots of a columns x rows grid of 16:9 windows, row by row, GAP apart, as large
    as fit and centred in `area` (x, y, width, height; monitor_area already leaves GAP
    around). Each rectangle is the window itself; its title bar, `bar` high, goes above."""
    if columns <= 0 or rows <= 0:
        return []
    ax, ay, aw, ah = area
    w = min((aw - (columns - 1) * GAP) / columns, ((ah - (rows - 1) * GAP) / rows - bar) * 16 / 9)
    w = max(1, math.floor(w))
    h = max(1, math.floor(w * 9 / 16))
    pitch = bar + h + GAP
    left = ax + (aw - (columns * w + (columns - 1) * GAP)) // 2
    top = ay + (ah - (rows * pitch - GAP)) // 2
    return [(left + c * (w + GAP), top + r * pitch + bar, w, h) for r in range(rows) for c in range(columns)]


def pages(count: int, per_page: int) -> int:
    return max(1, math.ceil(count / max(1, per_page)))


def page_slots(camera_ids: list[str], page: int, size: int) -> list[str | None]:
    """The slots of one page of the all-cameras wall: its cameras in order, then empty."""
    shown = camera_ids[page * size:(page + 1) * size]
    return shown + [None] * (size - len(shown))


def assign_slots(current: list[str | None], wanted: list[str], size: int) -> list[str | None]:
    """Slots for the cameras in `wanted` (at most `size` of them): a camera already on the
    wall keeps its slot, a new one takes the first empty slot, the rest stay empty."""
    slots = [c if c in wanted else None for c in (list(current) + [None] * size)[:size]]
    for camera_id in wanted:
        if camera_id not in slots and None in slots:
            slots[slots.index(None)] = camera_id
    return slots


def title_bar() -> int:
    """The height of the title bars the hyprbars plugin draws above windows, 0 without it."""
    try:
        option = json.loads(live._hyprctl("getoption", "plugin:hyprbars:bar_height", "-j") or "{}")
        return max(0, min(100, int(option.get("int", 0)))) if isinstance(option, dict) else 0
    except (ValueError, TypeError):
        return 0


def monitor_area(monitors: list[dict], names: list[str] = ()) -> dict | None:
    """The monitor to use: the first of `names` that is connected, else the focused one,
    else the first, with its usable area in layout coordinates (logical pixels, without
    the bar's reserved space)."""
    usable = [m for m in monitors if isinstance(m, dict) and not m.get("disabled")]
    by_name = {m.get("name"): m for m in usable}
    chosen = (next((by_name[n] for n in names if n and n in by_name), None)
              or next((m for m in usable if m.get("focused")), None)
              or (usable[0] if usable else None))
    if chosen is None:
        return None
    scale = float(chosen.get("scale") or 1) or 1.0
    width, height = int(chosen.get("width", 0)), int(chosen.get("height", 0))
    if int(chosen.get("transform", 0)) % 2:
        width, height = height, width
    width, height = round(width / scale), round(height / scale)
    left, top, right, bottom = (list(chosen.get("reserved") or []) + [0, 0, 0, 0])[:4]
    workspace = chosen.get("activeWorkspace") or {}
    return {
        "name": str(chosen.get("name", "")),
        "workspace": workspace.get("id"),
        "area": (int(chosen.get("x", 0)) + left + GAP, int(chosen.get("y", 0)) + top + GAP,
                 width - left - right - 2 * GAP, height - top - bottom - 2 * GAP),
    }


def place(pid: int, workspace, rect: tuple[int, int, int, int]) -> None:
    """Floats a feed's window on `workspace` and gives it `rect`, once the window exists."""
    deadline = time.monotonic() + PLACE_TIMEOUT
    while not live._has_window(pid):
        if time.monotonic() >= deadline:
            return
        time.sleep(live.MAP_POLL)
    window = f"pid:{pid}"
    x, y, w, h = rect
    if workspace is not None:
        live.dispatch(f'hl.dsp.window.move({{ workspace = "{workspace}", follow = false, window = "{window}" }})',
                      "movetoworkspacesilent", f"{workspace},{window}")
    live.dispatch(f'hl.dsp.window.float({{ action = "on", window = "{window}" }})',
                  "setfloating", window)
    live.dispatch(f'hl.dsp.window.resize({{ x = {w}, y = {h}, relative = false, window = "{window}" }})',
                  "resizewindowpixel", f"exact {w} {h},{window}")
    live.dispatch(f'hl.dsp.window.move({{ x = {x}, y = {y}, relative = false, window = "{window}" }})',
                  "movewindowpixel", f"exact {x} {y},{window}")


def monitors() -> list[dict]:
    try:
        data = json.loads(live._hyprctl("monitors", "-j") or "[]")
    except ValueError:
        return []
    return data if isinstance(data, list) else []


class Wall:
    """The open wall: one window per slot, its mode, page and monitor. A change keeps the
    windows of slots that stay the same; a window the user closed stays closed while its
    slot holds the same thing."""

    def __init__(self):
        self._lock = threading.Lock()
        self._slots: list[str | None] = []                    # camera id per slot; None: empty
        self._windows: list[subprocess.Popen | None] = []     # the window in each slot
        self._dismissed: set[tuple[int, str | None]] = set()  # (slot, content) closed by hand
        self.grid = (2, 2)
        self.mode = ""          # "all" | "motion" while open
        self.page = 0
        self.pages = 1
        self.monitor = ""
        self.workspace = None   # the workspace the wall's windows are on
        self.generation = 0     # counts openings and closings, for whoever watches the wall
        # Every player started and not yet stopped, also those a change is starting or
        # about to replace; shutdown() stops them all, and any started later (#90).
        self._players: set[subprocess.Popen] = set()
        self._final = False
        # Held while a player is created and recorded (a local start, never a NAS request),
        # so shutdown() cannot fall between the two (#93).
        self._spawn = threading.Lock()

    def _start(self, create) -> subprocess.Popen:
        """Starts a player with `create` and records it in one step that shutdown() waits
        for; after shutdown() starts nothing and gives up the change."""
        with self._spawn:
            if self._final:
                raise RuntimeError("the daemon is stopping")
            return self._track(create())

    def _track(self, process: subprocess.Popen) -> subprocess.Popen:
        """Records a player just started; after shutdown() stops it and gives up the change."""
        with self._lock:
            self._players = {p for p in self._players if p.poll() is None}
            if self._final:
                _stop(process)
                raise RuntimeError("the daemon is stopping")
            self._players.add(process)
        return process

    def _forget(self, process: subprocess.Popen) -> None:
        _stop(process)
        with self._lock:
            self._players.discard(process)

    def shutdown(self, wait: float = SPAWN_WAIT) -> None:
        """For a stopping daemon: stops every player the wall started, also those in a
        change still under way, and every one a change starts from now on (#90). Waits up to
        `wait` seconds for a player being started to be recorded (#93)."""
        spawning = self._spawn.acquire(timeout=wait)
        try:
            self._shutdown()
        finally:
            if spawning:
                self._spawn.release()

    def _shutdown(self) -> None:
        with self._lock:
            self._final = True
            players = self._players | {w for w in self._windows if w is not None}
            for process in players:
                _stop(process)
            self._players = set()
            self._slots, self._windows, self._dismissed, self.mode = [], [], set(), ""

    def show(self, session: syno.Session, slots: list[syno.Camera | None], grid: tuple[int, int],
             names: list[str], mode: str, waiting: str = "", relocate: bool = True) -> None:
        """Makes the wall show `slots` (columns x rows of them, a camera or None for an
        empty slot, which gets a placeholder saying `waiting`). Starts only the windows it
        lacks and stops those no longer wanted. Raises RuntimeError (or the NAS's error)
        before changing anything.

        `relocate`: put the wall on the first connected monitor of `names` (else the
        focused one) and its active workspace, moving the windows it keeps there too. Without
        it the wall stays where it is, whatever monitor or workspace has the focus now (#71)."""
        if len(slots) != grid[0] * grid[1]:
            # Checked before any player starts: a mismatch would leave windows unplaced (#77).
            raise RuntimeError(f"{len(slots)} slots for a {grid[0]}x{grid[1]} grid")
        with self._lock:
            was_open = self._any_alive()
            target = (self.monitor, self.workspace)
        if was_open and not relocate:
            screen = monitor_area(monitors(), [target[0]])
            if screen is None or screen["name"] != target[0]:
                raise RuntimeError("the wall's monitor is gone")
            screen["workspace"] = target[1]
        else:
            screen = monitor_area(monitors(), names)
            if screen is None:
                raise RuntimeError("no monitor found")
        moved = was_open and (screen["name"], screen["workspace"]) != target
        ids = [c.id if c else None for c in slots]
        with self._lock:
            was_open = self._any_alive()
            same_layout = was_open and grid == self.grid and len(self._slots) == len(ids)
            old_slots = self._slots if same_layout else []
            old_windows = self._windows if same_layout else []
            dismissed = self._dismissed if same_layout else set()
            for i, window in enumerate(old_windows):
                if window is not None and window.poll() is not None:
                    dismissed.add((i, old_slots[i]))
            dismissed = {(i, c) for i, c in dismissed if i < len(ids) and ids[i] == c}
        keep = [i < len(old_slots) and old_slots[i] == ids[i] and old_windows[i] is not None
                and old_windows[i].poll() is None for i in range(len(ids))]
        todo = [i for i in range(len(ids)) if not keep[i] and (i, ids[i]) not in dismissed]
        # Ask for every address first: a failure leaves the wall as it was.
        urls = {i: live.stream_url(session, slots[i]) for i in todo if slots[i] is not None}
        started: dict[int, subprocess.Popen] = {}
        try:
            for i in todo:
                cam = slots[i]
                started[i] = self._start(
                    (lambda url=urls[i], title=f"{cam.name} · Stationeye wall":
                     live.open_player(url, title, WALL_ARGS))
                    if cam is not None else (lambda: start_placeholder(waiting)))
        except RuntimeError:
            for process in started.values():
                self._forget(process)
            raise
        windows = [old_windows[i] if keep[i] else started.get(i) for i in range(len(ids))]
        with self._lock:
            previous = (self._windows if not same_layout else
                        [w for i, w in enumerate(old_windows) if not keep[i]])
            self._slots, self._windows, self._dismissed = ids, windows, dismissed
            self.grid, self.mode, self.monitor, self.workspace = grid, mode, screen["name"], screen["workspace"]
            if not was_open:
                self.generation += 1
        rects = cells(grid[0], grid[1], screen["area"], title_bar())
        # New windows first, then the old ones go, so a slot is never left bare for long.
        for i, process in started.items():
            threading.Thread(target=place, args=(process.pid, screen["workspace"], rects[i]), daemon=True).start()
        if not same_layout or moved:
            for i, process in enumerate(windows):
                if process is not None and i not in started:
                    threading.Thread(target=place, args=(process.pid, screen["workspace"], rects[i]),
                                     daemon=True).start()
        for process in previous:
            if process is not None and process not in windows:
                self._forget(process)

    def slots(self) -> list[str | None]:
        with self._lock:
            return list(self._slots)

    def shown(self) -> list[str]:
        """The cameras whose feeds are open, in slot order."""
        with self._lock:
            return [c for c, w in zip(self._slots, self._windows)
                    if c is not None and w is not None and w.poll() is None]

    def close(self) -> bool:
        """Closes every window; returns whether the wall was open."""
        with self._lock:
            windows = [w for w in self._windows if w is not None]
            # Each player is stopped before the wall forgets it, so nothing that cuts the
            # close short leaves a window no one tracks (#84). Stopping only signals it.
            for process in windows:
                _stop(process)
            self._players.difference_update(windows)
            self._slots, self._windows, self._dismissed, self.mode = [], [], set(), ""
            if windows:
                self.generation += 1
        return bool(windows)

    def is_open(self) -> bool:
        """Whether a window of the wall is still open: closing all of them by hand closes it."""
        with self._lock:
            return self._any_alive()

    def _any_alive(self) -> bool:
        return any(w is not None and w.poll() is None for w in self._windows)


# ------------------------------------------------------------ motion wall (#62)

def motion_cameras(events, muted: set[str], now_ms: int, linger: float, limit: int,
                   order: list[str]) -> list[str]:
    """The cameras a motion wall shows: those recording motion now or that stopped less
    than `linger` seconds ago, muted ones left out. Beyond `limit`, those whose motion
    began last. In `order` (the camera list), so feeds keep their places."""
    began: dict[str, int] = {}
    for ev in events:
        if not ev.alerting or ev.camera in muted:
            continue
        if ev.recording or (ev.end and now_ms - ev.end < linger * 1000):
            began[ev.camera] = max(began.get(ev.camera, 0), ev.start)
    chosen = set(sorted(began, key=lambda c: began[c], reverse=True)[:max(1, limit)])
    rank = {c: i for i, c in enumerate(order)}
    return sorted(chosen, key=lambda c: (rank.get(c, len(rank)), c))


_PLACEHOLDER_TEXT = re.compile(r"[^\w .!…-]")


def placeholder_url(text: str) -> str:
    """An endless dark frame, one a second, with `text` (if any) in the middle (lavfi).
    Characters the filter graph would read as syntax are dropped."""
    text = _PLACEHOLDER_TEXT.sub("", text)[:60].strip()
    url = "av://lavfi:color=c=0x1e1e2e:s=1280x720:r=1"
    if text:
        url += f",drawtext=text='{text}':fontcolor=0xcdd6f4:fontsize=40:x=(w-tw)/2:y=(h-th)/2"
    return url


def start_placeholder(text: str) -> subprocess.Popen:
    """The window of an empty slot. mpv takes lavfi sources only on its command
    line (never from a playlist), and the text is the panel's, nothing secret."""
    argv = ["mpv", "--force-window=immediate", "--keep-open=no", "--load-scripts=no",
            "--resume-playback=no", "--save-position-on-quit=no", "--really-quiet", "--mute=yes",
            "--title=Stationeye wall", placeholder_url(text)]
    try:
        process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as err:
        raise RuntimeError(f"cannot start mpv: {err.strerror or err}") from None
    threading.Thread(target=process.wait, daemon=True).start()
    return process


def _stop(process: subprocess.Popen) -> None:
    if process.poll() is None:
        try:
            process.terminate()
        except OSError:
            pass
