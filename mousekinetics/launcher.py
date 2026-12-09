"""Start MouseKinetics Studio: local server + a small desktop window that says where the interface is.

``python -m mousekinetics``            window + browser
``python -m mousekinetics --no-gui``   console only (servers, CI)

Closing the window stops the server.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import socket
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Iterable

from . import __version__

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
    },
}


def _enable_hidpi() -> None:
    """Ask Windows to render Tk fonts sharply on HiDPI displays."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass


def _choose_font_family(available: Iterable[str], preferred: Iterable[str], fallback: str) -> str:
    by_lower = {str(f).lower(): str(f) for f in available}
    for cand in preferred:
        hit = by_lower.get(cand.lower())
        if hit:
            return hit
    return fallback


def _setup_windowed_stdio() -> None:
    """A windowed bundle has no console: send output to a log file."""
    if sys.stdout is None or sys.stderr is None:
        log = open(Path(tempfile.gettempdir()) / "mousekinetics_studio.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log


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
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as r:  # noqa: S310 - local only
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


def _control_window(url: str, server, ready: threading.Event, shutdown_event: threading.Event | None = None) -> bool:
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

    def copy_url() -> None:
        root.clipboard_clear()
        root.clipboard_append(url)
        lang_state["copied"] = True
        copy_var.set(tr("copied"))
        copy_btn.configure(fg=OK)

        def reset_copy() -> None:
            lang_state["copied"] = False
            copy_var.set(tr("copy"))
            copy_btn.configure(fg=TEXT)

        root.after(1600, reset_copy)

    copy_btn.bind("<Button-1>", lambda _e: copy_url())

    tk.Frame(card, bg=LINE, height=1).pack(fill="x", pady=(0, 8))
    dev_row = tk.Frame(card, bg=SURFACE)
    dev_row.pack(fill="x")
    compute_lbl_var = tk.StringVar(value=tr("compute_lbl"))
    tk.Label(dev_row, textvariable=compute_lbl_var, bg=SURFACE, fg=DIM, font=(sans, 9, "bold")).pack(side="left")
    device_var = tk.StringVar(value=tr("checking"))
    tk.Label(dev_row, textvariable=device_var, bg=SURFACE, fg=TEXT, font=(sans, 10)).pack(side="right")

    # Action bar
    buttons = tk.Frame(body, bg=BG)
    buttons.pack(fill="x")

    def stop() -> None:
        lang_state["phase"] = "stopping"
        dot_canvas.itemconfig(dot_id, fill=DIM)
        status_var.set(tr("stopping"))
        server.should_exit = True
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
        open_var.set(tr("open"))
        quit_var.set(tr("quit"))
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
        except Exception:  # noqa: BLE001
            pass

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
    root.after(200, poll)
    root.update_idletasks()
    w = max(510, root.winfo_reqwidth())
    h = root.winfo_reqheight() + 4
    root.geometry(f"{w}x{h}+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 3}")
    root.mainloop()
    return True


def main(argv: list[str] | None = None) -> int:
    import uvicorn  # noqa: PLC0415

    _setup_windowed_stdio()
    ap = argparse.ArgumentParser(description="MouseKinetics Studio")
    ap.add_argument("--port", type=int, default=8010)
    ap.add_argument("--no-browser", action="store_true", help="do not open browser automatically")
    ap.add_argument("--no-gui", action="store_true", help="console only, no desktop window")
    args = ap.parse_args(argv)

    if _already_running(args.port):  # a second double-click opens the running studio instead of a second one
        if not args.no_browser:
            webbrowser.open(f"http://127.0.0.1:{args.port}/")
        print(f"MouseKinetics Studio already running: http://127.0.0.1:{args.port}/")
        return 0
    port = free_port(args.port)
    url = f"http://127.0.0.1:{port}/"
    from . import app as app_mod  # noqa: PLC0415

    shutdown_event = threading.Event()

    def request_shutdown() -> None:
        shutdown_event.set()
        server.should_exit = True

    server = uvicorn.Server(uvicorn.Config("mousekinetics.app:app", host="127.0.0.1", port=port, log_level="warning"))
    app_mod.set_shutdown_callback(request_shutdown)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    ready = threading.Event()

    def open_when_ready() -> None:
        if wait_for_server(port):
            if not args.no_browser:
                webbrowser.open(url)
            ready.set()

    threading.Thread(target=open_when_ready, daemon=True).start()

    if args.no_gui or not _control_window(url, server, ready, shutdown_event):
        print(f"MouseKinetics Studio v{__version__}: {url}  (Ctrl+C to stop)")
        try:
            while thread.is_alive() and not shutdown_event.is_set():
                thread.join(0.5)
        except KeyboardInterrupt:
            server.should_exit = True
    app_mod.set_shutdown_callback(None)
    server.should_exit = True
    thread.join(timeout=5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
