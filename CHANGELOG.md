# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project uses [Semantic Versioning](https://semver.org/).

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
