"""Where Stationeye keeps things, and its connection settings file.

Settings that belong to this machine (the NAS address, its certificate, the user name) live
in `~/.config/stationeye/env` as KEY=VALUE lines. Secrets never do: the password and the
2FA device token are in the desktop keyring (see keyring.py).
"""

from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PORT = 5001
MAX_HOSTS = 5
MAX_FIELD = 255

_HOSTNAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
_IPV6 = re.compile(r"^[0-9A-Fa-f:.]+$")
_FINGERPRINT = re.compile(r"^[0-9A-F]{2}(?::[0-9A-F]{2}){31}$")
_USER = re.compile(r"^[^\x00-\x1f\x7f]{1,64}$")


def _xdg(name: str, fallback: str) -> Path:
    value = os.environ.get(name, "")
    return Path(value) if value.startswith("/") else Path.home() / fallback


def config_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "stationeye"


def config_path() -> Path:
    return config_dir() / "env"


def state_dir() -> Path:
    return _xdg("XDG_STATE_HOME", ".local/state") / "stationeye"


def runtime_dir() -> Path:
    """Snapshots and other throwaway files: in the user's runtime directory, never /tmp."""
    base = os.environ.get("XDG_RUNTIME_DIR", "")
    path = Path(base) / "stationeye" if base.startswith("/") else _xdg("XDG_CACHE_HOME", ".cache") / "stationeye"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


class ConfigError(ValueError):
    """A setting that cannot be used; `field` names the form field it belongs to."""

    def __init__(self, message: str, field: str = ""):
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class Host:
    name: str
    port: int = DEFAULT_PORT

    @property
    def authority(self) -> str:
        name = f"[{self.name}]" if ":" in self.name else self.name
        return name if self.port == DEFAULT_PORT else f"{name}:{self.port}"

    def __str__(self) -> str:
        return self.authority


def parse_host(text: str) -> Host:
    """`nas.lan`, `nas.lan:5443`, `https://nas.lan:5001/`, `[fd00::5]:5001`. HTTPS only."""
    value = str(text or "").strip()
    if not value:
        raise ConfigError("Enter the address of your NAS", "host")
    lowered = value.lower()
    if lowered.startswith("http://"):
        raise ConfigError("Stationeye only talks to your NAS over HTTPS", "host")
    if lowered.startswith("https://"):
        value = value[8:]
    value = value.split("/", 1)[0]
    if len(value) > MAX_FIELD:
        raise ConfigError("That address is too long", "host")
    port = DEFAULT_PORT
    if value.startswith("["):
        end = value.find("]")
        if end < 0:
            raise ConfigError(f"Not a valid address: {text}", "host")
        name, rest = value[1:end], value[end + 1:]
        if rest:
            if not rest.startswith(":"):
                raise ConfigError(f"Not a valid address: {text}", "host")
            port = _port(rest[1:], text)
        if not _IPV6.match(name):
            raise ConfigError(f"Not a valid address: {text}", "host")
        return Host(name, port)
    if value.count(":") == 1:
        value, port_text = value.split(":")
        port = _port(port_text, text)
    elif value.count(":") > 1:
        if not _IPV6.match(value):
            raise ConfigError(f"Not a valid address: {text}", "host")
        return Host(value, port)
    if not _HOSTNAME.match(value):
        raise ConfigError(f"Not a valid address: {text}", "host")
    return Host(value, port)


def _port(text: str, original: str) -> int:
    if not text.isdigit() or not 0 < int(text) < 65536:
        raise ConfigError(f"Not a valid port in {original}", "host")
    return int(text)


def normalize_fingerprint(text: str) -> str:
    """`ab:cd:…`, `ABCD…` → `AB:CD:…`; "" when it isn't a SHA-256 fingerprint."""
    hexdigits = re.sub(r"[^0-9A-Fa-f]", "", str(text or ""))
    if len(hexdigits) != 64:
        return ""
    value = ":".join(hexdigits[i:i + 2] for i in range(0, 64, 2)).upper()
    return value if _FINGERPRINT.match(value) else ""


def check_user(name: str) -> str:
    value = str(name or "").strip()
    if not _USER.match(value):
        raise ConfigError("Enter the DSM user name", "user")
    return value


@dataclass
class Config:
    host: Host | None = None
    fallbacks: list[Host] = field(default_factory=list)
    pin: str = ""
    user: str = ""

    @property
    def configured(self) -> bool:
        return self.host is not None and self.pin != "" and self.user != ""

    @property
    def hosts(self) -> list[Host]:
        return ([self.host] if self.host else []) + [h for h in self.fallbacks if h != self.host]


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def parse(text: str) -> Config:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip().removeprefix("export ").strip()] = _unquote(value)

    config = Config()
    if values.get("STATIONEYE_HOST"):
        config.host = parse_host(values["STATIONEYE_HOST"])
    fallbacks = [v for v in values.get("STATIONEYE_FALLBACK_HOSTS", "").split(",") if v.strip()]
    config.fallbacks = [parse_host(v) for v in fallbacks[:MAX_HOSTS]]
    pin = values.get("STATIONEYE_CERT_SHA256", "")
    config.pin = normalize_fingerprint(pin)
    if pin and not config.pin:
        raise ConfigError("STATIONEYE_CERT_SHA256 is not a SHA-256 fingerprint", "host")
    if values.get("STATIONEYE_USER"):
        config.user = check_user(values["STATIONEYE_USER"])
    return config


def load(path: Path | None = None) -> Config:
    path = path or config_path()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Config()
    except UnicodeDecodeError:
        raise ConfigError("the file is not valid UTF-8; save the connect form again") from None
    except OSError as err:
        raise ConfigError(f"cannot read it: {err.strerror or err}") from None
    return parse(text)


def render(config: Config) -> str:
    return "\n".join([
        "# Written by Stationeye's connect form. Secrets are in the keyring, not here.",
        f"STATIONEYE_HOST={config.host or ''}",
        f"STATIONEYE_FALLBACK_HOSTS={','.join(str(h) for h in config.fallbacks)}",
        f"STATIONEYE_CERT_SHA256={config.pin}",
        f"STATIONEYE_USER={config.user}",
        "",
    ])


def save(config: Config, path: Path | None = None) -> None:
    """Writes atomically with owner-only permissions."""
    path = path or config_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".env.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(render(config))
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
