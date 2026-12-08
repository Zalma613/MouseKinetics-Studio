"""Native folder / file pickers for the browser UI.

A browser cannot tell the server the full path of a chosen folder, so the server opens the operating
system's own dialog: on macOS through AppleScript (in front of the app the user is working in), elsewhere
through Tk in a separate process (Tk must not run in the server's threads).
"""

from __future__ import annotations

import json
import platform
import subprocess
import sys

TIMEOUT_S = 600

_TK_SCRIPT = r"""
import json, sys, tkinter as tk
from tkinter import filedialog
kind, title, exts = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
root = tk.Tk(); root.withdraw(); root.attributes("-topmost", True)
if kind == "folder":
    p = filedialog.askdirectory(title=title, mustexist=False)
else:
    types = [("Fájlok", " ".join("*." + e for e in exts))] if exts else []
    p = filedialog.askopenfilename(title=title, filetypes=types + [("Minden fájl", "*")])
print(json.dumps(p or None))
"""


def _applescript_quote(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def choose(kind: str, title: str = "", extensions: list[str] | None = None) -> str | None:
    """Show a native picker; returns the chosen absolute path, or ``None`` when cancelled."""
    if kind not in ("folder", "file"):
        raise ValueError("kind must be 'folder' or 'file'")
    exts = [e.lower().lstrip(".") for e in (extensions or []) if e]
    if platform.system() == "Darwin":
        what = "choose folder" if kind == "folder" else "choose file"
        prompt = f' with prompt "{_applescript_quote(title)}"' if title else ""
        if kind == "file" and exts:
            # both cases: macOS matches extensions case-sensitively in "of type"
            types = ", ".join(f'"{e}"' for e in sorted({*exts, *(e.upper() for e in exts)}))
            prompt += f" of type {{{types}}}"
        script = (
            "tell application (path to frontmost application as text)\n"
            f"  set p to {what}{prompt}\n"
            "end tell\n"
            "return POSIX path of p"
        )
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=TIMEOUT_S)
        if res.returncode != 0:
            if "-128" in res.stderr:  # user cancelled
                return None
            raise RuntimeError(res.stderr.strip() or "a mappaválasztó nem nyílt meg")
        path = res.stdout.strip()
        return path.rstrip("/") if kind == "folder" and len(path) > 1 else path
    res = subprocess.run([sys.executable, "-c", _TK_SCRIPT, kind, title, json.dumps(exts)],
                         capture_output=True, text=True, timeout=TIMEOUT_S)
    if res.returncode != 0:
        raise RuntimeError("a választóablak nem nyílt meg (nincs grafikus felület?)")
    return json.loads(res.stdout.strip() or "null")
