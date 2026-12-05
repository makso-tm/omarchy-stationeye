# Stationeye

Synology Surveillance Station in your [Omarchy](https://omarchy.org) bar:
a grid of camera snapshots, motion alerts with a picture, and one-click
live feeds in `mpv`.

Plugin ID: `io.github.makso-tm.stationeye`

> **Status: in development.** This is the project skeleton; the bar widget
> only shows that Stationeye is not set up yet. See the
> [roadmap](#roadmap).

```
Surveillance Station ──HTTPS Web API──▶ stationeye watch ──JSON lines──▶ Service.qml ──▶ bar widget + panel
                                                │
                                                └──▶ desktop notifications

Surveillance Station ──RTSP / HTTPS stream──▶ stationeye live ──▶ mpv
```

## Requirements

- Omarchy with its built-in bar (`omarchy-shell`)
- A Synology NAS running DSM 7 and Surveillance Station 9, reachable from
  your machine over HTTPS
- A DSM account that can use Surveillance Station (a dedicated local
  account with view-only rights is recommended); two-factor authentication
  is supported
- Python 3.11 or newer, `mpv` and the GNOME keyring (all ship with Omarchy)

### External dependencies

None yet. Stationeye is planned to use only the Python standard library.

## Install

```bash
omarchy plugin add https://github.com/makso-tm/omarchy-stationeye.git --enable
```

## Update

```bash
omarchy plugin update io.github.makso-tm.stationeye
```

## Usage

Click the camera icon in the bar. Details follow with the first release.

## Configuration

Machine-specific values (the NAS address, other addresses, the certificate
fingerprint, the user name) live in `~/.config/stationeye/env`; the connect
form will write it. `env.example` shows its format. The password is stored in
the GNOME keyring, never in a file. Nothing machine-specific is kept in this
repository.

## Removal

```bash
omarchy plugin remove io.github.makso-tm.stationeye
rm -r ~/.config/stationeye ~/.cache/stationeye ~/.local/state/stationeye
secret-tool clear application stationeye
```

## What it touches

- **Network:** only your NAS, over HTTPS with its certificate pinned
  (and RTSP from the NAS for live video). Nothing goes to the cloud.
- **Background processes:** none yet; planned: one Python process
  (`stationeye watch`) run by the shell while the plugin is enabled.
- **Files:** `~/.config/stationeye/`, `~/.cache/stationeye/`,
  `~/.local/state/stationeye/`.
- **Secrets:** the DSM password (and a 2FA device token, if used) in the
  GNOME keyring.
- **Permissions:** no `sudo`.

## Roadmap

1. **0.1** Connect form (HTTPS, certificate pinning, keyring, optional 2FA),
   camera list, snapshot grid, live feed in `mpv`, bar icon states.
2. **0.2** Motion alerts: notifications with a snapshot, recent events,
   per-camera mute, silence, Do Not Disturb.
3. **0.3** Home Mode toggle, IPC commands for keybindings, CLI, JSON Lines
   event log.
4. **0.4** PTZ presets, latest recording playback, tests against a mock
   Surveillance Station, marketplace release.

## License

[MIT](LICENSE). Stationeye is not affiliated with Synology Inc.
