"""Start MouseKinetics Studio: local server + a small desktop window that says where the interface is.

``python -m mousekinetics``            window + browser
``python -m mousekinetics --no-gui``   console only (servers, CI)

Closing the window stops the server.
"""

from __future__ import annotations

import logging

import argparse
import ctypes
import faulthandler
import json
import socket
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Iterable

from . import __version__
from .core import netguard
from .core import settings as user_settings

log = logging.getLogger(__name__)

ASSETS = Path(__file__).resolve().parent / "assets"

# Graphite + teal palette aligned with the Studio workstation theme
BG = "#121214"
SURFACE = "#18181b"
SURFACE_2 = "#232327"
LINE = "#2c2c31"
LINE_STRONG = "#3f3f46"
TEXT = "#f4f4f5"
DIM = "#a1a1aa"
ACCENT = "#5bc0be"
ACCENT_HOVER = "#7fd4d2"
ACCENT_INK = "#0d2a2a"
WARN = "#e3b35b"
OK = "#6cc79a"
DANGER = "#ef7d7d"

_SANS_CANDIDATES = (
    ".AppleSystemUIFont",
    "SF Pro Text",
    "Segoe UI",
    "IBM Plex Sans",
    "Inter",
    "Helvetica Neue",
    "DejaVu Sans",
)
_MONO_CANDIDATES = (
    "SF Mono",
    "Menlo",
    "Cascadia Mono",
    "Consolas",
    "IBM Plex Mono",
    "DejaVu Sans Mono",
)

_STRINGS: dict[str, dict[str, str]] = {
    "en": {
        "starting": "Starting local server…",
        "running": "Server running — interface opened in browser",
        "stopping": "Stopping local server…",
        "desc": "Work happens in your web browser. Keep this window open while working; closing it stops the local server.",
        "addr_lbl": "LOCAL ADDRESS",
        "compute_lbl": "COMPUTE",
        "checking": "Checking…",
        "copy": "Copy",
        "copied": "Copied",
        "open": "Open in Browser",
        "quit": "Stop & Quit",
        "lan_lbl": "PHONE / WI-FI",
        "lan_on": "ON",
        "lan_off": "OFF",
        "lan_switching": "Switching…",
        "lan_hint": "Open this address or scan the QR code on a phone on the same Wi-Fi:",
        "lan_none": "No local Wi-Fi IP detected",
    },
    "hu": {
        "starting": "Helyi szerver indítása…",
        "running": "A szerver fut — a felület megnyílt a böngészőben",
        "stopping": "Helyi szerver leállítása…",
        "desc": "A munka a böngészőben zajlik. Hagyd nyitva ezt az ablakot munka közben; a bezárása leállítja a szervert.",
        "addr_lbl": "HELYI CÍM",
        "compute_lbl": "SZÁMÍTÁS",
        "checking": "Ellenőrzés…",
        "copy": "Másolás",
        "copied": "Másolva",
        "open": "Megnyitás böngészőben",
        "quit": "Leállítás és kilépés",
        "lan_lbl": "TELEFON / WI-FI",
        "lan_on": "BE",
        "lan_off": "KI",
        "lan_switching": "Váltás…",
        "lan_hint": "Nyisd meg ezt a címet vagy olvasd be a QR-kódot ugyanazon a Wi-Fi-n:",
        "lan_none": "Nem található helyi Wi-Fi IP-cím",
    },
}


