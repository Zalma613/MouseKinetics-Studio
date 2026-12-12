"""Quick project health check: finds what is broken or missing without changing anything.

Every finding has a ``kind``, a short ``text`` and, where there is one, a ``fix`` hint for the person (nothing is repaired
silently). The check only reads small files and lists folders, so it is cheap enough for the home screen.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .project import Project

RESULTS = "eredmenyek"


def _bad_json(path: Path) -> bool:
    try:
        json.loads(path.read_text(encoding="utf-8"))
        return False
    except (OSError, ValueError):
        return True


def check(p: Project) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    folder = p.folder
    for name in ("mousekinetics_project.json", "elemzes.json"):
        f = folder / name
        if f.is_file() and _bad_json(f):
            out.append({"kind": "json", "file": name, "text": f"{name} nem olvasható (sérült JSON)",
                        "fix": "Állítsd vissza a biztonsági mentésből a Projekt lépésben."})
    state = folder / "elemzes.json"
    if state.is_file() and not _bad_json(state):
        for src in (json.loads(state.read_text(encoding="utf-8")).get("sources") or []):
            if not Path(str(src)).is_dir():
                out.append({"kind": "source", "file": str(Path(str(src)).name), "text": f"A hozzáadott videómappa már nem található: {Path(str(src)).name}",
                            "fix": "Csatlakoztasd újra a meghajtót, vagy vedd ki a mappát az Elemzés lépésben."})
    base = folder / RESULTS
    if base.is_dir():
        for test_dir in sorted(x for x in base.iterdir() if x.is_dir()):
            for sess_dir in sorted(x for x in test_dir.iterdir() if x.is_dir()):
                for f in sorted(x for x in sess_dir.iterdir() if x.is_dir() and x.name.startswith("Egyed_")):
                    rel = f"{test_dir.name}/{sess_dir.name}/{f.name}"
                    if not any(f.glob("*.csv")):
                        out.append({"kind": "empty_result", "file": rel, "text": f"Üres eredménymappa (nincs benne táblázat): {rel}",
                                    "fix": "Futtasd újra az elemzést ennél az állatnál."})
                    rv = f / "atnezes.json"
                    if rv.is_file() and _bad_json(rv):
                        out.append({"kind": "review_json", "file": rel, "text": f"Sérült átnézés-fájl: {rel}/atnezes.json",
                                    "fix": "Állítsd vissza a mentésből; a program nem javítja át magától."})
    return out
