"""Who may talk to the local server: pairing token, allowed paths for other computers, Host and Origin checks.

The server listens on 127.0.0.1 only, unless the Wi-Fi mode is switched on; then it listens on every interface and any
computer on the network could reach it. This module is an ASGI middleware that closes that gap:

* a client on this computer (loopback) may use everything;
* any other client needs the random pairing token (in the QR code of the phone page) and may then reach the phone
  camera pages and nothing else; the token is accepted over HTTPS only (on plain HTTP anybody on the network could read
  it), except on the iPhone's own cable/hotspot network, which nothing else shares;
* the ``Host`` header must be this computer (DNS rebinding) and a state-changing request must come from our own page (CSRF).
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import logging
import os
import secrets
from http.cookies import SimpleCookie
from typing import Any
from urllib.parse import parse_qs, urlsplit

log = logging.getLogger(__name__)

COOKIE = "mk_pair"
HEADER = "x-mk-token"
QUERY = "pair"

# What a paired phone may use (path prefixes end with "/", other entries are exact paths).
PHONE_PATHS = (
    "/telefon", "/telefon.webmanifest", "/sw.js", "/api/health",
    # the iPhone app's Journal quick entry
    "/api/journal", "/api/journal/day", "/api/journal/parse",
)
PHONE_PREFIXES = ("/static/", "/brand/", "/api/record/", "/api/phone/")

_LOCAL_NAMES = {"localhost"}
_LOCAL_CLIENTS = {"localhost"}
# The test client reports "testclient" as its address and "testserver" as the host name; they count as this computer
# only while the tests run (MKS_TESTING), never in the program.
_TEST_NAMES = {"testserver"}
_TEST_CLIENTS = {"testclient"}
# The private network of an iPhone's Personal Hotspot (USB cable): only the phone and the computer are on it.
_PRIVATE_LINK = ipaddress.ip_network("172.20.10.0/28")


def _testing() -> bool:
    return bool(os.environ.get("MKS_TESTING"))

_token: str = ""


def new_token() -> str:
    """A fresh pairing token (done each time the Wi-Fi mode is switched on); older QR codes stop working."""
    global _token  # noqa: PLW0603
    _token = secrets.token_urlsafe(32)
    return _token


def token() -> str:
    return _token or new_token()


def clear_token() -> None:
    global _token  # noqa: PLW0603
    _token = ""


def is_loopback(addr: str | None) -> bool:
    if not addr:
        return False
    if addr in _LOCAL_CLIENTS or (_testing() and addr in _TEST_CLIENTS):
        return True
    try:
        ip = ipaddress.ip_address(addr.split("%")[0])
    except ValueError:
        return False
    if getattr(ip, "ipv4_mapped", None) is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def host_name(host_header: str) -> str:
    """The name or address in a Host header, without the port."""
    h = host_header.strip().lower()
    if h.startswith("["):
        return h[1:].split("]")[0]
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


def host_allowed(host_header: str) -> bool:
    """This computer by name, or any IP address (an address cannot be re-pointed by an attacker's DNS)."""
    name = host_name(host_header)
    if not name:
        return False
    if name in _LOCAL_NAMES or (_testing() and name in _TEST_NAMES):
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def on_private_link(addr: str | None) -> bool:
    try:
        return ipaddress.ip_address((addr or "").split("%")[0]) in _PRIVATE_LINK
    except ValueError:
        return False


def path_allowed_for_phone(path: str) -> bool:
    return path in PHONE_PATHS or path.startswith(PHONE_PREFIXES)


def same_origin(origin: str, host_header: str) -> bool:
    try:
        return urlsplit(origin).netloc.lower() == host_header.strip().lower() and bool(host_header.strip())
    except ValueError:
        return False


def _valid(candidate: str) -> bool:
    return bool(_token) and bool(candidate) and hmac.compare_digest(candidate.encode(), _token.encode())


class NetGuard:
    """Pure ASGI middleware (it must also guard WebSockets, which ``@app.middleware`` does not see)."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        host = headers.get("host", "")
        method = scope.get("method", "GET")
        path = scope.get("path", "")

        if not host_allowed(host):
            await self._deny(scope, send, 400, "Host not allowed")
            return
        origin = headers.get("origin")
        if origin is not None and (scope["type"] == "websocket" or method not in ("GET", "HEAD", "OPTIONS")) \
                and not same_origin(origin, host):
            await self._deny(scope, send, 403, "Origin not allowed")
            return

        client = (scope.get("client") or ("", 0))[0]
        if is_loopback(client):
            await self.app(scope, receive, send)
            return

        # another computer: it must use HTTPS (the token would travel in clear text otherwise), then the pairing token,
        # then only the phone paths
        if scope.get("scheme") in ("http", "ws") and not on_private_link(client):
            await self._deny(scope, send, 403, "Use the HTTPS address")
            return
        query = parse_qs(scope.get("query_string", b"").decode("latin-1")).get(QUERY, [""])[0]
        jar: SimpleCookie = SimpleCookie()
        try:
            jar.load(headers.get("cookie", ""))
        except Exception:
            log.debug("could not parse the Cookie header of a request", exc_info=True)
        cookie = jar[COOKIE].value if COOKIE in jar else ""
        header_token = headers.get(HEADER, "")
        if not (_valid(cookie) or _valid(header_token) or _valid(query)):
            await self._deny(scope, send, 403, "Pairing required")
            return
        if not path_allowed_for_phone(path):
            await self._deny(scope, send, 403, "Not available from this device")
            return
        if scope["type"] == "http" and _valid(query) and not _valid(cookie):
            send = self._with_cookie(send, secure=scope.get("scheme") == "https")
        await self.app(scope, receive, send)

    @staticmethod
    def _with_cookie(send: Any, secure: bool) -> Any:
        async def wrapped(message: dict) -> None:
            if message["type"] == "http.response.start":
                value = f"{COOKIE}={_token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=2592000" + ("; Secure" if secure else "")
                message = {**message, "headers": [*message.get("headers", []), (b"set-cookie", value.encode("latin-1"))]}
            await send(message)

        return wrapped

    @staticmethod
    async def _deny(scope: dict, send: Any, status: int, text: str) -> None:
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        body = json.dumps({"detail": text}).encode()
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