def _enable_hidpi() -> None:
    """Ask Windows to render Tk fonts sharply on HiDPI displays."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
    except Exception:
        log.debug("could not set Windows DPI awareness (cosmetic only)", exc_info=True)


def _choose_font_family(available: Iterable[str], preferred: Iterable[str], fallback: str) -> str:
    by_lower = {str(f).lower(): str(f) for f in available}
    for cand in preferred:
        hit = by_lower.get(cand.lower())
        if hit:
            return hit
    return fallback


_CRASH_LOG_FH: object | None = None


def _setup_windowed_stdio() -> None:
    """A windowed bundle has no console: send output and native crash traces to log files."""
    global _CRASH_LOG_FH
    if sys.stdout is None or sys.stderr is None:
        log = open(Path(tempfile.gettempdir()) / "mousekinetics_studio.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log
    try:
        crash_path = user_settings.settings_file().parent / "crash.log"
        crash_path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(crash_path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        _CRASH_LOG_FH = fh
        faulthandler.enable(file=fh, all_threads=True)
    except Exception:
        log.debug("could not open the crash log %s", crash_path, exc_info=True)


def free_port(preferred: int = 8010, tries: int = 20) -> int:
    """First port from ``preferred`` that can actually be bound on 127.0.0.1."""
    for port in range(preferred, preferred + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError(f"nincs szabad port {preferred}–{preferred + tries - 1} között")


def _already_running(port: int) -> bool:
    """True if a MouseKinetics Studio answers on this port."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as r:
            data = json.loads(r.read().decode())
            return data.get("status") == "ok" and "aruco_presets" in data
    except (OSError, ValueError):
        return False


def wait_for_server(port: int, timeout_s: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.25)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.15)
    return False


def detect_lan_ip() -> str:
    """Return this computer's local Wi-Fi/LAN IPv4 address without sending network traffic."""
    ip = ""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = str(s.getsockname()[0] or "")
    except OSError:
        try:
            ip = str(socket.gethostbyname(socket.gethostname()) or "")
        except OSError:
            ip = ""
    if not ip or ip.startswith("127.") or ip == "0.0.0.0":
        return ""
    return ip


def qr_matrix_for_url(url: str) -> list[list[bool]]:
    """Build a square boolean QR matrix for ``url``, or ``[]`` if ``segno`` is unavailable."""
    try:
        import segno  # noqa: PLC0415

        q = segno.make(url, error="m", micro=False)
        return [[bool(v) for v in row] for row in q.matrix]
    except Exception:  # noqa: BLE001
        return []


class _ServerController:
    """Own the local Uvicorn server and allow live switching between localhost and LAN."""

    def __init__(self, port: int, lan: bool = False, app: Any = None) -> None:
        self.port = port
        self.lan = bool(lan)
        self.app = app  # one application for the HTTP and the HTTPS server, and for every restart of them
        self._lock = threading.Lock()
        self.server = None
        self.thread: threading.Thread | None = None
        self.tls_server = None
        self.tls_thread: threading.Thread | None = None

    @property
    def host(self) -> str:
        return "0.0.0.0" if self.lan else "127.0.0.1"

    def start(self, lan: bool | None = None) -> None:
        import uvicorn  # noqa: PLC0415

        with self._lock:
            if lan is not None:
                self.lan = bool(lan)
            if self.lan:
                netguard.new_token()  # every time the Wi-Fi mode starts, old QR codes stop working
            else:
                netguard.clear_token()
            srv = uvicorn.Server(
                uvicorn.Config(
                    self.app,
                    host=self.host,
                    port=self.port,
                    log_level="warning",
                    timeout_graceful_shutdown=2,
                )
            )
            th = threading.Thread(target=srv.run, daemon=True)
            self.server = srv
            self.thread = th
            th.start()
            self._start_tls(uvicorn)

    @property
    def tls_port(self) -> int:
        return self.port + 1

    def _start_tls(self, uvicorn) -> None:
        """Second, HTTPS port on the Wi-Fi so a phone browser may use its camera (best effort)."""
        self.tls_server = self.tls_thread = None
        if not self.lan:
            return
        try:
            from .core import tlscert  # noqa: PLC0415

            files = tlscert.ensure_cert(detect_lan_ip())
            if files is None:
                return
            srv = uvicorn.Server(
                uvicorn.Config(
                    self.app,
                    host="0.0.0.0",  # noqa: S104 - same LAN switch as the HTTP port
                    port=self.tls_port,
                    log_level="warning",
                    timeout_graceful_shutdown=2,
                    ssl_certfile=str(files[0]),
                    ssl_keyfile=str(files[1]),
                )
            )
            th = threading.Thread(target=srv.run, daemon=True)
            self.tls_server, self.tls_thread = srv, th
            th.start()
        except Exception:  # noqa: BLE001
            self.tls_server = self.tls_thread = None

    def stop_async(self) -> None:
        with self._lock:
            if self.server is not None:
                self.server.should_exit = True
            if self.tls_server is not None:
                self.tls_server.should_exit = True

    def stop(self) -> None:
        with self._lock:
            srv, th = self.server, self.thread
            tsrv, tth = self.tls_server, self.tls_thread
        if tsrv is not None:
            tsrv.should_exit = True
        if srv is not None:
            srv.should_exit = True
        if th is not None:
            th.join(timeout=5)
        if tth is not None:
            tth.join(timeout=5)

    def is_alive(self) -> bool:
        with self._lock:
            return bool(self.thread is not None and self.thread.is_alive())

    def set_lan(self, lan: bool) -> bool:
        self.stop()
        # Allow socket TIME_WAIT/release on fast toggle before rebinding
        for _ in range(15):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                try:
                    s.bind(("127.0.0.1", self.port))
                    break
                except OSError:
                    time.sleep(0.1)
        self.start(lan=lan)
        ok = wait_for_server(self.port, timeout_s=8.0)
        try:
            user_settings.save({"lan_access": bool(lan)})
        except OSError:
            pass
        return ok


