"""A wall of live feeds: one mpv window per camera, floating and placed as a grid on one
monitor (#61).

Every feed is an ordinary live player (live.open_player: the RTSP address goes to mpv on
stdin), started with hardware decoding and without sound. The plugin places the windows
itself from the monitor's geometry, so the wall looks the same whatever layout the user's
Hyprland uses. Surveillance Station hands out no lower live stream (#58), so pages hold
few feeds by default.
"""

from __future__ import annotations

import json
import math
import subprocess
import threading
import time

from . import live, syno

GAP = 8                     # logical pixels between and around the feeds
# Hardware decoding where mpv can use it; otherwise cheaper software decoding, whose small
# loss of detail does not show at wall size (it roughly halved the CPU time of four 4K HEVC
# feeds, which otherwise fell behind and broke up).
WALL_ARGS = ("--hwdec=auto", "--mute=yes", "--vd-lavc-skiploopfilter=all", "--vd-lavc-fast")
PLACE_TIMEOUT = 10.0        # seconds to wait for a feed's window before giving up on placing it


def _tile_width(columns: int, rows: int, width: float, height: float, bar: int) -> float:
    return min((width - (columns - 1) * GAP) / columns,
               ((height - (rows - 1) * GAP) / rows - bar) * 16 / 9)


def shape(count: int, width: float, height: float, bar: int = 0) -> tuple[int, int]:
    """Columns and rows that give `count` 16:9 feeds the largest size in width x height,
    each with a title bar `bar` high above it."""
    best = (1, max(1, count))
    best_size = -1.0
    for columns in range(1, max(1, count) + 1):
        rows = math.ceil(count / columns)
        tile = _tile_width(columns, rows, width, height, bar)
        if tile > best_size + 1e-9:
            best, best_size = (columns, rows), tile
    return best


def cells(count: int, area: tuple[int, int, int, int], bar: int = 0) -> list[tuple[int, int, int, int]]:
    """Rectangles (x, y, width, height) for `count` 16:9 feeds, row by row, GAP apart, the
    grid centred in `area` (x, y, width, height; monitor_area already leaves GAP around).
    Each rectangle is the window itself; its title bar, `bar` high, goes above it."""
    if count <= 0:
        return []
    ax, ay, aw, ah = area
    columns, rows = shape(count, aw, ah, bar)
    w = max(1, math.floor(_tile_width(columns, rows, aw, ah, bar)))
    h = max(1, math.floor(w * 9 / 16))
    pitch = bar + h + GAP
    left = ax + (aw - (columns * w + (columns - 1) * GAP)) // 2
    top = ay + (ah - (rows * pitch - GAP)) // 2
    out = []
    for i in range(count):
        row, column = divmod(i, columns)
        # A short last row is centred too.
        in_row = min(columns, count - row * columns)
        shift = (columns - in_row) * (w + GAP) // 2
        out.append((left + shift + column * (w + GAP), top + row * pitch + bar, w, h))
    return out


def title_bar() -> int:
    """The height of the title bars the hyprbars plugin draws above windows, 0 without it."""
    try:
        option = json.loads(live._hyprctl("getoption", "plugin:hyprbars:bar_height", "-j") or "{}")
        return max(0, min(100, int(option.get("int", 0)))) if isinstance(option, dict) else 0
    except (ValueError, TypeError):
        return 0


def pages(count: int, per_page: int) -> int:
    return max(1, math.ceil(count / max(1, per_page)))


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
    """The open wall: its players, page and monitor."""

    def __init__(self):
        self._lock = threading.Lock()
        self._players: list[subprocess.Popen] = []
        self.page = 0
        self.pages = 1
        self.monitor = ""
        self.generation = 0     # counts openings and closings, for whoever watches the wall

    def open(self, session: syno.Session, cameras: list[syno.Camera], page: int, per_page: int,
             names: list[str] = ()) -> list[str]:
        """Shows page `page` (clamped) of `cameras` on the first connected monitor of
        `names`, replacing what the wall showed. Returns the ids shown. Raises RuntimeError
        when there is nothing to show or no monitor."""
        self.close()
        if not cameras:
            raise RuntimeError("no camera online")
        screen = monitor_area(monitors(), names)
        if screen is None:
            raise RuntimeError("no monitor found")
        per_page = max(1, per_page)
        total = pages(len(cameras), per_page)
        page = min(max(0, page), total - 1)
        shown = cameras[page * per_page:(page + 1) * per_page]
        # Ask for every address first: a failure leaves no half-open wall behind.
        urls = [live.stream_url(session, cam) for cam in shown]
        started = []
        try:
            for cam, url in zip(shown, urls):
                started.append(live.open_player(url, f"{cam.name} · Stationeye wall", WALL_ARGS))
        except RuntimeError:
            for process in started:
                _stop(process)
            raise
        with self._lock:
            self._players = started
            self.page, self.pages, self.monitor = page, total, screen["name"]
            self.generation += 1
        for process, rect in zip(started, cells(len(started), screen["area"], title_bar())):
            threading.Thread(target=place, args=(process.pid, screen["workspace"], rect), daemon=True).start()
        return [cam.id for cam in shown]

    def close(self) -> bool:
        """Closes every feed; returns whether the wall was open."""
        with self._lock:
            players, self._players = self._players, []
            if players:
                self.generation += 1
        for process in players:
            _stop(process)
        return bool(players)

    def is_open(self) -> bool:
        """Whether a feed is still running: closing every window by hand closes the wall."""
        with self._lock:
            return any(p.poll() is None for p in self._players)


def _stop(process: subprocess.Popen) -> None:
    if process.poll() is None:
        try:
            process.terminate()
        except OSError:
            pass
