"""The DSM password and the 2FA device token, kept in the desktop keyring via `secret-tool`.

Secrets go to secret-tool on stdin, never on a command line, and never into a file.
"""

from __future__ import annotations

import subprocess

# A locked keyring may prompt; don't wait on it forever.
TIMEOUT = 10.0

PASSWORD = "password"
DEVICE = "device"


class KeyringError(RuntimeError):
    pass


def _attributes(host: str, user: str, kind: str) -> list[str]:
    return ["application", "stationeye", "host", host, "username", user, "kind", kind]


def lookup(host: str, user: str, kind: str = PASSWORD) -> str | None:
    """The stored secret, or None when there is none or the keyring cannot be reached."""
    try:
        done = subprocess.run(
            ["secret-tool", "lookup", *_attributes(host, user, kind)],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=TIMEOUT, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    value = done.stdout.decode(errors="replace").removesuffix("\n")
    return value if done.returncode == 0 and value else None


def store(host: str, user: str, secret: str, kind: str = PASSWORD) -> None:
    label = f"Stationeye {'password' if kind == PASSWORD else '2FA device'} · {user}@{host}"
    try:
        done = subprocess.run(
            ["secret-tool", "store", f"--label={label}", *_attributes(host, user, kind)],
            input=secret.encode(), capture_output=True, timeout=TIMEOUT, check=False)
    except OSError as err:
        raise KeyringError(f"cannot run secret-tool: {err.strerror or err}") from None
    except subprocess.TimeoutExpired:
        raise KeyringError("secret-tool timed out (is the keyring unlocked?)") from None
    if done.returncode != 0:
        detail = done.stderr.decode(errors="replace").strip()
        raise KeyringError(f"secret-tool store failed: {detail or done.returncode}")


def clear(host: str, user: str, kind: str = PASSWORD) -> None:
    try:
        subprocess.run(["secret-tool", "clear", *_attributes(host, user, kind)],
                       stdin=subprocess.DEVNULL, capture_output=True, timeout=TIMEOUT, check=False)
    except (OSError, subprocess.TimeoutExpired):
        pass
