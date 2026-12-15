"""Which recordings a project has, whose they are, and whether they were analysed yet.

A recording belongs to an animal / test / session by its file name (the studio's naming scheme), or, when the
name says nothing, by the ID card the assistant showed at its start (read from the first seconds, then kept in
``elemzes.json`` so it is read only once).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional

from ...core.animals import active_on, status_text
from ...core.fsutil import atomic_write_text
from ...core.naming import clean_part, parse_filename
from ...core.project import Project

ANALYSIS_FILE = "elemzes.json"
RESULTS_DIR = "eredmenyek"
RECORDINGS_DIR = "felvetelek"
STAGING_DIR = "_bemenet"
VIDEO_EXTS = {".mov", ".mp4", ".m4v", ".avi", ".mkv", ".mts", ".m2ts", ".webm"}

# test -> analysis kinds the engine has for it
KINDS = {
    "letra": [("letra", "Létra, álló kamera"), ("letra-mozgo", "Létra, mozgó kamera")],
    "hotpad": [("hotpad", "Hotpad, videó (vizuális)"), ("hotpad-hang", "Hotpad, csippanás (hang)")],
}


def load_state(p: Project) -> dict[str, Any]:
    try:
        data = json.loads((p.folder / ANALYSIS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data.setdefault("sources", [])
    data.setdefault("identified", {})
    return data


def save_state(p: Project, data: dict[str, Any]) -> None:
    atomic_write_text(p.folder / ANALYSIS_FILE, json.dumps(data, ensure_ascii=False, indent=2))


def add_source(p: Project, folder: str) -> dict[str, Any]:
    f = Path(folder).expanduser()
    if not f.is_dir():
        raise ValueError("A mappa nem létezik")
    data = load_state(p)
    s = str(f.resolve())
    if s not in data["sources"]:
        data["sources"].append(s)
    save_state(p, data)
    return data


def remove_source(p: Project, folder: str) -> dict[str, Any]:
    data = load_state(p)
    data["sources"] = [s for s in data["sources"] if s != folder]
    save_state(p, data)
    return data


def staged_stem(animal: str, trial: int) -> str:
    """Name the engine sees: the animal ID becomes the subject ID of its results."""
    a = clean_part(animal)
    return a if trial <= 1 else f"{a}_p{trial}"


def out_dir(p: Project, test: str, session: str) -> Path:
    return p.folder / RESULTS_DIR / clean_part(test) / clean_part(session)


def _videos(folder: Path) -> list[Path]:
    """Video files below ``folder``, without the staging and results folders (not even walked into)."""
    out: list[Path] = []
    if not folder.is_dir() or STAGING_DIR in folder.parts:
        return out
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in (STAGING_DIR, RESULTS_DIR)]
        for name in files:
            if name.startswith("._") or Path(name).suffix.lower() not in VIDEO_EXTS:
                continue
            f = Path(root) / name
            if f.is_file():
                out.append(f)
    return out


SUBJECT_SUFFIXES = ("_eredmenyek", "_hotpad")  # the engine's per-animal result folders: Egyed_<stem><suffix>


def _subject_dirs(d: Path) -> set[str]:
    try:
        return {x.name for x in d.iterdir() if x.name.startswith("Egyed_") and x.is_dir()}
    except OSError:
        return set()


def _analysed(p: Project, test: str, session: str, animal: str, trial: int,
              cache: Optional[dict[Path, set[str]]] = None) -> bool:
    d = out_dir(p, test, session)
    if cache is not None:
        if d not in cache:
            cache[d] = _subject_dirs(d)
        names = cache[d]
    else:
        names = _subject_dirs(d)
    stem = staged_stem(animal, trial)
    # exact names: "Egyed_A1_" as a prefix would also match trial 2's "Egyed_A1_p2_eredmenyek"
    return any(f"Egyed_{stem}{suf}" in names for suf in SUBJECT_SUFFIXES)


def describe(p: Project, path: Path, state: dict[str, Any], source: str,
             animal_rows: Optional[dict[str, dict[str, str]]] = None,
             _dirs: Optional[dict[Path, set[str]]] = None) -> dict[str, Any]:
    item: dict[str, Any] = {"path": str(path), "name": path.name, "source": source, "size_mb": round(path.stat().st_size / 1e6, 1),
                            "animal": "", "test": "", "session": "", "trial": 1, "how": "", "warning": ""}
    meta: Optional[dict[str, Any]] = None
    parsed = parse_filename(path.name)
    if parsed is not None:
        meta = {"animal": parsed.animal, "test": parsed.test, "session": parsed.time, "trial": parsed.trial, "code": parsed.round}
        item["how"] = "fájlnév"
    else:
        ident = state["identified"]
        # an imported video is remembered by its resolved path, the scan finds it by the folder's own spelling
        meta = ident.get(str(path)) or (ident.get(str(path.resolve())) if ident else None)
        if meta is not None:
            item["how"] = str(meta.get("how") or "QR-kártya")
    if meta is None:
        item["status"] = "ismeretlen"
        return item
    item.update({k: meta.get(k, item[k]) for k in ("animal", "test", "session", "trial")})
    code = meta.get("code", "")
    if code and code.upper() != p.code.upper():
        item["warning"] = f"másik projekt ({code})"
    if p.session(item["session"]) is None:
        item["warning"] = item["warning"] or "ismeretlen mérési alkalom"
    if item["test"] not in KINDS:
        item["warning"] = item["warning"] or "ehhez a teszthez nincs elemző"
    row = (animal_rows or {}).get(str(item["animal"]).upper())
    if row is not None:  # the animal sheet's own columns (group, dose, ...), for sorting the list
        item["fields"] = {k: v for k, v in row.items() if k != "Egyed_ID"}
    sess = p.session(item["session"])
    if animal_rows is not None and row is None:
        item["warning"] = item["warning"] or "nincs az állattáblában"
    elif row is not None and sess is not None and sess.date and not active_on(row, sess.date):
        item["warning"] = item["warning"] or f"az alkalom napján nem volt a kísérletben ({status_text(row) or 'később került be'})"
    item["status"] = "elemezve" if _analysed(p, item["test"], item["session"], item["animal"], int(item["trial"]), _dirs) else "új"
    return item


def scan(p: Project) -> list[dict[str, Any]]:
    state = load_state(p)
    try:
        animal_rows: Optional[dict[str, dict[str, str]]] = {r["Egyed_ID"].upper(): r for r in p.animals()[1]}
    except (OSError, ValueError):
        animal_rows = None
    seen: set[str] = set()
    dirs: dict[Path, set[str]] = {}  # each result folder is listed once per scan, not once per video
    items = []
    folders = [(p.folder / RECORDINGS_DIR, "Felvétel")] + [(Path(s), Path(s).name) for s in state["sources"]]
    for folder, label in folders:
        for f in sorted(_videos(folder)):
            key = str(f.resolve())
            if key in seen:
                continue
            seen.add(key)
            items.append(describe(p, f, state, label, animal_rows, dirs))
    return items


def remember_card(p: Project, path: str, card: dict[str, Any], how: str = "QR-kártya") -> None:
    data = load_state(p)
    entry: dict[str, Any] = {
        "animal": card.get("animal", ""),
        "test": card.get("test", ""),
        "session": card.get("time", ""),
        "trial": 1,
        "code": card.get("round", ""),
    }
    if how and how != "QR-kártya":
        entry["how"] = how
    data["identified"][path] = entry
    save_state(p, data)


def results(p: Project) -> list[dict[str, Any]]:
    base = p.folder / RESULTS_DIR
    out = []
    if not base.is_dir():
        return out
    for test_dir in sorted(x for x in base.iterdir() if x.is_dir()):
        for sess_dir in sorted(x for x in test_dir.iterdir() if x.is_dir()):
            subjects = [x for x in sess_dir.iterdir() if x.is_dir() and x.name.startswith("Egyed_")]
            tables = sorted(x.name for x in sess_dir.glob("*.csv"))
            if subjects or tables:
                out.append({"test": test_dir.name, "session": sess_dir.name, "folder": str(sess_dir),
                            "subjects": len(subjects), "tables": tables})
    return out