def _control_window(
    url: str,
    controller: _ServerController,
    ready: threading.Event,
    shutdown_event: threading.Event | None = None,
) -> bool:
    """Clean native control window: status, browser link, compute device, open/stop."""
    _enable_hidpi()
    try:
        import tkinter as tk  # noqa: PLC0415
        import tkinter.font as tkfont  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return False
    try:
        root = tk.Tk()
    except Exception:  # noqa: BLE001
        return False

    fams = tkfont.families(root)
    sans = _choose_font_family(fams, _SANS_CANDIDATES, "TkDefaultFont")
    mono = _choose_font_family(fams, _MONO_CANDIDATES, "TkFixedFont")

    root.title("MouseKinetics Studio")
    root.configure(bg=BG)
    root.resizable(False, False)
    imgs: list[object] = []

    try:
        icon = tk.PhotoImage(file=str(ASSETS / "logo" / "mousekinetics_icon_128.png"))
        root.iconphoto(True, icon)
        imgs.append(icon)
    except Exception:  # noqa: BLE001
        icon = None

    wide_logo = None
    try:
        raw_logo = tk.PhotoImage(file=str(ASSETS / "logo" / "mousekinetics_logo_dark.png"))
        wide_logo = raw_logo.subsample(4, 4)
        imgs.append(wide_logo)
    except Exception:  # noqa: BLE001
        wide_logo = None
    root._imgs = imgs  # type: ignore[attr-defined]

    lang_state = {"cur": "en", "phase": "starting", "copied": False}
    tr = lambda k: _STRINGS[lang_state["cur"]][k]  # noqa: E731

    # Top header band with logo, version pill, and EN | HU switch
    header = tk.Frame(root, bg=SURFACE, padx=24, pady=16)
    header.pack(fill="x")
    tk.Frame(root, bg=LINE, height=1).pack(fill="x")

    head_left = tk.Frame(header, bg=SURFACE)
    head_left.pack(side="left", fill="y")
    if wide_logo is not None:
        tk.Label(head_left, image=wide_logo, bg=SURFACE).pack(side="left")
    else:
        if icon is not None:
            mark = icon.subsample(3, 3)
            imgs.append(mark)
            tk.Label(head_left, image=mark, bg=SURFACE).pack(side="left", padx=(0, 10))
        tk.Label(head_left, text="MouseKinetics Studio", bg=SURFACE, fg=TEXT, font=(sans, 16, "bold")).pack(side="left")

    head_right = tk.Frame(header, bg=SURFACE)
    head_right.pack(side="right", anchor="ne")
    tk.Label(
        head_right,
        text=f"v{__version__}",
        bg=SURFACE_2,
        fg=ACCENT,
        font=(mono, 10, "bold"),
        padx=8,
        pady=3,
        highlightthickness=1,
        highlightbackground=LINE_STRONG,
    ).pack(side="top", anchor="e", pady=(2, 8))

    lang_bar = tk.Frame(head_right, bg=SURFACE)
    lang_bar.pack(side="top", anchor="e")
    lang_btns: dict[str, tk.Label] = {}

    # Main content body
    body = tk.Frame(root, bg=BG, padx=24, pady=20)
    body.pack(fill="both", expand=True)

    status_row = tk.Frame(body, bg=BG)
    status_row.pack(fill="x", anchor="w")
    dot_canvas = tk.Canvas(status_row, width=12, height=12, bg=BG, highlightthickness=0)
    dot_canvas.pack(side="left", padx=(0, 9), pady=(3, 0))
    dot_id = dot_canvas.create_oval(2, 2, 10, 10, fill=WARN, outline="")

    status_var = tk.StringVar(value=tr("starting"))
    tk.Label(
        status_row,
        textvariable=status_var,
        bg=BG,
        fg=TEXT,
        font=(sans, 13, "bold"),
        justify="left",
        wraplength=420,
    ).pack(side="left", fill="x")

    desc_var = tk.StringVar(value=tr("desc"))
    tk.Label(
        body,
        textvariable=desc_var,
        bg=BG,
        fg=DIM,
        font=(sans, 11),
        justify="left",
        wraplength=460,
    ).pack(anchor="w", pady=(8, 16))

    # Info card: clickable local address + Copy button + Compute device
    card = tk.Frame(body, bg=SURFACE, padx=14, pady=12, highlightthickness=1, highlightbackground=LINE)
    card.pack(fill="x", pady=(0, 18))

    addr_lbl_var = tk.StringVar(value=tr("addr_lbl"))
    tk.Label(card, textvariable=addr_lbl_var, bg=SURFACE, fg=DIM, font=(sans, 9, "bold")).pack(anchor="w")

    addr_row = tk.Frame(card, bg=SURFACE)
    addr_row.pack(fill="x", pady=(4, 10))
    addr = tk.Label(
        addr_row,
        text=url,
        bg=SURFACE_2,
        fg=ACCENT,
        font=(mono, 11, "bold"),
        padx=10,
        pady=6,
        cursor="hand2",
        highlightthickness=1,
        highlightbackground=LINE_STRONG,
    )
    addr.pack(side="left", fill="x", expand=True)
    addr.bind("<Button-1>", lambda _e: webbrowser.open(url))

    def _copy_text(value: str, btn_lbl: tk.Label, text_var: tk.StringVar, flag_key: str) -> None:
        root.clipboard_clear()
        root.clipboard_append(value)
        lang_state[flag_key] = True
        text_var.set(tr("copied"))
        btn_lbl.configure(fg=OK)

        def reset_copy() -> None:
            lang_state[flag_key] = False
            text_var.set(tr("copy"))
            btn_lbl.configure(fg=TEXT)

        root.after(1600, reset_copy)

    copy_var = tk.StringVar(value=tr("copy"))
    copy_btn = tk.Label(
        addr_row,
        textvariable=copy_var,
        bg=SURFACE_2,
        fg=TEXT,
        font=(sans, 10),
        padx=10,
        pady=6,
        cursor="hand2",
        highlightthickness=1,
        highlightbackground=LINE_STRONG,
    )
    copy_btn.pack(side="left", padx=(8, 0))
    copy_btn.bind("<Button-1>", lambda _e: _copy_text(url, copy_btn, copy_var, "copied"))

    tk.Frame(card, bg=LINE, height=1).pack(fill="x", pady=(0, 8))
    dev_row = tk.Frame(card, bg=SURFACE)
    dev_row.pack(fill="x")
    compute_lbl_var = tk.StringVar(value=tr("compute_lbl"))
    tk.Label(dev_row, textvariable=compute_lbl_var, bg=SURFACE, fg=DIM, font=(sans, 9, "bold")).pack(side="left")
    device_var = tk.StringVar(value=tr("checking"))
    tk.Label(dev_row, textvariable=device_var, bg=SURFACE, fg=TEXT, font=(sans, 10)).pack(side="right")

    tk.Frame(card, bg=LINE, height=1).pack(fill="x", pady=(8, 8))
    lan_row = tk.Frame(card, bg=SURFACE)
    lan_row.pack(fill="x")
    lan_lbl_var = tk.StringVar(value=tr("lan_lbl"))
    tk.Label(lan_row, textvariable=lan_lbl_var, bg=SURFACE, fg=DIM, font=(sans, 9, "bold")).pack(side="left")

    lan_state = {"switching": False, "copied_lan": False, "ip": ""}
    lang_state["copied_lan"] = False
    lan_pill = tk.Label(
        lan_row,
        text="",
        font=(sans, 9, "bold"),
        padx=10,
        pady=3,
        cursor="hand2",
        highlightthickness=1,
    )
    lan_pill.pack(side="right")

    lan_panel = tk.Frame(card, bg=SURFACE)
    lan_hint_var = tk.StringVar(value=tr("lan_hint"))
    tk.Label(lan_panel, textvariable=lan_hint_var, bg=SURFACE, fg=DIM, font=(sans, 9), justify="left", wraplength=420).pack(anchor="w", pady=(8, 6))

    lan_body = tk.Frame(lan_panel, bg=SURFACE)
    lan_body.pack(fill="x")

    lan_qr = tk.Canvas(lan_body, width=108, height=108, bg="#ffffff", highlightthickness=1, highlightbackground=LINE_STRONG)
    lan_right = tk.Frame(lan_body, bg=SURFACE)
    lan_right.pack(side="left", fill="both", expand=True)

    lan_url_var = tk.StringVar(value="")
    lan_url_lbl = tk.Label(
        lan_right,
        textvariable=lan_url_var,
        bg=SURFACE_2,
        fg=ACCENT,
        font=(mono, 10, "bold"),
        padx=8,
        pady=6,
        highlightthickness=1,
        highlightbackground=LINE_STRONG,
    )
    lan_url_lbl.pack(fill="x", pady=(0, 6))
    copy_lan_var = tk.StringVar(value=tr("copy"))
    copy_lan_btn = tk.Label(
        lan_right,
        textvariable=copy_lan_var,
        bg=SURFACE_2,
        fg=TEXT,
        font=(sans, 9),
        padx=10,
        pady=4,
        cursor="hand2",
        highlightthickness=1,
        highlightbackground=LINE_STRONG,
    )
    copy_lan_btn.pack(anchor="w")
    copy_lan_btn.bind("<Button-1>", lambda _e: _copy_text(lan_url_var.get(), copy_lan_btn, copy_lan_var, "copied_lan"))

    def _resize_to_fit() -> None:
        root.update_idletasks()
        w = max(510, root.winfo_reqwidth())
        h = root.winfo_reqheight() + 4
        root.geometry(f"{w}x{h}")

    def _draw_lan_qr(lan_url: str) -> None:
        lan_qr.delete("all")
        mat = qr_matrix_for_url(lan_url)
        if not mat:
            return
        n = len(mat)
        quiet = 2
        size = 108
        cell = size / (n + 2 * quiet)
        for r, row in enumerate(mat):
            for c, dark in enumerate(row):
                if dark:
                    x0 = (c + quiet) * cell
                    y0 = (r + quiet) * cell
                    lan_qr.create_rectangle(x0, y0, x0 + cell, y0 + cell, fill="#111111", outline="")

    def refresh_lan_ui(resize: bool = False) -> None:
        if lan_state["switching"]:
            lan_pill.configure(text=tr("lan_switching"), bg=SURFACE_2, fg=WARN, highlightbackground=WARN)
            return
        on = controller.lan
        lan_pill.configure(
            text=tr("lan_on" if on else "lan_off"),
            bg=ACCENT if on else SURFACE_2,
            fg=ACCENT_INK if on else DIM,
            highlightbackground=ACCENT if on else LINE_STRONG,
        )
        if on:
            ip = detect_lan_ip()
            lan_state["ip"] = ip
            if ip and controller.tls_thread is not None:  # the token goes only over HTTPS
                lan_url = f"https://{ip}:{controller.tls_port}/telefon?pair={netguard.token()}"
                lan_hint_var.set(tr("lan_hint"))
                lan_url_var.set(lan_url)
                lan_qr.pack(side="left", padx=(0, 10))
                copy_lan_btn.pack(anchor="w")
                _draw_lan_qr(lan_url)
            else:
                lan_hint_var.set(tr("lan_none"))
                lan_url_var.set("")
                lan_qr.pack_forget()
                copy_lan_btn.pack_forget()
            lan_panel.pack(fill="x")
        else:
            lan_panel.pack_forget()
        if resize:
            _resize_to_fit()

    def toggle_lan() -> None:
        if lan_state["switching"] or lang_state["phase"] == "stopping":
            return
        target = not controller.lan
        lan_state["switching"] = True
        refresh_lan_ui()

        def worker() -> None:
            controller.set_lan(target)

            def done() -> None:
                lan_state["switching"] = False
                refresh_lan_ui(resize=True)

            root.after(0, done)

        threading.Thread(target=worker, daemon=True).start()

    lan_pill.bind("<Button-1>", lambda _e: toggle_lan())

    # Action bar
    buttons = tk.Frame(body, bg=BG)
    buttons.pack(fill="x")

    def stop() -> None:
        lang_state["phase"] = "stopping"
        dot_canvas.itemconfig(dot_id, fill=DIM)
        status_var.set(tr("stopping"))
        controller.stop_async()
        root.after(280, root.destroy)

    def make_button(parent, text_var, command, primary: bool):
        fg = ACCENT_INK if primary else TEXT
        bg = ACCENT if primary else SURFACE
        hover_bg = ACCENT_HOVER if primary else SURFACE_2
        border = ACCENT if primary else LINE_STRONG
        b = tk.Label(
            parent,
            textvariable=text_var,
            bg=bg,
            fg=fg,
            font=(sans, 11, "bold" if primary else "normal"),
            padx=18,
            pady=9,
            cursor="hand2",
            highlightthickness=1,
            highlightbackground=border,
        )
        b.bind("<Button-1>", lambda _e: command())
        b.bind("<Enter>", lambda _e: b.configure(bg=hover_bg))
        b.bind("<Leave>", lambda _e: b.configure(bg=bg))
        return b

    open_var = tk.StringVar(value=tr("open"))
    quit_var = tk.StringVar(value=tr("quit"))
    make_button(buttons, open_var, lambda: webbrowser.open(url), True).pack(side="left")
    make_button(buttons, quit_var, stop, False).pack(side="right")

    def refresh_language() -> None:
        status_var.set(tr(lang_state["phase"]))
        desc_var.set(tr("desc"))
        addr_lbl_var.set(tr("addr_lbl"))
        compute_lbl_var.set(tr("compute_lbl"))
        if device_var.get() in (_STRINGS["en"]["checking"], _STRINGS["hu"]["checking"]):
            device_var.set(tr("checking"))
        copy_var.set(tr("copied" if lang_state["copied"] else "copy"))
        copy_lan_var.set(tr("copied" if lang_state["copied_lan"] else "copy"))
        lan_lbl_var.set(tr("lan_lbl"))
        open_var.set(tr("open"))
        quit_var.set(tr("quit"))
        refresh_lan_ui()
        for code, lbl in lang_btns.items():
            active = code == lang_state["cur"]
            lbl.configure(
                bg=ACCENT if active else SURFACE_2,
                fg=ACCENT_INK if active else DIM,
                highlightbackground=ACCENT if active else LINE,
            )

    def set_lang(code: str) -> None:
        lang_state["cur"] = code
        refresh_language()

    for code in ("en", "hu"):
        lbl = tk.Label(
            lang_bar,
            text=code.upper(),
            font=(sans, 9, "bold"),
            padx=7,
            pady=2,
            cursor="hand2",
            highlightthickness=1,
        )
        lbl.pack(side="left", padx=(4, 0))
        lbl.bind("<Button-1>", lambda _e, c=code: set_lang(c))
        lang_btns[code] = lbl
    refresh_language()

    health_started = {"done": False}

    def fetch_health() -> None:
        try:
            with urllib.request.urlopen(f"{url}api/health", timeout=3.0) as r:  # noqa: S310 - local only
                data = json.loads(r.read().decode())
                label = str((data.get("device") or {}).get("label") or "").strip()
                if label:
                    root.after(0, lambda: device_var.set(label))
        except Exception:
            log.debug("could not read the phone device label for the window", exc_info=True)

    def poll() -> None:
        if shutdown_event is not None and shutdown_event.is_set():
            stop()
            return
        if ready.is_set() and lang_state["phase"] == "starting":
            lang_state["phase"] = "running"
            dot_canvas.itemconfig(dot_id, fill=OK)
            status_var.set(tr("running"))
            if not health_started["done"]:
                health_started["done"] = True
                threading.Thread(target=fetch_health, daemon=True).start()
        if lang_state["phase"] != "stopping":
            root.after(220, poll)

    root.protocol("WM_DELETE_WINDOW", stop)
    refresh_lan_ui()
    root.after(200, poll)
    root.update_idletasks()
    w = max(510, root.winfo_reqwidth())
    h = root.winfo_reqheight() + 4
    root.geometry(f"{w}x{h}+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 3}")
    root.mainloop()
    return True


