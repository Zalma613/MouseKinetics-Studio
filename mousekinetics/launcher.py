"""Start MouseKinetics Studio and open it in the default browser (``python -m mousekinetics``)."""

from __future__ import annotations

import argparse
import socket
import threading
import time
import webbrowser


def _free_port(preferred: int) -> int:
    for port in [preferred, *range(preferred + 1, preferred + 20)]:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise RuntimeError("nincs szabad port 8010-8029 között")


def main(argv: list[str] | None = None) -> int:
    import uvicorn  # noqa: PLC0415

    ap = argparse.ArgumentParser(description="MouseKinetics Studio")
    ap.add_argument("--port", type=int, default=8010)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args(argv)
    port = _free_port(args.port)
    url = f"http://127.0.0.1:{port}/"
    if not args.no_browser:
        threading.Thread(target=lambda: (time.sleep(1.2), webbrowser.open(url)), daemon=True).start()
    print(f"MouseKinetics Studio: {url}  (leállítás: Ctrl+C)")
    uvicorn.run("mousekinetics.app:app", host="127.0.0.1", port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
