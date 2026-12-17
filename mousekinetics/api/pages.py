"""The web pages themselves (main page, phone page, PWA files), health check and network info."""

from __future__ import annotations

import logging

import datetime as dt
import io
import re
from pathlib import Path
from typing import Any

from fastapi import Request
from fastapi.responses import FileResponse, Response

from .. import __version__
from ..core import netguard
from ..core import settings as ana_settings
from ..core.device import detect_device
from ..modules.prep.aruco_sheet import DICTIONARIES, PRESETS
from .base import ApiArea
from .context import AppContext

log = logging.getLogger(__name__)

_INCLUDE = re.compile(r"^([ \t]*)<!--@include (pages/[a-z0-9_-]+\.html)-->[ \t]*$", re.MULTILINE)


def assemble_index(static_dir: Path) -> str:
    """index.html with each ``<!--@include pages/x.html-->`` line replaced by that page's file (one file per page keeps them readable;
    the browser still gets one complete document, so the order in which the page's scripts see the elements does not change)."""
    html = (static_dir / "index.html").read_text(encoding="utf-8")

    def part(m: re.Match[str]) -> str:
        body = (static_dir / m.group(2)).read_text(encoding="utf-8").rstrip("\n")
        return "\n".join(m.group(1) + ln if ln else ln for ln in body.split("\n"))

    return _INCLUDE.sub(part, html)


_ASSET_REF = re.compile(r'((?:href|src)="/static/[^"?]+\.(?:css|js))"')


def _tls_listening(port: int) -> bool:
    import socket  # noqa: PLC0415

    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return True
    except OSError:
        return False


class PagesApi(ApiArea):
    def __init__(self, ctx: AppContext, static_dir: Path) -> None:
        self.static_dir = static_dir
        super().__init__(ctx)

    def register(self) -> None:
        self.route("/", self.index, "GET")
        self.route("/telefon", self.phone_page, "GET")
        self.route("/favicon.ico", self.favicon, "GET")
        self.route("/manifest.webmanifest", self.pwa_manifest, "GET")
        self.route("/telefon.webmanifest", self.phone_manifest, "GET")
        self.route("/sw.js", self.service_worker, "GET")
        self.route("/api/health", self.health, "GET")
        self.route("/api/network/info", self.network_info, "GET")
        self.route("/api/network/qr.svg", self.network_qr, "GET")

    def index(self) -> Response:
        html = assemble_index(self.static_dir)
        html = _ASSET_REF.sub(lambda m: f'{m.group(1)}?v={__version__}"', html)  # a new version means new file URLs
        return Response(content=html, media_type="text/html", headers={"Cache-Control": "no-cache"})

    def phone_page(self) -> Response:
        """Camera-only page for a phone: it films and uploads what the computer asks for, nothing else."""
        html = (self.static_dir / "telefon.html").read_text(encoding="utf-8").replace("__VERSION__", __version__)
        return Response(content=html, media_type="text/html", headers={"Cache-Control": "no-cache"})

    def favicon(self) -> FileResponse:
        return FileResponse(self.static_dir / "favicon.ico")

    def pwa_manifest(self) -> FileResponse:
        return FileResponse(self.static_dir / "manifest.webmanifest", media_type="application/manifest+json")

    def phone_manifest(self) -> FileResponse:
        """Own manifest: the phone page installs as its own app (icon on the home screen, no browser bars)."""
        return FileResponse(self.static_dir / "telefon.webmanifest", media_type="application/manifest+json")

    def service_worker(self) -> Response:
        return Response(
            content=(self.static_dir / "sw.js").read_text(encoding="utf-8"),
            media_type="application/javascript",
            headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
        )

    def health(self) -> dict[str, Any]:
        device = self.ctx.device
        if not device:
            device.update(detect_device())
        return {"status": "ok", "version": __version__, "device": device, "aruco_dictionaries": list(DICTIONARIES),
                "aruco_presets": PRESETS, "today": dt.date.today().isoformat()}

    def network_info(self, request: Request) -> dict[str, Any]:
        from .. import launcher  # noqa: PLC0415

        lan_enabled = bool(ana_settings.load().get("lan_access", False))
        ip = launcher.detect_lan_ip()
        port = int(request.url.port or 8010)
        tls_port = port + 1
        https_url = ""
        if request.url.scheme == "https":  # asked through the HTTPS port itself
            tls_port, port = port, port - 1
            https_url = f"https://{ip}:{tls_port}/" if ip else ""
        elif lan_enabled and ip and _tls_listening(tls_port):
            https_url = f"https://{ip}:{tls_port}/"
        pair = f"?pair={netguard.token()}" if lan_enabled else ""  # only a computer on this machine can read this
        return {
            "lan_enabled": lan_enabled,
            "lan_ip": ip,
            "port": port,
            "https_url": https_url,
            "phone_url": f"{https_url}telefon{pair}" if https_url else "",
            "lan_url": f"{https_url}telefon" if https_url else "",  # no token here: the token goes only into phone_url (HTTPS)
            "local_url": f"http://127.0.0.1:{port}/",
        }

    def network_qr(self, request: Request, target: str = "") -> Response:
        info = self.network_info(request)
        url = info["phone_url"] if target == "phone" else (info["lan_url"] or info["local_url"])
        target = url or " "
        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"></svg>'
        if not url:
            return Response(content=svg, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})
        try:
            import segno  # noqa: PLC0415

            buf = io.BytesIO()
            segno.make(target, error="m", micro=False).save(
                buf, kind="svg", scale=4, border=2, dark="#111111", light="#ffffff", omitsize=True,
            )
            svg = buf.getvalue().decode("utf-8")
        except Exception:
            log.debug("could not draw the pairing QR code as SVG", exc_info=True)
        return Response(content=svg, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})
