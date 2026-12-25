# Stationeye

Synology Surveillance Station in your [Omarchy](https://omarchy.org) bar:
motion alerts with a still, a grid of camera stills, and one-click live feeds
in `mpv`.

![The Stationeye panel: six cameras, one of them seeing motion, and recent events](preview.png)

The cameras and stills shown are made up, served by the test Surveillance Station
in `tests/mock_nas.py`.

Plugin ID: `io.github.makso-tm.stationeye`

```
Surveillance Station ──HTTPS Web API (pinned)──▶ stationeye watch ──JSON lines──▶ Service.qml ──▶ bar icon + panel
Surveillance Station ──RTSP──────────────────────▶ mpv  (one window per camera)
```

- **See every camera at a glance.** Click the icon for a grid of stills that
  refreshes every few seconds while the panel is open, and only then. Surveillance
  Station always hands out stills at the camera's full resolution (about 0.3–0.8 MB
  each for a 4K camera); the panel decodes them at tile size. Only the tiles in view
  are refreshed, cameras with motion first, and with many cameras the others refresh
  less often so the stills stay under about 20 Mbit/s.
- **Get told when something moves.** When a camera starts a motion recording,
  the icon lights up and a notification with the camera's still pops up; click
  it to watch live. Silence alerts for a while, mute single cameras, and Do Not
  Disturb is respected.
- **Go live in one click.** Click a camera (or press `1`–`9`) to open its live feed
  in `mpv`. Opening a camera that is already open brings its window to the front.
- **Replay what happened.** Click a past event to play its recording.
- **Stays on your network.** Stationeye talks only to your NAS, over HTTPS with its
  certificate pinned. Nothing goes to the cloud.

## Requirements

- Omarchy with its built-in bar (`omarchy-shell`)
- A Synology NAS with DSM 7 and Surveillance Station 9, reachable from your machine
- The programs below, from these Arch packages. A standard Omarchy install
  already has them. Without Python the panel says so; without one of the others,
  only the feature it serves fails, with an error in the panel or the shell log.

### External dependencies

| Program | Package | Used for |
|---|---|---|
| `python3` (3.11 or newer) | `python` | The background daemon (standard library only) |
| `mpv` | `mpv` | Live video and recordings |
| `notify-send` | `libnotify` | Motion notifications |
| `secret-tool` | `libsecret` | Keeping the password in the GNOME keyring |
| `openssl` | `openssl` | Showing the certificate's names in the connect form |
| `hyprctl` | `hyprland` | Focusing an already open video window |

Nothing is downloaded at install or run time, and no Python packages are needed.

### A DSM account for Stationeye

Create a dedicated account rather than using your own:

1. In DSM, open **Control Panel › User & Group** and create a user, e.g. `stationeye`.
2. Under **Applications**, allow **Surveillance Station** only.
3. In Surveillance Station, open **User** and give the account the **Manager**
   privilege profile. A Spectator profile can see stills but Surveillance Station
   refuses it the live stream address.

2-step verification is supported: the first login asks for a code, and the NAS then
remembers this computer.

## Install

```bash
omarchy plugin add https://github.com/makso-tm/omarchy-stationeye.git --enable
```

