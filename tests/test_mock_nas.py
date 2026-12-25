"""The real daemon (`stationeye watch`) against the mock Surveillance Station in mock_nas.py.

External programs are replaced by stubs on PATH that record how they were called:
secret-tool (answers with the test password), notify-send, mpv and hyprctl.
"""

import json
import os
import queue
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from stationeye import daemon
from tests import mock_nas

ROOT = Path(__file__).resolve().parent.parent

STUBS = {
    "secret-tool": """#!/usr/bin/env bash
case "$1" in
  lookup) for a in "$@"; do [ "$a" = device ] && exit 1; done; printf '%s' "$STATIONEYE_TEST_PASSWORD" ;;
  store) cat >/dev/null ;;
esac
""",
    "notify-send": """#!/usr/bin/env bash
python3 -c 'import json,sys; print(json.dumps(sys.argv[1:]))' "$@" >> "$STUB_LOG/notify"
echo 1
""",
    # The record is written in one go, before the PID that makes the "window" appear, so
    # the daemon reports a player open only once its record is complete.
    "mpv": """#!/usr/bin/env bash
last="${@: -1}"
size=""
[ -f "$last" ] && size=$(stat -c %s "$last")
input=""
[[ " $* " == *" --playlist=- "* ]] && input=$(cat)
record=$(python3 -c 'import json,sys; print(json.dumps({"argv": sys.argv[3:], "size": sys.argv[1], "stdin": sys.argv[2]}))' "$size" "$input" "$@")
printf '%s\\n' "$record" >> "$STUB_LOG/mpv"
echo $$ >> "$STUB_LOG/pids"
# A wall feed keeps playing until the daemon stops it.
[ -n "$STUB_MPV_STAY" ] && exec sleep 60
""",
    "hyprctl": """#!/usr/bin/env bash
if [ "$1" = clients ]; then
  python3 -c 'import json,sys; print(json.dumps([{"pid": int(p)} for p in open(sys.argv[1]).read().split()]))' "$STUB_LOG/pids" 2>/dev/null || echo '[]'
elif [ "$1" = monitors ]; then
  echo '[{"name": "DP-1", "x": 0, "y": 0, "width": 1920, "height": 1080, "scale": 1, "transform": 0,
          "reserved": [0, 30, 0, 0], "focused": true, "activeWorkspace": {"id": 3}}]'
else
  python3 -c 'import json,sys; print(json.dumps(sys.argv[1:]))' "$@" >> "$STUB_LOG/hyprctl"
  echo ok
fi
""",
}


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # A stopped player the daemon has not reaped yet still has a PID.
    try:
        return Path(f"/proc/{pid}/stat").read_text().split(") ")[-1][0] != "Z"
    except OSError:
        return False


def wait_for_records(path, count=1, timeout=5.0):
    """A stub's JSON records once `count` of them are complete: a player started just before
    may still be writing its record. Raises AssertionError if they do not appear in time."""
    deadline = time.monotonic() + timeout
    while True:
        text = path.read_text() if path.exists() else ""
        lines = [line for line in text.split("\n")[:-1] if line]   # complete lines only
        if len(lines) >= count:
            return [json.loads(line) for line in lines]
        if time.monotonic() >= deadline:
            raise AssertionError(f"timed out waiting for {count} record(s) in {path.name}, have {len(lines)}")
        time.sleep(0.05)


