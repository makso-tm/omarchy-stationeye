"""HTTPS to the NAS with its certificate pinned.

Most NAS certificates are self-signed or come from Synology's own CA, so ordinary
verification would fail. Instead the connect form records the certificate's SHA-256
fingerprint, and every later connection is accepted only when the server presents exactly
that certificate, before a single byte of the request (or a password) is sent.
"""

from __future__ import annotations

import hashlib
import http.client
import socket
import ssl
import subprocess
from dataclasses import dataclass

from .config import Host, normalize_fingerprint

TIMEOUT = 8.0
MAX_JSON = 4 * 1024 * 1024
MAX_IMAGE = 8 * 1024 * 1024


class NetError(RuntimeError):
    """The NAS could not be reached or answered something unusable."""


class CertMismatch(NetError):
    """The server presented a different certificate than the pinned one."""

    def __init__(self, got: str):
        super().__init__(f"the certificate changed (now SHA256 {short(got)})")
        self.got = got


def fingerprint(der: bytes) -> str:
    return normalize_fingerprint(hashlib.sha256(der).hexdigest())


def short(fp: str) -> str:
    """The first and last two bytes, enough to compare by eye: `AB:CD…EF:01`."""
    return f"{fp[:5]}…{fp[-5:]}" if len(fp) > 10 else fp


def describe_error(err: BaseException) -> str:
    if isinstance(err, NetError):
        return str(err)
    if isinstance(err, socket.timeout | TimeoutError):
        return "no answer (timed out)"
    if isinstance(err, socket.gaierror):
        return "unknown host name"
    if isinstance(err, ConnectionRefusedError):
        return "connection refused (is DSM's HTTPS port right?)"
    if isinstance(err, ssl.SSLError):
        return f"TLS failed: {err.reason or err}"
    if isinstance(err, OSError):
        return err.strerror or str(err)
    return str(err)


def _unverified() -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


class _PinnedConnection(http.client.HTTPSConnection):
    def __init__(self, host: Host, pin: str, timeout: float):
        super().__init__(host.name, host.port, timeout=timeout, context=_unverified())
        self._pin = pin

    def connect(self) -> None:
        super().connect()
        der = self.sock.getpeercert(binary_form=True) or b""
        got = fingerprint(der) if der else ""
        if got != self._pin:
            self.sock.close()
            self.sock = None
            raise CertMismatch(got)


@dataclass
class Response:
    status: int
    content_type: str
    body: bytes


def request(host: Host, pin: str, method: str, path: str, body: bytes | None = None,
            headers: dict[str, str] | None = None, timeout: float = TIMEOUT,
            limit: int = MAX_JSON) -> Response:
    """One request on a fresh connection that is dropped unless the certificate matches."""
    if not pin:
        raise NetError("no certificate is pinned for this NAS")
    conn = _PinnedConnection(host, pin, timeout)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read(limit + 1)
        if len(data) > limit:
            raise NetError(f"the answer is larger than {limit // 1024} KiB")
        return Response(resp.status, (resp.getheader("Content-Type") or "").lower(), data)
    except (OSError, http.client.HTTPException) as err:
        if isinstance(err, NetError):
            raise
        raise NetError(describe_error(err)) from None
    finally:
        conn.close()


def download(host: Host, pin: str, path: str, body: bytes, dest, limit: int,
             progress=None, timeout: float = 30.0) -> str:
    """Streams a POST answer into `dest` (an open binary file) over a pinned connection.

    Returns the content type. `progress(done, total)` is called as data arrives; total is 0
    when the server does not say. Larger answers than `limit` are refused.
    """
    if not pin:
        raise NetError("no certificate is pinned for this NAS")
    conn = _PinnedConnection(host, pin, timeout)
    try:
        conn.request("POST", path, body=body,
                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        resp = conn.getresponse()
        if resp.status != 200:
            raise NetError(f"HTTP {resp.status}")
        ctype = (resp.getheader("Content-Type") or "").lower()
        length = resp.getheader("Content-Length") or ""
        total = int(length) if length.isdigit() else 0
        if total > limit:
            raise NetError(f"the recording is larger than {limit // (1024 * 1024)} MiB")
        if ctype.startswith(("application/json", "text/")):
            # An API error rather than a file.
            dest.write(resp.read(MAX_JSON))
            return ctype
        done = 0
        while chunk := resp.read(256 * 1024):
            done += len(chunk)
            if done > limit:
                raise NetError(f"the recording is larger than {limit // (1024 * 1024)} MiB")
            dest.write(chunk)
            if progress:
                progress(done, total)
        if total and done != total:
            # The connection closed early: never hand a partial recording to the player.
            raise NetError(f"the transfer ended after {done} of {total} bytes")
        return ctype
    except (OSError, http.client.HTTPException) as err:
        if isinstance(err, NetError):
            raise
        raise NetError(describe_error(err)) from None
    finally:
        conn.close()


@dataclass
class CertInfo:
    sha256: str
    trusted: bool        # verifies against the system's CAs for this host name
    subject: str = ""
    issuer: str = ""

    @property
    def short(self) -> str:
        return short(self.sha256)

    def to_json(self) -> dict:
        return {"sha256": self.sha256, "short": self.short, "trusted": self.trusted,
                "subject": self.subject, "issuer": self.issuer}


def _names(der: bytes) -> tuple[str, str]:
    """The subject and issuer common names, read by openssl (best effort)."""
    try:
        done = subprocess.run(
            ["openssl", "x509", "-inform", "DER", "-noout", "-subject", "-issuer",
             "-nameopt", "multiline"],
            input=der, capture_output=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return "", ""
    subject = issuer = ""
    current = None
    for line in done.stdout.decode(errors="replace").splitlines():
        if line.startswith("subject="):
            current = "subject"
        elif line.startswith("issuer="):
            current = "issuer"
        elif "commonName" in line and "=" in line and current:
            value = line.split("=", 1)[1].strip()[:128]
            if current == "subject":
                subject = value
            else:
                issuer = value
    return subject, issuer


def fetch_cert(host: Host, timeout: float = TIMEOUT) -> CertInfo:
    """What the server at `host` presents, and whether the system would trust it."""
    try:
        with socket.create_connection((host.name, host.port), timeout=timeout) as raw:
            with _unverified().wrap_socket(raw, server_hostname=host.name) as tls:
                der = tls.getpeercert(binary_form=True) or b""
    except OSError as err:
        raise NetError(describe_error(err)) from None
    if not der:
        raise NetError("the server presented no certificate")

    trusted = False
    try:
        context = ssl.create_default_context()
        with socket.create_connection((host.name, host.port), timeout=timeout) as raw:
            with context.wrap_socket(raw, server_hostname=host.name) as tls:
                trusted = (tls.getpeercert(binary_form=True) or b"") == der
    except (OSError, ssl.SSLError, ValueError):
        trusted = False

    subject, issuer = _names(der)
    return CertInfo(fingerprint(der), trusted, subject, issuer)
