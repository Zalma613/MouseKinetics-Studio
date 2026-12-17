"""Which recordings a project has, whose they are, and whether they were analysed yet.

A recording belongs to an animal / test / session by its file name (the studio's naming scheme), or, when the
name says nothing, by the ID card the assistant showed at its start (read from the first seconds, then kept in
``elemzes.json`` so it is read only once).
"""

from __future__ import annotations

import datetime as dt
import glob
import json
import os
import shutil
from pathlib import Path
from typing import Any, Optional

from ...core import audit
from ...core.animals import active_on, status_text
from ...core.fsutil import atomic_write_text
from ...core.naming import clean_part, natural_key, parse_filename
from ...core.project import Project
from . import identify
from . import clipcheck

ANALYSIS_FILE = "elemzes.json"
RESULTS_DIR = "eredmenyek"
RECORDINGS_DIR = "felvetelek"
STAGING_DIR = "_bemenet"
SOURCE_FILE = "forras.json"  # in each Egyed_* result folder: which video the results were made from
VIDEO_EXTS = {".mov", ".mp4", ".m4v", ".avi", ".mkv", ".mts", ".m2ts", ".webm"}

# test -> analysis kinds the engine has for it
KINDS = {
    "letra": [("letra", "Létra, álló kamera"), ("letra-mozgo", "Létra, mozgó kamera")],
    "hotpad": [("hotpad", "Hotpad, videó (vizuális)"), ("hotpad-hang", "Hotpad, csippanás (hang)")],
}


# How a remembered identification was made. Everything else (older versions wrote "fájlnév (felismerve)" and
# other loose name matches, with no per-field source) was never checked by the user.
_TRUSTED_HOW = {"", "QR-kártya", "megerősítve", "megadva"}
LEGACY_HOW = "javaslat (régi azonosítás)"


def _migrate_loose(p: Project, data: dict[str, Any]) -> int:
    """One-time: identifications made by loose name matching before v1.10.59 become suggestions the user must confirm."""
    n = 0
    for entry in data["identified"].values():
        how = str(entry.get("how") or "")
        if how in _TRUSTED_HOW or entry.get("how_fields") or entry.get("confirmed") or how.startswith("javaslat"):
            continue
        entry["how"] = LEGACY_HOW
        entry["how_fields"] = {k: LEGACY_HOW for k in ("animal", "test", "session") if entry.get(k)}
        n += 1
    return n


