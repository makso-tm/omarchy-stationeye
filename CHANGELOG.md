# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project uses [Semantic Versioning](https://semver.org/).

## [0.5.0] - 2026-12-26

### Added
- A camera wall: the panel, or a key binding, opens the live feeds of the online
  cameras in a fixed grid on one monitor, one floating `mpv` window per slot (2x2 by
  default, up to 4x4 with the `wallGrid` setting), a page at a time, with a
  placeholder in empty slots. `wallMonitor` can pin it to a monitor (#61).
- A motion-only camera wall: the grid shows just the cameras recording motion, each in
  its own slot until `wallLingerSec` seconds (30 by default) after its motion ends,
  with placeholders waiting in the free slots. Muted cameras stay off it (#62).
- A settings view in the panel: **Settings** changes every option (grid refresh,
  notifications, recent events, Home Mode quiet, event log, camera wall grid, monitor
  and linger), saved at once, and leads to the NAS connection form, which it replaces
  as the panel's button (#67).

### Changed
- The camera grid uses up to five columns of smaller tiles when the cameras would not
  fit the screen, and the panel can grow to the height of the bar's monitor; with more
  cameras than that, it scrolls (#59).
- The panel refreshes only the camera stills in view, cameras with motion first, and
  with many cameras in view it refreshes the others less often to keep the stills
  under about 20 Mbit/s. The grid refresh setting is now the shortest time between
  refreshes (#60).

### Fixed
- Edge cases at extreme sizes: running recordings no longer count against the history
  of finished events, so a finished event the panel offers stays playable; an alert of
  a camera new to the list waits until the panel has sent the mutes for that list, so
  a camera muted beyond the 1000 ids sent stays quiet when it returns; and the panel
  deduplicates saved mutes in linear time (#56).

## [0.4.6] - 2026-12-25

### Fixed
- After the panel and a running daemon turn out to speak different protocol versions,
  the panel keeps asking for a restart until a compatible daemon starts, and no longer
  sends it settings or commands. The setup form no longer hides the restart action,
  and the prompt stays while a restarted daemon has not answered yet (#33).
- IPC commands that need the daemon report `outdated: restart needed` or `not sent`
  instead of `ok` when the command was not sent (#33).
- Opening setup checks the saved NAS address once, however many bars show the widget,
  and cancelling setup before the saved settings arrive no longer starts a check
  (#39).
- The daemon no longer spins while disconnected after reloading an unusable
  configuration (#43).
- A motion recording that newer recordings push off the newest page no longer shows as
  finished while the camera is still recording: the daemon looks it up further back
  and ends it only when the NAS reports it finished, with the NAS's end time (#44).
- Muting or unmuting a camera keeps the mute of every other camera, also one the NAS
  does not list at the moment, so it stays muted when it comes back (#46).

## [0.4.5] - 2026-12-13

### Fixed
- Running setup again while the setup form is open only brings it forward; the
  NAS check and the account fields stay (#34).

## [0.4.4] - 2026-12-12

### Fixed
- When the NAS stops listing events while cameras keep working, the panel says that
  motion alerts are not coming, also before any event has been read, and the bar
  tooltip adds "no motion alerts", also during a motion alert, until events work
  again (#26).
- Closing the connect form drops its unsaved edits: opening it again shows the
  saved settings and checks the saved address right away. Until the saved
  settings arrive, also while the daemon restarts, the form waits instead of taking
  input that would be lost (#27).
- A recording whose download ends early is not played: the panel shows the error
  and nothing partial is left on disk (#28).

## [0.4.3] - 2026-12-06

### Fixed
- "Recent events" starts afresh whenever Stationeye connects (a restart, a
  reload, the NAS coming back, or another NAS saved in the connect form): no more
  events without a camera name from before, and no finished event stuck on
  "now". Events from before the reconnect still do not pop up (#21).

## [0.4.2] - 2026-12-06

Fixes from a code review.

### Fixed
- A NAS session that Stationeye gives up after an API error (when connecting or
  refreshing the camera list) is now logged out instead of being left open on
  the NAS (#18).
- The connect form, opened while the daemon was restarting or left without an
  answer when it exited, now fills in the saved address and account as soon as
  the daemon is back, without touching anything already typed (#19).

## [0.4.1] - 2026-12-06

Fixes from a code review.

### Fixed
- Stills keep refreshing after one could not be saved (for example a full disk);
  that camera recovers on its own once storage is writable again (#6).
- An error listing events no longer takes cameras, stills and live view offline:
  alerts pause and are retried with a growing wait of up to 60 s (#7).
- A settings file that is not valid UTF-8 or cannot be read is reported in the
  panel instead of crashing the daemon, and the connect form can replace it.
  The daemon also survives unexpected errors while connecting or checking (#8).
- Motion on a muted camera no longer lights up the bar; it keeps its tile badge
  and stays in the event list (#9).
- Opening the same camera twice in quick succession starts one player, not two
  (#10).

## [0.4.0] - 2026-12-06

### Added
- Recording playback: a click (or Enter) on a finished event in "Recent events"
  plays its recording in `mpv`; `p` plays the selected event, or on a camera tile
  that camera's latest event. The recording is downloaded over the pinned HTTPS
  connection into `$XDG_RUNTIME_DIR` with its progress shown in the row, and
  deleted when the window closes (at most 3 open, 512 MiB each).
- IPC `play <event id>` and `playLatest`.
- A mock Surveillance Station (`tests/mock_nas.py`) and end-to-end tests that run
  the real daemon against it: login and 2-step verification, cameras and stills,
  motion alerts, mute and silence, Home Mode, live view, recordings, session
  expiry, a changed certificate, and the NAS going away and coming back.

### Changed
- Clicking an event plays its recording instead of opening live; an event still
  being recorded still opens live.
- Daemon protocol 4: restart the shell after updating.
- PTZ presets are left for later: they need a PTZ camera to be tested with.

## [0.3.0] - 2026-12-05

### Added
- Home Mode: a switch in the panel (and `h`) for Surveillance Station's Home
  Mode, read every 30 s so a change made in DS cam or the web UI shows up. A
  house icon in the bar while it keeps alerts quiet. If the account may not
  switch it, the panel says which setting to change.
- Setting `homeModeSilences` (default `true`): no notifications while Home Mode
  is on; events are still listed.
- Event log: with `eventLog` on, each event is appended to
  `~/.local/state/stationeye/events.jsonl` (JSON Lines, mode 600). It stays a
  single file of at most 5 MiB: the older half is dropped when it would grow past.
- IPC `homeMode on|off|toggle|status` and `toggleHome`.

### Changed
- Daemon protocol 3: restart the shell after updating.
- Surveillance Station without Home Mode still works; the switch is hidden.

## [0.2.0] - 2026-12-05

### Added
- Motion alerts. The daemon checks Surveillance Station's recordings every 3 s
  and treats a new motion-triggered recording as an event. Continuous recording
  is ignored.
- A desktop notification with the camera's still for each new event; clicking
  it opens that camera live.
- Bar icon states: a highlighted motion sensor while something moves, the number
  of events missed since the panel was last open, and a crossed-out sensor while
  silenced.
- Panel: "Recent events" (`recentEvents`, default 5), a motion badge on the
  tile of a camera that sees something, and a "Silence" row (30 min, 1 hour,
  8 hours, until woken) with an alerts switch in the header.
- Per-camera mute: right click on a tile, or `m`.
- Settings `desktop` (notifications on or off), `recentEvents` and `muted`.
- IPC: `latest`, `silence <minutes>`, `resume` and `toggleSilence`, with
  example key bindings in the README.

### Changed
- The bar icon's right click opens the latest event's camera live, and its middle
  click silences or wakes alerts (it used to reconnect; `r` in the panel still
  does).
- Omarchy's Do Not Disturb is respected: notifications go to its history and
  the icon stays calm.
- Daemon protocol 2: restart the shell after updating.

## [0.1.0] - 2026-12-05

### Added
- `stationeye` daemon (Python standard library only), run by the new `Service.qml`
  service entry point and talking JSON lines to the shell.
- Connect form in the panel: NAS address, certificate pinning by SHA-256, DSM user
  and password (kept in the GNOME keyring), optional 2-step verification with a
  remembered device token, and other addresses such as a Tailscale name.
- Panel with a grid of camera stills that refresh only while it is open
  (`snapshotIntervalSec`, default 3 s), keyboard navigation and `1`–`9` shortcuts.
- Live feeds in `mpv` over Surveillance Station's RTSP, one window per camera; the
  stream address goes to mpv on stdin.
- Bar icon states for not set up, connecting, online, unreachable NAS, failed login
  and a changed certificate.
- `stationeye` command: `setup`, `check`, `snapshot`, `live`.
- IPC target `io.github.makso-tm.stationeye`: `toggle`, `live`, `cameras`, `reload`,
  `restart`, `setup`, `status`.
- English and Slovak strings, unit tests, `tests/check.sh` and CI.

## [0.0.1] - 2026-12-05

### Added
- Project skeleton: manifest, placeholder bar widget, license, README.
