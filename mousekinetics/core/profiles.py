"""User profiles of this computer: who is working now.

The profile list and the active profile live in the per-computer settings (``settings.json``), so every client of
the program (the browser, later the iPhone app) sees the same ones. No password: a profile only says who is
entering data; the active profile is written into the Jegyzőkönyv (audit log) automatically.
"""

from __future__ import annotations

import threading
from typing import Any

from . import settings

MAX_NAME = 60
MAX_PROFILES = 50
_LOCK = threading.Lock()


def _clean(name: Any) -> str:
    return " ".join(str(name or "").split())[:MAX_NAME]


def _same(a: str, b: str) -> bool:
    return a.casefold() == b.casefold()


def listing() -> dict[str, Any]:
    """``{"profiles": [...], "active": name or ""}``. A name saved by an older version becomes a profile."""
    data = settings.load()
    names = [n for n in (_clean(x) for x in data.get("profiles") or []) if n]
    active = _clean(data.get("active_profile"))
    legacy = _clean(data.get("user_name"))
    if not names and legacy:
        names = [legacy]
        active = active or legacy
    if active and not any(_same(active, n) for n in names):
        active = ""
    return {"profiles": names, "active": next((n for n in names if _same(n, active)), "")}


def active() -> str:
    return listing()["active"]


def add(name: str, activate: bool = True) -> dict[str, Any]:
    name = _clean(name)
    if not name:
        raise ValueError("a profil neve üres")
    with _LOCK:
        cur = listing()
        names = cur["profiles"]
        existing = next((n for n in names if _same(n, name)), None)
        if existing is None:
            if len(names) >= MAX_PROFILES:
                raise ValueError("túl sok profil")
            names.append(name)
            existing = name
        settings.save({"profiles": names, "active_profile": existing if activate else cur["active"], "user_name": ""})
    return listing()


def set_active(name: str) -> dict[str, Any]:
    name = _clean(name)
    with _LOCK:
        cur = listing()
        if not name:
            settings.save({"profiles": cur["profiles"], "active_profile": "", "user_name": ""})
            return listing()
        match = next((n for n in cur["profiles"] if _same(n, name)), None)
        if match is None:
            raise ValueError("nincs ilyen profil")
        settings.save({"profiles": cur["profiles"], "active_profile": match, "user_name": ""})
    return listing()


def remove(name: str) -> dict[str, Any]:
    """Removing a profile never touches the log: earlier events keep the name they were written with."""
    with _LOCK:
        cur = listing()
        names = [n for n in cur["profiles"] if not _same(n, _clean(name))]
        act = cur["active"] if any(_same(cur["active"], n) for n in names) else ""
        settings.save({"profiles": names, "active_profile": act, "user_name": ""})
    return listing()