def main(argv: list[str] | None = None) -> int:
    _setup_windowed_stdio()
    ap = argparse.ArgumentParser(description="MouseKinetics Studio")
    ap.add_argument("--port", type=int, default=8010)
    ap.add_argument("--no-browser", action="store_true", help="do not open browser automatically")
    ap.add_argument("--no-gui", action="store_true", help="console only, no desktop window")
    ap.add_argument("--lan", action="store_true", help="allow access from phones/devices on local Wi-Fi")
    ap.add_argument("--no-lan", action="store_true", help="restrict server to localhost (127.0.0.1)")
    args = ap.parse_args(argv)

    if _already_running(args.port):  # a second double-click opens the running studio instead of a second one
        if not args.no_browser:
            webbrowser.open(f"http://127.0.0.1:{args.port}/")
        print(f"MouseKinetics Studio already running: http://127.0.0.1:{args.port}/")
        return 0
    saved_lan = bool(user_settings.load().get("lan_access", False))
    lan = False if args.no_lan else (True if args.lan else saved_lan)
    port = free_port(args.port)
    url = f"http://127.0.0.1:{port}/"
    from .app import create_app  # noqa: PLC0415

    shutdown_event = threading.Event()

    def request_shutdown() -> None:
        shutdown_event.set()
        controller.stop_async()

    controller = _ServerController(port=port, lan=lan, app=create_app(on_shutdown=request_shutdown))
    controller.start()
    ready = threading.Event()

    def open_when_ready() -> None:
        if wait_for_server(port):
            if not args.no_browser:
                webbrowser.open(url)
            ready.set()

    threading.Thread(target=open_when_ready, daemon=True).start()

    if args.no_gui or not _control_window(url, controller, ready, shutdown_event):
        lan_ip = detect_lan_ip() if lan else ""
        lan_info = f" | Wi-Fi: http://{lan_ip}:{port}/" if lan_ip else ""
        print(f"MouseKinetics Studio v{__version__}: {url}{lan_info}  (Ctrl+C to stop)")
        try:
            while controller.is_alive() and not shutdown_event.is_set():
                time.sleep(0.5)
        except KeyboardInterrupt:
            controller.stop_async()
    controller.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
