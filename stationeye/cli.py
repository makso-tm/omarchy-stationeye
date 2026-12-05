"""The `stationeye` command."""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

from . import VERSION, config, keyring, net, syno


def _fail(message: str) -> int:
    print(f"stationeye: {message}", file=sys.stderr)
    return 1


def open_session(cfg: config.Config | None = None) -> syno.Session:
    cfg = cfg or config.load()
    if not cfg.configured:
        raise RuntimeError("not set up yet: run `stationeye setup` or use the panel's connect form")
    key = str(cfg.host)
    password = keyring.lookup(key, cfg.user)
    if not password:
        raise RuntimeError("no password in the keyring: run `stationeye setup` again")
    device = keyring.lookup(key, cfg.user, keyring.DEVICE) or ""
    return syno.Session(cfg.hosts, cfg.pin, cfg.user, password, device)


def cmd_setup(args) -> int:
    """Interactive setup in a terminal: the panel's connect form does the same."""
    current = config.load()
    default = str(current.host) if current.host else ""
    host = config.parse_host(input(f"NAS address{f' [{default}]' if default else ''}: ").strip() or default)
    cert = net.fetch_cert(host)
    print(f"Certificate SHA256 {cert.sha256}")
    print(f"  subject {cert.subject or '?'}, issuer {cert.issuer or '?'}, "
          f"{'publicly trusted' if cert.trusted else 'not publicly trusted'}")
    if current.pin and current.pin != cert.sha256 and current.host == host:
        print("  WARNING: this is not the certificate you trusted before.")
    if input("Trust this certificate? [y/N] ").strip().lower() not in ("y", "yes"):
        return _fail("not saved")

    user = config.check_user(input(f"DSM user{f' [{current.user}]' if current.user else ''}: ").strip()
                             or current.user)
    password = getpass.getpass("Password: ")
    if not password:
        password = keyring.lookup(str(host), user) or ""
        if not password:
            return _fail("a password is required")

    session = syno.Session([host], cert.sha256, user, password)
    device = ""
    try:
        session.login()
    except syno.AuthError as err:
        if not err.needs_otp:
            return _fail(str(err))
        otp = input("2-step verification code: ").strip()
        device = session.login(otp=otp, remember_device=True)
    info = session.info()
    session.logout()

    keyring.store(str(host), user, password)
    if device:
        keyring.store(str(host), user, device, keyring.DEVICE)
    cfg = config.Config(host=host, fallbacks=current.fallbacks if current.host == host else [],
                        pin=cert.sha256, user=user)
    config.save(cfg)
    print(f"Saved. Surveillance Station {info['version']}"
          + (" · this computer is remembered for 2-step verification" if device else ""))
    return 0


def cmd_check(args) -> int:
    session = open_session()
    session.login()
    info = session.info()
    cams = session.cameras()
    print(f"Surveillance Station {info['version']} at {session.host}")
    for i, cam in enumerate(cams, 1):
        state = "online" if cam.online else ("disabled" if not cam.enabled else f"status {cam.status}")
        print(f"{i:>2}. {cam.name}  [{state}]  id={cam.id}  {cam.model}")
    session.logout()
    return 0


def find_camera(cams: list[syno.Camera], query: str) -> syno.Camera:
    q = query.strip().lower()
    if q.isdigit() and 0 < int(q) <= len(cams) and not any(c.id == q for c in cams):
        return cams[int(q) - 1]
    for cam in cams:
        if cam.id == q or cam.name.lower() == q:
            return cam
    matches = [c for c in cams if c.name.lower().startswith(q)]
    if len(matches) == 1:
        return matches[0]
    raise RuntimeError(f"no single camera matches {query!r}")


def cmd_snapshot(args) -> int:
    session = open_session()
    cam = find_camera(session.cameras(), args.camera)
    out = Path(args.file or f"{cam.name}.jpg")
    out.write_bytes(session.snapshot(cam.id))
    session.logout()
    print(out)
    return 0


def cmd_live(args) -> int:
    from . import live
    session = open_session()
    cam = find_camera(session.cameras(), args.camera)
    live.Players().open(session, cam)
    return 0


def cmd_watch(args) -> int:
    from . import daemon
    return daemon.main()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="stationeye", description="Synology Surveillance Station for Omarchy")
    parser.add_argument("--version", action="version", version=f"stationeye {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("setup", help="connect to your NAS (interactive)").set_defaults(func=cmd_setup)
    sub.add_parser("check", help="test the connection and list cameras").set_defaults(func=cmd_check)
    p = sub.add_parser("snapshot", help="save what a camera sees now")
    p.add_argument("camera")
    p.add_argument("file", nargs="?")
    p.set_defaults(func=cmd_snapshot)
    p = sub.add_parser("live", help="open a camera's live feed")
    p.add_argument("camera")
    p.set_defaults(func=cmd_live)
    sub.add_parser("watch", help="the daemon the bar runs").set_defaults(func=cmd_watch)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (RuntimeError, config.ConfigError, net.NetError, syno.ApiError) as err:
        return _fail(str(err))
    except (KeyboardInterrupt, EOFError):
        return 130
