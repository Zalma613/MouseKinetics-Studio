"""Start MouseKinetics Studio: local server + a small desktop window that says where the interface is.

``python -m mousekinetics``            window + browser
``python -m mousekinetics --no-gui``   console only (servers, CI)

Closing the window stops the server.
"""

from __future__ import annotations

import argparse
import socket
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

from . import __version__

ASSETS = Path(__file__).resolve().parent / "assets"

# window colours follow the app's dark theme
BG, SURFACE, LINE, TEXT, DIM, ACCENT, ACCENT_INK = "#121214", "#18181b", "#2c2c31", "#f4f4f5", "#a1a1aa", "#5bc0be", "#0d2a2a"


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
    import json  # noqa: PLC0415
    import urllib.request  # noqa: PLC0415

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


def _control_window(url: str, server, ready: threading.Event) -> bool:
    """Small native window: status, address, open / stop. Returns False when no display is available."""
    try:
        import tkinter as tk  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return False
    try:
        root = tk.Tk()
    except Exception:  # noqa: BLE001
        return False

    root.title("MouseKinetics Studio")
    root.configure(bg=BG)
    root.resizable(False, False)
    try:
        icon = tk.PhotoImage(file=str(ASSETS / "logo" / "mousekinetics_icon_128.png"))
        root.iconphoto(True, icon)
        mark = icon.subsample(2, 2)  # 64 px
    except Exception:  # noqa: BLE001
        mark = None

    body = tk.Frame(root, bg=BG, padx=28, pady=24)
    body.pack(fill="both", expand=True)
    head = tk.Frame(body, bg=BG)
    head.pack(fill="x")
    if mark is not None:
        tk.Label(head, image=mark, bg=BG).pack(side="left", padx=(0, 14))
    titles = tk.Frame(head, bg=BG)
    titles.pack(side="left", fill="x")
    tk.Label(titles, text="MouseKinetics Studio", bg=BG, fg=TEXT, font=("Helvetica", 16, "bold")).pack(anchor="w")
    tk.Label(titles, text=f"v{__version__}", bg=BG, fg=DIM, font=("Helvetica", 11)).pack(anchor="w")

    status = tk.StringVar(value="A helyi szerver indul…")
    tk.Label(body, textvariable=status, bg=BG, fg=TEXT, font=("Helvetica", 13), justify="left", wraplength=380).pack(anchor="w", pady=(20, 4))
    tk.Label(body, text="A felület a böngésződben nyílik meg. Ezt az ablakot hagyd nyitva, amíg dolgozol: "
             "a bezárása leállítja a programot.", bg=BG, fg=DIM, font=("Helvetica", 11), justify="left",
             wraplength=380).pack(anchor="w")
    addr = tk.Label(body, text=url, bg=SURFACE, fg=ACCENT, font=("Menlo", 12), padx=10, pady=6, cursor="hand2",
                    highlightthickness=1, highlightbackground=LINE)
    addr.pack(anchor="w", fill="x", pady=(14, 18))
    addr.bind("<Button-1>", lambda _e: webbrowser.open(url))

    buttons = tk.Frame(body, bg=BG)
    buttons.pack(fill="x")

    def stop() -> None:
        status.set("Leállítás…")
        server.should_exit = True
        root.after(300, root.destroy)

    # tk.Button ignores colours on macOS; labels styled as buttons look the same on every platform
    def make_button(parent, text, command, primary):
        fg, bg = (ACCENT_INK, ACCENT) if primary else (TEXT, SURFACE)
        b = tk.Label(parent, text=text, bg=bg, fg=fg, font=("Helvetica", 12, "bold" if primary else "normal"),
                     padx=16, pady=8, cursor="hand2", highlightthickness=0 if primary else 1, highlightbackground=LINE)
        b.bind("<Button-1>", lambda _e: command())
        return b

    make_button(buttons, "Megnyitás böngészőben", lambda: webbrowser.open(url), True).pack(side="left")
    make_button(buttons, "Leállítás", stop, False).pack(side="right")

    def poll() -> None:
        if ready.is_set():
            status.set("A felület megnyílt a böngészőben.")
        else:
            root.after(200, poll)

    root.protocol("WM_DELETE_WINDOW", stop)
    root.after(200, poll)
    root.update_idletasks()
    w, h = 460, root.winfo_reqheight()
    root.geometry(f"{w}x{h}+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 3}")
    root.mainloop()
    return True


def main(argv: list[str] | None = None) -> int:
    import uvicorn  # noqa: PLC0415

    _setup_windowed_stdio()
    ap = argparse.ArgumentParser(description="MouseKinetics Studio")
    ap.add_argument("--port", type=int, default=8010)
    ap.add_argument("--no-browser", action="store_true", help="ne nyissa meg a böngészőt")
    ap.add_argument("--no-gui", action="store_true", help="csak konzol, asztali ablak nélkül")
    args = ap.parse_args(argv)

    if _already_running(args.port):  # a second double-click opens the running studio instead of a second one
        if not args.no_browser:
            webbrowser.open(f"http://127.0.0.1:{args.port}/")
        print(f"MouseKinetics Studio már fut: http://127.0.0.1:{args.port}/")
        return 0
    port = free_port(args.port)
    url = f"http://127.0.0.1:{port}/"
    server = uvicorn.Server(uvicorn.Config("mousekinetics.app:app", host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    ready = threading.Event()

    def open_when_ready() -> None:
        if wait_for_server(port):
            if not args.no_browser:
                webbrowser.open(url)
            ready.set()

    threading.Thread(target=open_when_ready, daemon=True).start()

    if args.no_gui or not _control_window(url, server, ready):
        print(f"MouseKinetics Studio v{__version__}: {url}  (leállítás: Ctrl+C)")
        try:
            while thread.is_alive():
                thread.join(0.5)
        except KeyboardInterrupt:
            server.should_exit = True
    server.should_exit = True
    thread.join(timeout=5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
