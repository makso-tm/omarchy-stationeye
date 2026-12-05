# Stationeye

Synology Surveillance Station in your [Omarchy](https://omarchy.org) bar:
a grid of camera stills, and one-click live feeds in `mpv`.

Plugin ID: `io.github.makso-tm.stationeye`

```
Surveillance Station ──HTTPS Web API (pinned)──▶ stationeye watch ──JSON lines──▶ Service.qml ──▶ bar icon + panel
Surveillance Station ──RTSP──────────────────────▶ mpv  (one window per camera)
```

- **See every camera at a glance.** Click the icon for a grid of stills that
  refreshes every few seconds while the panel is open, and only then. Surveillance
  Station always hands out stills at the camera's full resolution (about 0.3–0.8 MB
  each for a 4K camera); the panel decodes them at tile size.
- **Go live in one click.** Click a camera (or press `1`–`9`) to open its live feed
  in `mpv`. Opening a camera that is already open brings its window to the front.
- **Stays on your network.** Stationeye talks only to your NAS, over HTTPS with its
  certificate pinned. Nothing goes to the cloud.

## Requirements

- Omarchy with its built-in bar (`omarchy-shell`)
- A Synology NAS with DSM 7 and Surveillance Station 9, reachable from your machine
- Python 3.11 or newer, `mpv`, `secret-tool` (GNOME keyring), `openssl` and
  `hyprctl`; all ship with Omarchy

### External dependencies

None. The daemon uses only the Python standard library; nothing is downloaded.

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

**Save** checks everything against the NAS before saving. To change it later, click
**NAS settings** at the bottom of the panel. Leave the password empty to keep the
saved one.

You can also set up from a terminal: `bin/stationeye setup` in the plugin folder.

### Panel and keys

| Where | Action | What happens |
|---|---|---|
| Bar icon | Left click | Open or close the panel |
| | Middle click | Reconnect |
| Panel | Click a camera | Live feed |
| | `h` `j` `k` `l` / arrows | Move around |
| | Enter / Space | Activate what is under the cursor |
| | `1`–`9` | Live feed of camera 1–9 |
| | `r` | Reconnect |
| | Esc | Close |

| Icon | Meaning |
|---|---|
| Camera | Connected |
| Camera, dimmed | Starting or connecting |
| Crossed-out camera, highlighted | Not reachable, login failed or certificate changed: open the panel to see why |
| Crossed-out camera, dimmed | Not set up |

### Live video

Live feeds use Surveillance Station's RTSP server (port 554). It sends the stream
chosen in Surveillance Station under **Live View › Stream Settings › Live view**: pick
the high-quality stream there for full-resolution live video. RTSP logs in
with Digest authentication, so no password crosses the network, but the video
itself is not encrypted: use it at home or over a VPN such as Tailscale or
WireGuard.

### Keybindings and scripts

```bash
omarchy-shell io.github.makso-tm.stationeye toggle        # open or close the panel
omarchy-shell io.github.makso-tm.stationeye live 3        # live feed: position, id, or name prefix
omarchy-shell io.github.makso-tm.stationeye cameras       # list cameras
omarchy-shell io.github.makso-tm.stationeye reload        # reconnect
omarchy-shell io.github.makso-tm.stationeye status        # connection status
omarchy-shell io.github.makso-tm.stationeye setup         # open the connect form
```

Bind any of these in `~/.config/hypr/bindings.lua`. The `stationeye` command in
`bin/` offers `setup`, `check`, `snapshot <camera> [file]` and `live <camera>`.

## Configuration

| Setting | Default | Meaning |
|---|---|---|
| `snapshotIntervalSec` | `3` | How often the stills refresh while the panel is open (1–60) |

```bash
omarchy bar set io.github.makso-tm.stationeye snapshotIntervalSec 5 --json
```

The connection lives in `~/.config/stationeye/env`, which the connect form writes
(see `env.example`): the NAS address, other addresses, the pinned certificate
fingerprint and the user name. The password and the 2-step verification device
token are in the GNOME keyring, never in a file. Nothing machine-specific is kept
in this repository.

## Removal

```bash
omarchy plugin remove io.github.makso-tm.stationeye
rm -r ~/.config/stationeye "$XDG_RUNTIME_DIR/stationeye"
secret-tool clear application stationeye
```

In DSM you can then delete the Stationeye account.

## What it touches

- **Network:** only your NAS. HTTPS (DSM's port, 5001 by default) with the
  certificate pinned: a connection presenting any other certificate is dropped
  before anything is sent. RTSP (port 554) from the NAS for live video, started
  only when you open a camera.
- **Background processes:** `stationeye watch` (Python), run by the shell while the
  plugin is enabled. It logs in, refreshes the camera list every 30 seconds, and
  fetches stills only while the panel is open. `mpv`, one per open live feed.
- **Files:** `~/.config/stationeye/env` (mode 600); camera stills in
  `$XDG_RUNTIME_DIR/stationeye/` (in memory, gone after logout).
- **Secrets:** the DSM password and the 2-step verification device token in the
  GNOME keyring (`application=stationeye`). The password goes to `secret-tool` and
  to the NAS only, and the live stream address to `mpv` on stdin, so neither appears
  in the process list.
- **Permissions:** no `sudo`; no changes to your Omarchy or Hyprland configuration.

## Development

```bash
tests/check.sh                                    # unit tests and repository checks
omarchy plugin validate .
omarchy agent look plugin .
```

After editing Python, run `omarchy-shell io.github.makso-tm.stationeye restart`;
QML reloads on its own.

## Roadmap

1. **0.2** Motion alerts: notifications with a still, recent events, per-camera
   mute, silence, Do Not Disturb.
2. **0.3** Home Mode toggle, JSON Lines event log.
3. **0.4** PTZ presets, latest recording playback, tests against a mock
   Surveillance Station, marketplace release.

## License

[MIT](LICENSE). Stationeye is not affiliated with Synology Inc.

The panel design and `SnapshotImage.qml` are adapted from
[Sauron](https://github.com/hassox/omarchy-sauron-protect), MIT License,
Copyright (c) 2026 Daniel Neighman.