Stationeye is also listed in the
[Omarchy plugin marketplace](https://omarchyplugins.com/plugin.html?id=io.github.makso-tm.stationeye).

The icon appears on the right of the bar. Click it: until Stationeye is set up, the
panel opens on its connect form.

## Update

```bash
omarchy plugin update io.github.makso-tm.stationeye
```

## Usage

### Connect

1. **NAS:** type its address (port 5001 is assumed) and press **Find**. Stationeye
   shows the certificate's SHA-256 fingerprint; most NAS certificates are not publicly
   trusted, so turn on **Trust this NAS** after checking it.
2. **Account:** the DSM user and password. Turn on 2-step verification if the account
   uses it, or enter the code when asked.
3. **Other addresses (optional):** names that reach the same NAS away from home, such
   as a Tailscale name. Each must present the same certificate.

**Save** checks everything against the NAS before saving. To change it later, open
**Settings** at the bottom of the panel and choose **Connection…**. Leave the password
empty to keep the saved one.

You can also set up from a terminal: `bin/stationeye setup` in the plugin folder.

### Panel and keys

| Where | Action | What happens |
|---|---|---|
| Bar icon | Left click | Open or close the panel |
| | Right click | Live feed of the latest event's camera |
| | Middle click | Silence or wake alerts |
| Panel | Click a camera | Live feed |
| | Right click a camera | Mute or unmute its alerts |
| | Click an event | Play its recording (an event still recording: live feed) |
| | `h` `j` `k` `l` / arrows | Move around |
| | Enter / Space | Activate what is under the cursor |
| | `1`–`9` | Live feed of camera 1–9 |
| | `m` | Mute or unmute the camera under the cursor |
| | `s` | Silence or wake alerts |
| | `h` | Switch Home Mode |
| | `p` | Play the selected event's recording, or the selected camera's latest |
| | `r` | Reconnect |
| | Esc | Close |

| Icon | Meaning |
|---|---|
| Motion sensor, highlighted | A camera sees motion right now |
| Camera with a number | Connected; that many events since you last opened the panel |
| Crossed-out motion sensor | Alerts are silenced |
| House | Home Mode is on and keeps notifications quiet |
| Camera | Connected |
| Camera, dimmed | Starting or connecting |
| Crossed-out camera, highlighted | Not reachable, login failed or certificate changed: open the panel to see why |
| Crossed-out camera, dimmed | Not set up |

### Motion alerts

Surveillance Station gives third-party apps no push channel, so Stationeye
checks its recordings every 3 seconds. A recording started by motion (or another
event such as an alarm input) is an event; continuous recording is not. So a
camera alerts only when Surveillance Station records on motion for it, as with a
"continuous plus motion" schedule. An event shows up a few seconds after it
starts.

- **Notifications** show the camera and a still; clicking one opens that camera
  live. Turn them off with the `desktop` setting and keep only the icon and the
  panel.
- **Silence** (the panel's switch or buttons, a middle click on the icon, or `s`)
  stops notifications for 30 minutes, 1 hour, 8 hours, or until you wake it.
  Events are still listed.
- **Mute** a camera with a right click on its tile, or `m`.
- **Do Not Disturb:** Omarchy files the notifications straight into its history
  and the icon stays calm.

Events that happened while Stationeye was not running don't pop up; the panel
lists the latest ones after it connects.

### Home Mode

Surveillance Station's Home Mode switches to another recording schedule and
notification profile while someone is at home. The panel's Home Mode row (or
`h`) switches it; a change made in DS cam or the web UI shows up within 30
seconds. While it is on, Stationeye sends no notifications (turn
`homeModeSilences` off to keep them); events are still listed.

Switching needs a privilege profile that allows Home Mode. If the account may
not, the row says so; allow it in **Surveillance Station › User › Privilege
Profile**. A Surveillance Station without Home Mode just hides the row.

### Event log

With `eventLog` on, every event is appended to
`~/.local/state/stationeye/events.jsonl`, one JSON object per line:

```json
{"ts":1796500000000,"phase":"start","id":"1234560","camera":"7","camera_name":"Garden","kind":"motion","start":1796499992000,"end":null}
```

`phase` is `start` when an event begins and `end` when it is over (an event
first seen after it ended only has `end`). Times are milliseconds since the epoch. The file is
readable only by you and never grows past 5 MiB: when it would, the older half is
dropped, so it stays a single file. It holds no
addresses, passwords or stream addresses. Events listed after connecting are
not written again.

```bash
tail -F ~/.local/state/stationeye/events.jsonl | jq -r 'select(.phase=="start") | .camera_name'
```

### Live video

Live feeds use Surveillance Station's RTSP server (port 554). It sends the stream
chosen in Surveillance Station under **Live View › Stream Settings › Live view**: pick
the high-quality stream there for full-resolution live video. RTSP logs in
with Digest authentication, so no password crosses the network, but the video
itself is not encrypted: use it at home or over a VPN such as Tailscale or
WireGuard.

### Camera wall

**All cameras** under Camera wall in the panel shows the live feeds of the online
cameras in a fixed grid on one monitor, `wallGrid` columns by rows (2x2 by default;
3x2, 3x3, 4x3 and 4x4 too): one `mpv` window per slot, floating, sized and placed by
Stationeye, whatever layout your Hyprland uses. An empty slot holds a dark placeholder
window. The wall opens on the monitor of the bar whose panel you used (the focused
monitor from a key binding); `wallMonitor` pins it to a monitor by name, such as an
external display, whenever that one is connected. With more cameras than slots the
wall shows a page at a time; **Previous** and **Next** in the panel, or `nextWallPage`
from a key binding, turn the pages. **Close wall** closes every window, and so does
closing them all yourself. Feeds play without sound and with hardware decoding where
`mpv` can use it.

**Motion only** fills the same grid with just the cameras recording motion: a camera
takes a free slot when its motion recording starts and keeps it until `wallLingerSec`
seconds (30 by default) after the recording ends, unless new motion keeps it longer;
the other slots wait with a placeholder that says so. Feeds never move between slots.
With more cameras in motion than slots, those whose motion began last are shown. Muted
cameras stay off, while silence and Home Mode leave the wall alone, since you opened
it on purpose. A window you close stays closed until its slot changes.

Surveillance Station sends each feed at its live view stream (see Live video), and
four 4K streams take about 1 GB of memory and two to three CPU cores to decode. A wall
is much lighter when the live view stream is a lower one (for example 720p or less);
that choice also changes what other Surveillance Station clients show. A grid larger
than 2x2 is only practical with such a stream.

### Recordings

A finished event in "Recent events" plays its recording in `mpv`; on a camera
tile, `p` plays that camera's latest event. Stationeye downloads the recording
over the same pinned HTTPS connection into `$XDG_RUNTIME_DIR/stationeye/recordings/`
(in memory), shows the progress in the event row, plays it from there, and deletes
it when the window closes. At most 3 recordings are open at a time, each up to
512 MiB (a 30-second 4K recording is about 70 MB). An event that is still being
recorded opens the live feed instead.

### Keybindings and scripts

```bash
omarchy-shell io.github.makso-tm.stationeye toggle        # open or close the panel
omarchy-shell io.github.makso-tm.stationeye live 3        # live feed: position, id, or name prefix
omarchy-shell io.github.makso-tm.stationeye latest        # live feed of the latest event's camera
omarchy-shell io.github.makso-tm.stationeye wall          # camera wall: toggle, open, motion, close, next, prev or status
omarchy-shell io.github.makso-tm.stationeye silence 60    # silence alerts for 60 minutes (0 = until woken)
omarchy-shell io.github.makso-tm.stationeye resume        # wake alerts
omarchy-shell io.github.makso-tm.stationeye toggleSilence # silence until woken, or wake
omarchy-shell io.github.makso-tm.stationeye homeMode toggle # Home Mode: on, off, toggle or status
omarchy-shell io.github.makso-tm.stationeye playLatest     # play the latest event's recording
omarchy-shell io.github.makso-tm.stationeye play 1234567   # play an event's recording by id
omarchy-shell io.github.makso-tm.stationeye cameras       # list cameras
omarchy-shell io.github.makso-tm.stationeye reload        # reconnect
omarchy-shell io.github.makso-tm.stationeye status        # connection status
omarchy-shell io.github.makso-tm.stationeye setup         # open the connect form
```

To reach them from the keyboard (handy on a touchpad without a middle button),
add bindings to `~/.config/hypr/bindings.lua`, for example:

```lua
o.bind("SUPER + ALT + C", "Cameras", { ipc = "io.github.makso-tm.stationeye.toggle" })
o.bind("SUPER + ALT + V", "Latest camera live", { ipc = "io.github.makso-tm.stationeye.latest" })
o.bind("SUPER + ALT + X", "Silence camera alerts", { ipc = "io.github.makso-tm.stationeye.toggleSilence" })
o.bind("SUPER + ALT + H", "Surveillance Home Mode", { ipc = "io.github.makso-tm.stationeye.toggleHome" })
o.bind("SUPER + ALT + J", "Replay latest camera event", { ipc = "io.github.makso-tm.stationeye.playLatest" })
o.bind("SUPER + ALT + W", "Camera wall", { ipc = "io.github.makso-tm.stationeye.toggleWall" })
o.bind("SUPER + ALT + N", "Next camera wall page", { ipc = "io.github.makso-tm.stationeye.nextWallPage" })
o.bind("SUPER + ALT + M", "Motion camera wall", { ipc = "io.github.makso-tm.stationeye.toggleMotionWall" })
```

Bind any of these in `~/.config/hypr/bindings.lua`. The `stationeye` command in
`bin/` offers `setup`, `check`, `snapshot <camera> [file]` and `live <camera>`.

## Configuration

**Settings** at the bottom of the panel changes every option below (all but the muted
cameras, which `m` toggles on a camera tile) and leads to the NAS connection form.
Changes are saved at once and take effect without a restart. Omarchy has no settings
view of its own for plugin widgets yet; from a terminal or a script, `omarchy bar set`
changes the same values.

| Setting | Default | Meaning |
|---|---|---|
| `snapshotIntervalSec` | `3` | Shortest time between refreshes of a still while the panel is open (1–60); with many cameras in view it grows to keep the stills under about 20 Mbit/s. Set 10 or 30 for a slow link such as a VPN |
| `desktop` | `true` | Show notifications; `false` keeps alerts to the icon and the panel |
| `recentEvents` | `5` | How many events the panel lists (0–20; 0 hides them) |
| `muted` | `[]` | Camera ids that never alert |
| `homeModeSilences` | `true` | No notifications while Home Mode is on |
| `eventLog` | `false` | Append events to `~/.local/state/stationeye/events.jsonl` |
| `wallGrid` | `2x2` | Camera wall grid, columns x rows: `2x2`, `3x2`, `3x3`, `4x3` or `4x4` |
| `wallMonitor` | `""` | Monitor name to show the camera wall on when connected; empty: the bar's monitor |
| `wallLingerSec` | `30` | Seconds a camera stays on the motion-only wall after its motion ends (0–600) |

```bash
omarchy bar set io.github.makso-tm.stationeye snapshotIntervalSec 5 --json
omarchy bar set io.github.makso-tm.stationeye recentEvents 10 --json
```

The connection lives in `~/.config/stationeye/env`, which the connect form writes
(see `env.example`): the NAS address, other addresses, the pinned certificate
fingerprint and the user name. The password and the 2-step verification device
token are in the GNOME keyring, never in a file. Nothing machine-specific is kept
in this repository.

## Removal

```bash
omarchy plugin remove io.github.makso-tm.stationeye
rm -r ~/.config/stationeye ~/.local/state/stationeye "$XDG_RUNTIME_DIR/stationeye"
secret-tool clear application stationeye
```

In DSM you can then delete the Stationeye account.

## What it touches

- **Network:** only your NAS. HTTPS (DSM's port, 5001 by default) with the
  certificate pinned: a connection presenting any other certificate is dropped
  before anything is sent; recordings come the same way, only when you play one.
  RTSP (port 554) from the NAS for live video, started only when you open a camera
  or the camera wall.
- **Background processes:** `stationeye watch` (Python), run by the shell while the
  plugin is enabled. It logs in, checks for new recordings every 3 seconds,
  refreshes the camera list and reads Home Mode every 30 seconds, and fetches the stills
  in view while the panel is open and one for each notification. `mpv`, one per open
  live feed, wall feed or recording;
  `notify-send` for each notification.
- **Files:** `~/.config/stationeye/env` (mode 600); camera stills and the last
  20 notification stills, and recordings while they play, in
  `$XDG_RUNTIME_DIR/stationeye/` (in memory, gone after logout); with `eventLog` on, `~/.local/state/stationeye/events.jsonl` (mode 600).
- **NAS changes:** only when you switch Home Mode. Everything else only reads.
- **Secrets:** the DSM password and the 2-step verification device token in the
  GNOME keyring (`application=stationeye`). The password goes to `secret-tool` and
  to the NAS only, and the live stream address to `mpv` on stdin, so neither appears
  in the process list.
- **Permissions:** No sudo or pkexec is required. Stationeye changes no Omarchy or
  Hyprland configuration; for the camera wall it floats, sizes and places its own
  `mpv` windows with `hyprctl dispatch`.

## Development

```bash
tests/check.sh                                    # unit tests, mock-NAS tests and repository checks
omarchy plugin validate .
omarchy agent look plugin .
```

`tests/mock_nas.py` is a fake Surveillance Station on 127.0.0.1 with a certificate
made for the run (needs `openssl`); `tests/test_mock_nas.py` runs the real daemon
against it, with `secret-tool`, `notify-send`, `mpv` and `hyprctl` replaced by stubs.

After editing Python, run `omarchy-shell io.github.makso-tm.stationeye restart`.
`BarWidget.qml` reloads on its own; after editing `Service.qml`, run
`omarchy restart shell`.

Releases are weekly. Pull requests do not change the version or `CHANGELOG.md`:
a change users notice adds a fragment in `changelog.d/` (see its README), and one
release pull request a week bumps the version, collects the fragments into
`CHANGELOG.md` and brings the changes to `main`. Urgent fixes go out at once as a
hotfix.

## Roadmap

- PTZ presets, once there is a PTZ camera to test them with.

## License

[MIT](LICENSE). Stationeye is not affiliated with Synology Inc.

The panel design and `SnapshotImage.qml` are adapted from
[Sauron](https://github.com/hassox/omarchy-sauron-protect), MIT License,
Copyright (c) 2026 Daniel Neighman.