def load_state(p: Project) -> dict[str, Any]:
    try:
        data = json.loads((p.folder / ANALYSIS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data.setdefault("sources", [])
    data.setdefault("identified", {})
    data.setdefault("templates", {})  # source folder -> file name pattern such as "{animal}_{trial}"
    data.setdefault("not_animal", [])  # paths marked as "not an animal recording" (calibration clips, tests)
    migrated = _migrate_loose(p, data)
    if migrated:
        try:
            save_state(p, data)
            audit.log(p.folder, "azonositas_migracio", {"videos": migrated})
        except OSError:
            pass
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


def set_template(p: Project, folder: str, template: str) -> dict[str, Any]:
    """The file name pattern of one source folder; ``{animal}`` is needed, ``{trial}``, ``{test}``, ``{session}`` are optional."""
    template = template.strip()
    if template and "{animal}" not in template:
        raise ValueError("A sablonban kell a {animal} jelölés")
    data = load_state(p)
    key = str(Path(folder).expanduser().resolve())
    if template:
        data["templates"][key] = template
    else:
        data["templates"].pop(key, None)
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


def _touched_since(d: Path, since: float) -> bool:
    """Did the analysis write into this result folder at or after ``since`` (an epoch second)?"""
    try:
        newest = d.stat().st_mtime
        for x in d.iterdir():
            if x.name != SOURCE_FILE and x.is_file():
                newest = max(newest, x.stat().st_mtime)
    except OSError:
        return False
    return newest >= since - 1.0


def write_sources(out: Path, videos: list[dict[str, Any]], scoring: Optional[dict[str, float]] = None,
                  since: Optional[float] = None) -> None:
    """Write ``forras.json`` into the result folder of each analysed video (path, size, mtime, fingerprint).

    ``scoring`` (hot plate runs) adds the ``cutoff_sec`` and ``score_cap_sec`` the run was scored with.
    With ``since`` (the run's start) only folders the run actually wrote into get a record: the engine goes on when one
    video fails, and an older result in the same slot must not be tied to the new video.
    """
    for v in videos:
        try:
            src = Path(v["path"])
            st = src.stat()
            info = {"file": src.name, "path": str(src.resolve()), "size": st.st_size, "mtime_ns": st.st_mtime_ns,
                    "fingerprint": audit.fingerprint(src), **(scoring or {})}
        except (OSError, KeyError):
            continue
        stem = staged_stem(v["animal"], int(v.get("trial", 1)))
        for suf in SUBJECT_SUFFIXES:
            d = out / f"Egyed_{stem}{suf}"
            if d.is_dir() and (since is None or _touched_since(d, since)):
                try:
                    atomic_write_text(d / SOURCE_FILE, json.dumps(info, ensure_ascii=False, indent=2))
                except OSError:
                    pass  # the status falls back to "source unknown"


_FP_CACHE: dict[tuple[str, int, int], str] = {}


def _fingerprint_of(path: Path) -> Optional[str]:
    try:
        st = path.stat()
        key = (str(path), st.st_size, st.st_mtime_ns)
        if key not in _FP_CACHE:
            if len(_FP_CACHE) > 5000:
                _FP_CACHE.clear()
            _FP_CACHE[key] = audit.fingerprint(path)
        return _FP_CACHE[key]
    except OSError:
        return None


def _recorded_fingerprints(d: Path) -> dict[str, str]:
    """Older runs kept no ``forras.json``, but their job record lists each video's fingerprint: stem -> fingerprint."""
    out: dict[str, str] = {}
    for f in sorted(glob.glob(str(d / "_jegyzokonyv_*.json"))):  # oldest first, so the latest run wins
        try:
            rec = json.loads(Path(f).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(rec, dict) or rec.get("state") != "kész":
            continue
        for v in rec.get("files") or []:
            if isinstance(v, dict) and v.get("fingerprint"):
                try:
                    out[staged_stem(str(v.get("animal", "")), int(v.get("trial", 1)))] = str(v["fingerprint"])
                except (TypeError, ValueError):
                    continue
    return out


def source_state(d: Path, stem: str, video: Path, names: set[str]) -> str:
    """``"match"`` / ``"other"`` (results come from a different video) / ``"unknown"`` (no record of the source)."""
    want: Optional[str] = None
    for suf in SUBJECT_SUFFIXES:
        if f"Egyed_{stem}{suf}" not in names:
            continue
        try:
            want = str(json.loads((d / f"Egyed_{stem}{suf}" / SOURCE_FILE).read_text(encoding="utf-8")).get("fingerprint") or "") or None
        except (OSError, ValueError, AttributeError):
            want = None
        if want:
            break
    if not want:
        want = _recorded_fingerprints(d).get(stem)
    if not want:
        return "unknown"
    try:
        if str(video.stat().st_size) != want.split(":")[0]:
            return "other"  # the size is part of the fingerprint: no need to read the file
    except OSError:
        return "unknown"
    return "match" if _fingerprint_of(video) == want else "other"


def _analysed(p: Project, test: str, session: str, animal: str, trial: int,
              cache: Optional[dict[Path, set[str]]] = None, video: Optional[Path] = None) -> str:
    """``""`` (no results yet), ``"match"``, ``"other"`` or ``"unknown"`` for this slot (and, given, this very video)."""
    d = out_dir(p, test, session)
    if cache is not None:
        if d not in cache:
            cache[d] = _subject_dirs(d)
        names = cache[d]
    else:
        names = _subject_dirs(d)
    stem = staged_stem(animal, trial)
    # exact names: "Egyed_A1_" as a prefix would also match trial 2's "Egyed_A1_p2_eredmenyek"
    if not any(f"Egyed_{stem}{suf}" in names for suf in SUBJECT_SUFFIXES):
        return ""
    return source_state(d, stem, video, names) if video is not None else "match"


HOW_NAMES = {"animal": "állat", "test": "teszt", "session": "alkalom"}


def _how_text(how: str, fields: dict[str, str]) -> str:
    """``how`` says how the whole item was identified; per-field sources (when they differ) are listed by field."""
    if fields and len(set(fields.values())) > 1:
        return ", ".join(f"{HOW_NAMES[k]}: {v}" for k, v in fields.items() if k in HOW_NAMES)
    return how


def _file_date(path: Path) -> Optional[dt.date]:
    try:
        st = path.stat()
        return dt.date.fromtimestamp(getattr(st, "st_birthtime", None) or st.st_mtime)
    except (OSError, ValueError, OverflowError):
        return None


def _describe(p: Project, path: Path, state: dict[str, Any], source: str,
             animal_rows: Optional[dict[str, dict[str, str]]] = None,
             _dirs: Optional[dict[Path, set[str]]] = None, template: str = "") -> dict[str, Any]:
    item: dict[str, Any] = {"path": str(path), "name": path.name, "source": source, "size_mb": round(path.stat().st_size / 1e6, 1),
                            "animal": "", "test": "", "session": "", "trial": 1, "how": "", "warning": ""}
    meta: dict[str, Any] = {}
    how_fields: dict[str, str] = {}
    parsed = parse_filename(path.name)
    if parsed is not None:
        meta = {"animal": parsed.animal, "test": parsed.test, "session": parsed.time, "trial": parsed.trial, "code": parsed.round}
        item["how"] = "fájlnév"
    else:
        ident = state["identified"]
        # an imported video is remembered by its resolved path, the scan finds it by the folder's own spelling
        meta = dict(ident.get(str(path)) or (ident.get(str(path.resolve())) if ident else None) or {})
        if meta:
            item["how"] = str(meta.get("how") or "QR-kártya")
            how_fields = dict(meta.get("how_fields") or {})
    suggested = any(str(v).startswith("javaslat") for v in how_fields.values())  # e.g. migrated older matches
    if not meta.get("animal") and parsed is None:
        ids = [r.get("Egyed_ID", "") for r in (animal_rows or {}).values()]
        sug = identify.suggest(p, path.name, ids, template=template, folder=f"{path.parent.name} {path.parent.parent.name}",
                               file_date=_file_date(path))
        if sug.get("animal"):
            suggested = True
            meta["animal"] = sug["animal"]
            if sug.get("trial"):
                meta["trial"] = sug["trial"]
            how_fields["animal"] = f"javaslat ({sug['from'].get('animal', 'fájlnév')})"
            for k in ("test", "session"):
                if not meta.get(k) and sug.get(k):
                    meta[k] = sug[k]
                    how_fields[k] = f"javaslat ({sug['from'].get(k, 'fájlnév')})"
            item["how"] = "javaslat (fájlnév)"
        elif sug["ambiguous"].get("animal"):
            item["warning"] = "több állat is illeszkedik a fájlnévhez: " + ", ".join(sug["ambiguous"]["animal"])
    if how_fields:
        item["how"] = _how_text(item["how"], how_fields)
        item["how_fields"] = how_fields
    item.update({k: meta.get(k, item[k]) for k in ("animal", "test", "session", "trial")})
    missing = [HOW_NAMES[k] for k in ("animal", "test", "session") if not item[k]]
    if missing and suggested:  # the animal fits, the rest the user must say when confirming
        item.update({"status": "javasolt", "suggested": True,
                     "warning": item["warning"] or "javasolt azonosítás, hiányzik: " + ", ".join(missing)})
        return item
    if missing:
        item["status"] = "ismeretlen"
        item["warning"] = item["warning"] or ("hiányzik: " + ", ".join(missing) if len(missing) < 3 else "")
        return item
    if suggested:
        item["suggested"] = True
        item["warning"] = item["warning"] or "javasolt azonosítás: erősítsd meg, mielőtt elemzed"
    code = meta.get("code", "")
    if code and code.upper() != p.code.upper():
        item["warning"] = item["warning"] or f"másik projekt ({code})"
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
    if suggested:
        item["status"] = "javasolt"
        return item
    found = _analysed(p, item["test"], item["session"], item["animal"], int(item["trial"]), _dirs, path)
    item["status"] = {"": "új", "match": "elemezve", "other": "eltérő forrás", "unknown": "forrás ismeretlen"}[found]
    if found == "other":
        item["warning"] = item["warning"] or "az eredmény másik videóból készült"
    elif found == "unknown":
        item["warning"] = item["warning"] or "nem tudni, melyik videóból készült az eredmény (importált)"
    return item


def describe(p: Project, path: Path, state: dict[str, Any], source: str,
             animal_rows: Optional[dict[str, dict[str, str]]] = None,
             _dirs: Optional[dict[Path, set[str]]] = None, template: str = "") -> dict[str, Any]:
    marked = state.get("not_animal") or []
    if str(path) in marked or str(path.resolve()) in marked:
        return {"path": str(path), "name": path.name, "source": source, "size_mb": round(path.stat().st_size / 1e6, 1),
                "animal": "", "test": "", "session": "", "trial": 1, "how": "", "status": "nem állat",
                "warning": "megjelölve: nem állat-felvétel"}
    item = _describe(p, path, state, source, animal_rows, _dirs, template)
    if item["status"] in ("új", "ismeretlen", "javasolt"):
        why = clipcheck.problem(path)
        if why:
            item["status"] = "rövid"
            item["warning"] = why
    return item


def mark_not_animal(p: Project, paths: list[str], on: bool = True) -> int:
    """Mark (or unmark) files as not being a recording of an animal; they stay on disk but leave the analysis."""
    data = load_state(p)
    cur = list(data["not_animal"])
    n = 0
    for path in paths:
        for key in {path, str(Path(path).resolve())}:
            if on and key not in cur:
                cur.append(key)
                n += 1
            elif not on and key in cur:
                cur.remove(key)
                n += 1
    data["not_animal"] = cur
    save_state(p, data)
    return n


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
        for f in sorted(_videos(folder), key=lambda v: natural_key(str(v))):
            key = str(f.resolve())
            if key in seen:
                continue
            seen.add(key)
            items.append(describe(p, f, state, label, animal_rows, dirs, state["templates"].get(str(folder.resolve()), "")))
    return items


CALIB_VIDEOS_DIR = Path("kalibracio") / "felvetelek"


def move_to_calibration(p: Project, paths: list[str]) -> tuple[list[str], list[str]]:
    """Move files that lie in the project's recordings folder to ``kalibracio/felvetelek`` (names kept, never overwritten).

    Returns ``(moved, rest)``: ``rest`` are the paths that are not in the project's recordings folder (they are only marked).
    """
    base = (p.folder / RECORDINGS_DIR).resolve()
    dest_dir = p.folder / CALIB_VIDEOS_DIR
    moved: list[str] = []
    rest: list[str] = []
    for path in paths:
        src = Path(path)
        try:
            inside = src.resolve().is_relative_to(base)
        except OSError:
            inside = False
        if not inside or not src.is_file():
            rest.append(path)
            continue
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src.name
        n = 2
        while dest.exists():
            dest = dest_dir / f"{src.stem}_{n}{src.suffix}"
            n += 1
        try:
            shutil.move(str(src), str(dest))
        except OSError:
            rest.append(path)
            continue
        moved.append(str(dest))
    return moved, rest


def source_issues(p: Project) -> dict[str, Any]:
    """Results whose source video is unknown (imported) or a different file: statistics and export use them anyway."""
    items = scan(p)
    unknown = [i for i in items if i["status"] == "forrás ismeretlen"]
    other = [i for i in items if i["status"] == "eltérő forrás"]
    return {"unknown": len(unknown), "other": len(other), "examples": [i["name"] for i in (other + unknown)[:5]]}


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
    if card.get("how_fields"):
        entry["how_fields"] = dict(card["how_fields"])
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


# One place that sorts the scanned videos into mutually exclusive groups, so the
# main menu, the progress matrix and the analysis page always add up.
_STATUS_GROUP = {
    "elemezve": "analysed",
    "új": "to_analyse",
    "ismeretlen": "unidentified",
    "javasolt": "suggested",
    "forrás ismeretlen": "source_unknown",
    "eltérő forrás": "source_other",
    "rövid": "short",
    "nem állat": "not_animal",
}
STATUS_GROUPS = ("analysed", "to_analyse", "unidentified", "suggested",
                 "source_unknown", "source_other", "short", "other", "not_animal")


def status_counts(items: list[dict]) -> dict[str, int]:
    """Count videos per group. ``total`` leaves out the non-animal files, and the
    groups other than ``not_animal`` add up to it."""
    out = {g: 0 for g in STATUS_GROUPS}
    for it in items:
        out[_STATUS_GROUP.get(str(it.get("status") or ""), "other")] += 1
    out["total"] = len(items) - out["not_animal"]
    return out