class WaitForRecords(unittest.TestCase):
    """The helper the player tests use instead of reading the stub's log right away."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.log = Path(self.tmp.name) / "mpv"

    def test_waits_for_a_delayed_record(self):
        def write():
            time.sleep(0.3)
            with self.log.open("a") as f:
                f.write('{"size": "4"')          # half a record first
                f.flush()
                time.sleep(0.2)
                f.write('}\n')
        writer = threading.Thread(target=write)
        writer.start()
        self.addCleanup(writer.join)
        self.assertEqual(wait_for_records(self.log, timeout=5), [{"size": "4"}])

    def test_missing_record_fails_in_time(self):
        started = time.monotonic()
        with self.assertRaises(AssertionError):
            wait_for_records(self.log, timeout=0.3)
        self.assertLess(time.monotonic() - started, 2)


@unittest.skipUnless(mock_nas.have_openssl(), "needs openssl for the test certificate")
class Daemon(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.cert, self.key = mock_nas.make_cert(base)
        self.nas = mock_nas.MockNas(self.cert, self.key).start()
        self.addCleanup(self.nas.stop)

        bin_dir, self.logs = base / "bin", base / "logs"
        bin_dir.mkdir()
        self.logs.mkdir()
        (self.logs / "pids").write_text("")
        for name, body in STUBS.items():
            path = bin_dir / name
            path.write_text(body)
            path.chmod(0o755)
        for sub in ("config", "runtime", "state"):
            (base / sub).mkdir(mode=0o700)
        (base / "config" / "stationeye").mkdir(mode=0o700)
        (base / "config" / "stationeye" / "env").write_text(
            f"STATIONEYE_HOST=127.0.0.1:{self.nas.port}\n"
            f"STATIONEYE_CERT_SHA256={mock_nas.fingerprint(self.cert)}\n"
            "STATIONEYE_USER=viewer\n")
        self.runtime = base / "runtime"
        self.env = {
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ.get('PATH', '/usr/bin')}",
            "XDG_CONFIG_HOME": str(base / "config"),
            "XDG_RUNTIME_DIR": str(self.runtime),
            "XDG_STATE_HOME": str(base / "state"),
            "STATIONEYE_TEST_PASSWORD": "secret",
            "STUB_LOG": str(self.logs),
        }
        self.proc = None

    def start(self):
        self.proc = subprocess.Popen(
            [sys.executable, str(ROOT / "bin" / "stationeye"), "watch"], env=self.env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.lines: queue.Queue = queue.Queue()

        def read():
            for line in self.proc.stdout:
                self.lines.put(json.loads(line))

        threading.Thread(target=read, daemon=True).start()
        self.addCleanup(self.stop)

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.stdin.close()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        if self.proc:
            self.proc.stdout.close()

    def send(self, **msg):
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def expect(self, test, timeout=10.0, what=""):
        """The first message from the daemon that passes `test`."""
        deadline = time.monotonic() + timeout
        seen = []
        while time.monotonic() < deadline:
            try:
                msg = self.lines.get(timeout=max(0.05, deadline - time.monotonic()))
            except queue.Empty:
                break
            seen.append(msg)
            if test(msg):
                return msg
        self.fail(f"no {what or 'matching message'} within {timeout}s; got {seen[-8:]}")

    def online(self):
        self.start()
        self.expect(lambda m: m["t"] == "hello", what="hello")
        self.expect(lambda m: m["t"] == "status" and m["state"] == "online", what="online")

    def log_lines(self, name):
        path = self.logs / name
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def player_runs(self, count=1, timeout=5.0):
        return wait_for_records(self.logs / "mpv", count, timeout)

    # ---------------------------------------------------------------- tests

    def test_connects_and_lists_cameras(self):
        self.online()
        cams = self.expect(lambda m: m["t"] == "cameras", what="cameras")["cameras"]
        self.assertEqual([(c["id"], c["name"]) for c in cams], [("7", "Garden"), ("8", "Gate")])
        self.send(cmd="watch", on=True, interval=1)
        snap = self.expect(lambda m: m["t"] == "snapshot", what="snapshot")
        path = self.runtime / "stationeye" / "snapshots" / f"{snap['camera']}.jpg"
        self.assertEqual(path.read_bytes(), mock_nas.JPEG)

    def assert_still_online(self):
        while True:
            try:
                msg = self.lines.get_nowait()
            except queue.Empty:
                return
            self.assertFalse(msg["t"] == "status" and msg["state"] != "online", msg)

    def test_motion_alerts_once_and_ends(self):
        now = int(time.time())
        self.nas.state.add_event(100, 7, now - 600, recording=False, stop=now - 590)   # old history
        self.online()
        seed = self.expect(lambda m: m["t"] == "event", what="seeded event")
        self.assertTrue(seed["seed"])
        self.send(cmd="alerts", desktop=True, silenced=False, muted=[], labels={"motion": "Motion"})
        self.nas.state.add_event(101, 8, now)
        start = self.expect(lambda m: m["t"] == "event" and m["id"] == "101", what="new event")
        self.assertEqual((start["phase"], start["seed"], start["camera"]), ("start", False, "8"))
        deadline = time.monotonic() + 10
        while not self.log_lines("notify") and time.monotonic() < deadline:
            time.sleep(0.1)
        [argv] = self.log_lines("notify")
        self.assertEqual(argv[-2:], ["Motion · Gate", time.strftime("%H:%M:%S", time.localtime(now))])
        self.assertIn('--hint=string:omarchy-exec-argv:["omarchy-shell", "io.github.makso-tm.stationeye", "live", "8"]', argv)
        self.assertTrue(any(a.startswith("--hint=string:image-path:") for a in argv))
        self.nas.state.end_event(101, now + 20)
        end = self.expect(lambda m: m["t"] == "event" and m["id"] == "101", what="end")
        self.assertEqual((end["phase"], end["end"]), ("end", (now + 20) * 1000))
        self.assertEqual(len(self.log_lines("notify")), 1)

    def test_running_recording_pushed_off_the_newest_page_keeps_running(self):
        # #44: thirty newer recordings push a running one to 31st place.
        now = int(time.time())
        self.online()
        self.nas.state.add_event(101, 8, now)
        self.expect(lambda m: m["t"] == "event" and m["id"] == "101", what="start")
        for i in range(daemon.EVENT_PAGE):
            self.nas.state.add_event(300 + i, 7, now + 1 + i, recording=False, stop=now + 2 + i, label=1)
        self.nas.state.event_offsets.clear()
        deadline = time.monotonic() + 3 * daemon.EVENT_POLL
        while time.monotonic() < deadline:
            try:
                msg = self.lines.get(timeout=max(0.05, deadline - time.monotonic()))
            except queue.Empty:
                continue
            self.assertFalse(msg["t"] == "event" and msg["id"] == "101", msg)
        # It was looked up further back, not ended.
        self.assertIn(daemon.EVENT_PAGE, self.nas.state.event_offsets)
        # The NAS reports it finished: one end, with the NAS's end time.
        self.nas.state.end_event(101, now + 40)
        end = self.expect(lambda m: m["t"] == "event" and m["id"] == "101", what="end")
        self.assertEqual((end["phase"], end["end"]), ("end", (now + 40) * 1000))

    def test_muted_and_silenced_cameras_do_not_notify(self):
        self.online()
        self.send(cmd="alerts", desktop=True, silenced=False, muted=["8"])
        now = int(time.time())
        self.nas.state.add_event(201, 8, now)
        self.expect(lambda m: m["t"] == "event" and m["id"] == "201", what="event")
        self.send(cmd="alerts", desktop=True, silenced=True, muted=[])
        self.nas.state.add_event(202, 7, now)
        self.expect(lambda m: m["t"] == "event" and m["id"] == "202", what="event")
        time.sleep(1)
        self.assertEqual(self.log_lines("notify"), [])

    def test_home_mode(self):
        self.online()
        self.assertEqual(self.expect(lambda m: m["t"] == "home", what="home")["on"], False)
        self.send(cmd="home", on=True)
        self.assertEqual(self.expect(lambda m: m["t"] == "home", what="home")["on"], True)
        self.assertTrue(self.nas.state.home)
        self.nas.state.home_allowed = False
        self.send(cmd="home", on=False)
        msg = self.expect(lambda m: m["t"] == "home", what="home")
        self.assertIn("privilege profile", msg["message"])
        self.assertTrue(self.nas.state.home)

    def test_live_feed_address_goes_to_mpv_on_stdin(self):
        self.online()
        self.send(cmd="live", camera="7")
        self.assertTrue(self.expect(lambda m: m["t"] == "live", what="live")["ok"])
        [run] = self.player_runs()
        self.assertEqual(run["stdin"], "rtsp://stream:key@127.0.0.1:554/7")
        self.assertFalse(any("rtsp://" in a for a in run["argv"]))

    def pids(self):
        return [int(p) for p in (self.logs / "pids").read_text().split()]

    def test_camera_wall_opens_pages_and_closes(self):
        """#61: a fixed grid, one player per slot, each placed on the monitor, a page at a time."""
        for i in range(9, 12):
            self.nas.state.cameras.append({"id": i, "newName": f"Cam {i}", "status": 1, "enabled": True,
                                           "vendor": "Test", "model": "C"})
        self.env["STUB_MPV_STAY"] = "1"
        self.online()
        self.expect(lambda m: m["t"] == "cameras", what="cameras")
        self.send(cmd="wall", action="open", grid=[2, 2], monitors=["HDMI-A-9"])   # not connected
        shown = self.expect(lambda m: m["t"] == "wall", what="wall")
        self.assertEqual((shown["open"], shown["page"], shown["pages"], shown["monitor"]), (True, 0, 2, "DP-1"))
        self.assertEqual(shown["slots"], ["7", "8", "9", "10"])
        runs = self.player_runs(4)
        self.assertEqual(sorted(r["stdin"] for r in runs),
                         sorted(f"rtsp://stream:key@127.0.0.1:554/{i}" for i in (7, 8, 9, 10)))
        for run in runs:
            self.assertIn("--hwdec=auto", run["argv"])
            self.assertFalse(any("rtsp://" in a for a in run["argv"]))
        # Each window goes to the monitor's workspace, floats, and gets its slot.
        def moves():
            return [c for c in self.log_lines("hyprctl") if "window.move({ x =" in c[-1]]
        self.wait_for(lambda: len(moves()) >= 4, what="placed windows")
        spots = sorted(tuple(int(v) for v in re.findall(r"[xy] = (\d+)", c[-1])) for c in moves())
        self.assertEqual(len(set(spots)), 4)
        self.assertTrue(all(8 <= x < 1920 and 38 <= y < 1080 for x, y in spots), spots)
        self.assertTrue(any('workspace = "3"' in c[-1] for c in self.log_lines("hyprctl")))
        first_page = self.pids()

        # The last page: one feed, placeholders in the other three slots.
        self.send(cmd="wall", action="next", grid=[2, 2], monitors=[])
        shown = self.expect(lambda m: m["t"] == "wall", what="second page")
        self.assertEqual((shown["page"], shown["slots"]), (1, ["11", None, None, None]))
        runs = self.player_runs(8)[4:]
        self.assertEqual(sum(1 for r in runs if any(a.startswith("av://lavfi:") for a in r["argv"])), 3)
        self.wait_for(lambda: not any(_alive(pid) for pid in first_page), what="first page stopped")
        self.send(cmd="wall", action="next", grid=[2, 2], monitors=[])        # wraps around
        self.assertEqual(self.expect(lambda m: m["t"] == "wall", what="first page")["page"], 0)

        self.send(cmd="wall", action="close")
        self.assertFalse(self.expect(lambda m: m["t"] == "wall", what="closed")["open"])
        self.wait_for(lambda: not any(_alive(pid) for pid in self.pids()), what="players stopped")

    def test_motion_wall_keeps_cameras_in_their_slots(self):
        """#62: empty slots wait with placeholders; a camera with motion takes a free slot
        and keeps it, and leaves once its recording has ended and the linger is over."""
        self.env["STUB_MPV_STAY"] = "1"
        self.online()
        self.expect(lambda m: m["t"] == "cameras", what="cameras")
        self.send(cmd="wall", action="motion", grid=[2, 2], monitors=[], linger=0, waiting="Waiting")
        shown = self.expect(lambda m: m["t"] == "wall", what="motion wall")
        self.assertEqual((shown["open"], shown["mode"], shown["slots"]), (True, "motion", [None] * 4))
        placeholders = self.player_runs(4)
        self.assertTrue(all(any(a.startswith("av://lavfi:") and "text='Waiting'" in a for a in r["argv"])
                            for r in placeholders))

        now = int(time.time())
        self.nas.state.add_event(400, 8, now)                       # motion on the Gate camera
        shown = self.expect(lambda m: m["t"] == "wall" and m.get("cameras"), timeout=15, what="feed joins")
        self.assertEqual(shown["slots"], ["8", None, None, None])
        runs = self.player_runs(5)
        self.assertEqual(runs[4]["stdin"], "rtsp://stream:key@127.0.0.1:554/8")

        self.nas.state.add_event(401, 7, now + 1)                   # then on the Garden camera
        shown = self.expect(lambda m: m["t"] == "wall" and len(m.get("cameras", [])) == 2, timeout=15,
                            what="second feed")
        self.assertEqual(shown["slots"], ["8", "7", None, None])    # 8 stays where it was

        self.nas.state.end_event(400, now + 2)
        shown = self.expect(lambda m: m["t"] == "wall" and m.get("cameras") == ["7"], timeout=15,
                            what="first feed leaves")
        self.assertEqual(shown["slots"], [None, "7", None, None])   # 7 does not move
        runs = self.player_runs(7)
        self.assertTrue(any(a.startswith("av://lavfi:") for a in runs[6]["argv"]))   # slot 0 waits again
        self.assertEqual(len(runs), 7, "the other slots keep their windows")

    def test_stopping_the_daemon_with_a_signal_closes_the_wall(self):
        """#72: the shell stops the daemon with SIGTERM; no wall window may outlive it."""
        self.env["STUB_MPV_STAY"] = "1"
        self.online()
        self.expect(lambda m: m["t"] == "cameras", what="cameras")
        self.send(cmd="wall", action="open", grid=[2, 2], monitors=[])
        self.assertTrue(self.expect(lambda m: m["t"] == "wall", what="wall")["open"])
        self.player_runs(4)
        pids = self.pids()
        self.proc.send_signal(signal.SIGTERM)
        self.assertEqual(self.proc.wait(10), 0)
        self.wait_for(lambda: not any(_alive(pid) for pid in pids), what="players stopped")

    def test_new_settings_change_the_open_wall_in_place(self):
        """#75: a new grid or linger reaches the open wall without the user reopening it."""
        self.env["STUB_MPV_STAY"] = "1"
        self.online()
        self.expect(lambda m: m["t"] == "cameras", what="cameras")
        self.send(cmd="wall", action="motion", grid=[2, 2], monitors=[], linger=30, waiting="W")
        self.assertEqual(self.expect(lambda m: m["t"] == "wall", what="motion wall")["slots"], [None] * 4)
        self.send(cmd="wall", action="update", grid=[1, 1], monitors=["ignored"], linger=0, waiting="W")
        shown = self.expect(lambda m: m["t"] == "wall", what="updated wall")
        self.assertEqual((shown["mode"], shown["slots"], shown["monitor"]), ("motion", [None], "DP-1"))

    def test_camera_wall_reports_closed_when_its_windows_are(self):
        self.env["STUB_MPV_STAY"] = "1"
        self.online()
        self.expect(lambda m: m["t"] == "cameras", what="cameras")
        self.send(cmd="wall", action="open", grid=[2, 2], monitors=[])
        self.assertTrue(self.expect(lambda m: m["t"] == "wall", what="wall")["open"])
        self.player_runs(4)                                         # 2 feeds, 2 placeholders
        for pid in self.pids():
            os.kill(pid, signal.SIGTERM)
        self.assertFalse(self.expect(lambda m: m["t"] == "wall", what="closed by hand")["open"])

    def test_plays_a_recording_and_cleans_up(self):
        now = int(time.time())
        self.nas.state.add_event(300, 7, now - 60, recording=False, stop=now - 30)
        self.nas.state.recordings["300"] = mock_nas.MP4
        self.online()
        self.expect(lambda m: m["t"] == "event" and m["id"] == "300", what="seeded event")
        self.send(cmd="play", event="300")
        self.expect(lambda m: m["t"] == "play" and m["phase"] == "open", what="recording open")
        [run] = self.player_runs()
        self.assertEqual(int(run["size"]), len(mock_nas.MP4))
        path = Path(run["argv"][-1])
        self.assertEqual(path.parent, self.runtime / "stationeye" / "recordings")
        self.assertNotIn(str(self.nas.port), " ".join(run["argv"]))
        deadline = time.monotonic() + 5
        while path.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertFalse(path.exists(), "the recording is deleted once mpv exits")

    def test_cut_short_recording_is_not_played(self):
        """#28: a download that ends before its Content-Length is an error, not a recording."""
        now = int(time.time())
        self.nas.state.add_event(310, 7, now - 60, recording=False, stop=now - 30)
        self.nas.state.recordings["310"] = mock_nas.MP4
        self.nas.state.cut_short.add("310")
        self.online()
        self.expect(lambda m: m["t"] == "event" and m["id"] == "310", what="seeded event")
        self.send(cmd="play", event="310")
        msg = self.expect(lambda m: m["t"] == "play" and m["phase"] in ("error", "open"), what="play result")
        self.assertEqual(msg["phase"], "error")
        self.assertIn("ended after", msg["message"])
        self.assertEqual(self.log_lines("mpv"), [])
        folder = self.runtime / "stationeye" / "recordings"
        self.assertEqual(list(folder.iterdir()) if folder.exists() else [], [])

    def test_recording_without_a_length_plays(self):
        now = int(time.time())
        self.nas.state.add_event(320, 7, now - 60, recording=False, stop=now - 30)
        self.nas.state.recordings["320"] = mock_nas.MP4
        self.nas.state.unsized.add("320")
        self.online()
        self.expect(lambda m: m["t"] == "event" and m["id"] == "320", what="seeded event")
        self.send(cmd="play", event="320")
        self.expect(lambda m: m["t"] == "play" and m["phase"] == "open", what="recording open")
        [run] = self.player_runs()
        self.assertEqual(int(run["size"]), len(mock_nas.MP4))

    def test_missing_recording_and_ongoing_event(self):
        now = int(time.time())
        self.nas.state.add_event(400, 7, now - 60, recording=False, stop=now - 30)
        self.online()
        self.expect(lambda m: m["t"] == "event" and m["id"] == "400", what="seeded event")
        self.send(cmd="play", event="400")
        msg = self.expect(lambda m: m["t"] == "play" and m["phase"] == "error", what="error")
        self.assertIn("no longer has", msg["message"])
        self.nas.state.add_event(401, 8, now)
        self.expect(lambda m: m["t"] == "event" and m["id"] == "401", what="event")
        self.send(cmd="play", event="401")
        self.assertEqual(self.expect(lambda m: m["t"] == "live", what="live")["camera"], "8")

    def test_event_errors_leave_cameras_working(self):
        """#7: a failing event list pauses alerts only; #26: and the panel is told."""
        self.online()
        self.nas.state.failing[("SYNO.SurveillanceStation.Event", "List")] = 401
        down = self.expect(lambda m: m["t"] == "events", what="alerts unavailable")
        self.assertFalse(down["ok"])
        self.assertTrue(down["message"])
        time.sleep(7)                                      # a few failed checks
        self.assert_still_online()
        self.send(cmd="live", camera="7")
        self.assertTrue(self.expect(lambda m: m["t"] == "live", what="live")["ok"])
        self.send(cmd="snapshot", camera="8")
        self.expect(lambda m: m["t"] == "snapshot" and m["camera"] == "8", what="snapshot")
        del self.nas.state.failing[("SYNO.SurveillanceStation.Event", "List")]
        self.nas.state.add_event(600, 7, int(time.time()))
        self.assertTrue(self.expect(lambda m: m["t"] == "events", timeout=15, what="alerts back")["ok"])
        self.expect(lambda m: m["t"] == "event" and m["id"] == "600", timeout=15, what="event after recovery")

    def wait_for(self, check, timeout=10.0, what=""):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if check():
                return
            time.sleep(0.05)
        self.fail(f"timed out waiting for {what}")

    def test_abandoned_sessions_are_logged_out(self):
        """#18: a session given up after an API error is logged out, on connecting and later."""
        state = self.nas.state
        state.errors[("SYNO.SurveillanceStation.Info", "GetInfo")] = 117
        self.start()
        self.expect(lambda m: m["t"] == "status" and m["state"] == "offline", what="offline")
        self.wait_for(lambda: "sid-1" in state.logouts, what="logout of the first session")
        self.expect(lambda m: m["t"] == "status" and m["state"] == "online", what="online after retry")
        # A camera list that fails right after login gives that session up too.
        state.errors[("SYNO.SurveillanceStation.Camera", "List")] = 117
        self.send(cmd="reload")
        self.expect(lambda m: m["t"] == "status" and m["state"] == "offline", what="offline")
        failed = f"sid-{state.next_sid}"
        self.wait_for(lambda: failed in state.logouts, what="logout of the failed session")

    def test_a_slow_logout_does_not_hold_up_the_retry(self):
        state = self.nas.state
        state.logout_delay = 8.0
        state.errors[("SYNO.SurveillanceStation.Info", "GetInfo")] = 117
        self.start()
        self.expect(lambda m: m["t"] == "status" and m["state"] == "offline", what="offline")
        self.expect(lambda m: m["t"] == "status" and m["state"] == "online", timeout=5, what="online")

    def test_reconnecting_sends_the_history_again(self):
        """#21: after a reconnect the current events come again as history, without alerts."""
        now = int(time.time())
        self.nas.state.add_event(700, 7, now - 600, recording=False, stop=now - 590)
        self.nas.state.add_event(701, 8, now - 30)                  # still recording
        self.online()
        self.send(cmd="alerts", desktop=True, silenced=False, muted=[])
        first = {self.expect(lambda m: m["t"] == "event", what="seed")["id"] for _ in range(2)}
        self.assertEqual(first, {"700", "701"})
        self.nas.state.end_event(701, now)
        self.send(cmd="reload")
        self.expect(lambda m: m["t"] == "status" and m["state"] == "connecting", what="connecting")
        again = [self.expect(lambda m: m["t"] == "event", what="seed again") for _ in range(2)]
        self.assertEqual({m["id"] for m in again}, {"700", "701"})
        self.assertTrue(all(m["seed"] for m in again))
        self.assertEqual({m["id"]: m["phase"] for m in again}["701"], "end")
        time.sleep(1)
        self.assertEqual(self.log_lines("notify"), [])

    def test_relogin_after_the_session_expires(self):
        self.online()
        self.nas.state.expire_sessions()
        self.nas.state.add_event(500, 7, int(time.time()))
        self.expect(lambda m: m["t"] == "event" and m["id"] == "500", what="event after relogin")
        self.assertGreaterEqual(self.nas.state.next_sid, 2)

    def test_a_changed_certificate_stops_everything(self):
        self.online()
        other_cert, other_key = mock_nas.make_cert(Path(self.tmp.name), "other")
        self.nas.use_cert(other_cert, other_key)
        msg = self.expect(lambda m: m["t"] == "status" and m["state"] != "online", what="status")
        self.assertEqual(msg["state"], "cert")
        calls = len(self.nas.state.calls)
        time.sleep(4)
        self.assertEqual(len(self.nas.state.calls), calls, "nothing is sent to the impostor")

    def test_reconnects_when_the_nas_comes_back(self):
        self.online()
        port = self.nas.port
        self.nas.stop()
        self.expect(lambda m: m["t"] == "status" and m["state"] == "offline", what="offline")
        self.nas = mock_nas.MockNas(self.cert, self.key, port).start()
        self.addCleanup(self.nas.stop)
        self.expect(lambda m: m["t"] == "status" and m["state"] == "online", timeout=15, what="online")

    def test_unreadable_settings_are_reported_and_fixable(self):
        """#8: malformed settings keep the daemon alive and the connect form can replace them."""
        env_file = Path(self.env["XDG_CONFIG_HOME"]) / "stationeye" / "env"
        env_file.write_bytes(b"STATIONEYE_HOST=\xff\xfe\n")
        self.start()
        msg = self.expect(lambda m: m["t"] == "status" and m["state"] == "unconfigured", what="status")
        self.assertIn("UTF-8", msg["message"])
        self.send(cmd="setup.save", host=f"127.0.0.1:{self.nas.port}",
                  pin=mock_nas.fingerprint(self.cert), user="viewer", password="secret", fallbacks=[])
        saved = self.expect(lambda m: m["t"] == "setup" and m.get("op") == "save", what="save")
        self.assertTrue(saved["ok"], saved)
        self.expect(lambda m: m["t"] == "status" and m["state"] == "online", what="online")
        self.assertIn("STATIONEYE_USER=viewer", env_file.read_text())
        self.assertIsNone(self.proc.poll())

    def test_two_step_login_needs_the_connect_form(self):
        self.nas.state.otp_required = True
        self.start()
        msg = self.expect(lambda m: m["t"] == "status" and m["state"] == "auth", what="auth")
        self.assertIn("2-step", msg["message"])


if __name__ == "__main__":
    unittest.main()
