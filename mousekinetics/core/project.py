"""A project is one experiment: a folder with ``mousekinetics_project.json`` and ``allatok.csv``.

The folder is on the user's own disk and never inside the program's repository.

Settings
- ``code``: short project identifier, first part of every file name and ID card (e.g. ``EXP3``)
- ``tests``: tests recorded in the project (e.g. ``letra``, ``hotpad``)
- ``sessions``: measurement sessions, each with a name and a date (e.g. ``Kiindulás`` · 2027-01-12)
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from . import settings as user_settings
from .animals import BASE_COLUMNS, read_animals, write_animals
from .fsutil import atomic_write_text
from .naming import clean_part, parse_filename

log = logging.getLogger(__name__)

PROJECT_FILE = "mousekinetics_project.json"
ANIMALS_FILE = "allatok.csv"
LADDER_MODEL_FILE = "letramodell.json"
CALIB_DIR = "kalibracio"
_VIDEO_EXTS = {".mov", ".mp4", ".m4v", ".avi", ".mkv", ".mts", ".m2ts"}
_BACKUP_INFO_FILE = "_mentes.json"  # marks a backup copy of a project (core/backup.py INFO_FILE)
_SKIP_DIRS = {
    ".git", ".venv", "venv", "node_modules", "__pycache__", "Library", "Applications",
    "AppData", "Windows", "Program Files", "Program Files (x86)", "mousekinetics",
    "packaging", "build", "dist", "site-packages",
}


@dataclass
class Session:
    name: str
    date: str = ""

    @property
    def key(self) -> str:
        """Name as used in file names and on ID cards."""
        return clean_part(self.name)


def _valid_date(text: str) -> str:
    text = (text or "").strip()
    if not text:
        return ""
    try:
        return dt.date.fromisoformat(text).isoformat()
    except ValueError as exc:
        raise ValueError(f"érvénytelen dátum: {text} (ÉÉÉÉ-HH-NN)") from exc


def normalise_sessions(items: list[Any]) -> list[Session]:
    out: list[Session] = []
    seen: set[str] = set()
    for it in items or []:
        if isinstance(it, str):
            s = Session(it.strip())
        else:
            s = Session(str(it.get("name", "")).strip(), _valid_date(str(it.get("date", ""))))
        if not s.name:
            continue
        if not s.key:
            raise ValueError(f"a mérési alkalom nevében legyen betű vagy szám: {s.name}")
        if s.key.lower() in seen:
            raise ValueError(f"két mérési alkalomnak ugyanaz a neve: {s.name}")
        seen.add(s.key.lower())
        out.append(s)
    return out


@dataclass
class Project:
    name: str
    code: str = "EXP1"
    tests: list[str] = field(default_factory=lambda: ["letra", "hotpad"])
    sessions: list[Session] = field(default_factory=list)
    ladder: dict[str, Any] = field(default_factory=dict)  # calibration setup: dictionary, marker size, marker positions
    root: str = ""
    quick: bool = False  # a quick analysis of a single video: no project was created, so it is not offered or backed up

    @property
    def folder(self) -> Path:
        return Path(self.root)

    def session(self, key: str) -> Session | None:
        k = clean_part(key).lower()
        return next((s for s in self.sessions if s.key.lower() == k), None)

    def to_json(self) -> dict[str, Any]:
        return {"name": self.name, "code": self.code, "tests": list(self.tests), "quick": self.quick,
                "sessions": [asdict(s) | {"key": s.key} for s in self.sessions]}

    def save(self) -> None:
        data = {"name": self.name, "code": self.code, "tests": self.tests, "sessions": [asdict(s) for s in self.sessions]}
        if self.ladder:
            data["ladder"] = self.ladder
        if self.quick:
            data["quick"] = True
        atomic_write_text(self.folder / PROJECT_FILE, json.dumps(data, ensure_ascii=False, indent=2))

    def animals(self) -> tuple[list[str], list[dict[str, str]]]:
        p = self.folder / ANIMALS_FILE
        if not p.is_file():
            return list(BASE_COLUMNS), []
        return read_animals(p)


def _check_settings(name: str, code: str, tests: list[str], sessions: list[Session]) -> tuple[str, str, list[str]]:
    name = (name or "").strip()
    code = clean_part(code)
    tests = list(dict.fromkeys(clean_part(t) for t in tests if clean_part(t)))
    if not name:
        raise ValueError("add meg a projekt nevét")
    if not code:
        raise ValueError("add meg a projektazonosítót (betűk, számok)")
    if not tests:
        raise ValueError("válassz legalább egy tesztet")
    if not sessions:
        raise ValueError("adj meg legalább egy mérési alkalmat")
    return name, code, tests


def open_project(folder: Path) -> Project:
    folder = Path(folder).expanduser().resolve()
    if not folder.is_dir():
        raise FileNotFoundError(f"nincs ilyen mappa: {folder}")
    pf = folder / PROJECT_FILE
    if not pf.is_file():
        raise FileNotFoundError("ebben a mappában nincs MouseKinetics projekt – hozz létre újat")
    data = json.loads(pf.read_text(encoding="utf-8"))
    code = data.get("code") or data.get("round_code") or "EXP1"  # older files
    sessions = normalise_sessions(data.get("sessions") or data.get("timepoints") or [])
    return Project(name=data.get("name", folder.name), code=code, tests=list(data.get("tests") or []),
                   sessions=sessions, ladder=dict(data.get("ladder") or {}), root=str(folder),
                   quick=bool(data.get("quick")))


def create_project(folder: Path, name: str, code: str = "EXP1", tests: list[str] | None = None,
                   sessions: list[Any] | None = None) -> Project:
    folder = Path(folder).expanduser().resolve()
    if (folder / PROJECT_FILE).exists():
        raise FileExistsError("ebben a mappában már van projekt – nyisd meg")
    sess = normalise_sessions(sessions if sessions is not None else [{"name": "1. mérés", "date": dt.date.today().isoformat()}])
    name, code, tests_ = _check_settings(name, code, ["letra", "hotpad"] if tests is None else tests, sess)
    folder.mkdir(parents=True, exist_ok=True)
    proj = Project(name=name, code=code, tests=tests_, sessions=sess, root=str(folder))
    proj.save()
    if not (folder / ANIMALS_FILE).exists():
        write_animals(folder / ANIMALS_FILE, list(BASE_COLUMNS), [])
    return proj


QUICK_SESSION = "Gyors"


def quick_root() -> Path:
    """Where the folders of quick analyses are made (``MKS_QUICK_DIR`` overrides it, for the tests)."""
    env = os.environ.get("MKS_QUICK_DIR")
    return Path(env).expanduser() if env else Path.home() / "MouseKinetics" / "Gyors elemzések"


def create_quick_project(root: Path | None = None) -> Project:
    """A project made silently for one video: one session, no animals yet, marked ``quick``."""
    base = Path(root) if root is not None else quick_root()
    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    folder, n = base / stamp, 2
    while folder.exists():
        folder = base / f"{stamp}_{n}"
        n += 1
    proj = create_project(folder, "Gyors elemzés", "GYORS", ["letra", "hotpad"],
                          [{"name": QUICK_SESSION, "date": dt.date.today().isoformat()}])
    proj.quick = True
    proj.save()
    return proj


def is_quick_folder(folder: Path) -> bool:
    try:
        return bool(json.loads((Path(folder) / PROJECT_FILE).read_text(encoding="utf-8")).get("quick"))
    except (OSError, ValueError, AttributeError):
        return False


def promote_quick(proj: Project, name: str, code: str) -> Project:
    """Keep a quick analysis as a regular project."""
    proj.quick = False
    return update_settings(proj, name, code, list(proj.tests), [asdict(s) for s in proj.sessions])


def update_settings(proj: Project, name: str, code: str, tests: list[str], sessions: list[Any]) -> Project:
    sess = normalise_sessions(sessions)
    proj.name, proj.code, proj.tests = _check_settings(name, code, tests, sess)
    proj.sessions = sess
    proj.save()
    return proj


def _is_code_repo(folder: Path) -> bool:
    try:
        return (folder / "pyproject.toml").is_file() or (folder / "mousekinetics" / "__init__.py").is_file()
    except OSError:  # unreadable folder (e.g. macOS privacy-protected): not a code repo, and skipped by the caller
        return False


def _count_animals(csv_path: Path) -> int:
    try:
        lines = [ln for ln in csv_path.read_text(encoding="utf-8-sig").splitlines() if ln.strip()]
        return max(0, len(lines) - 1)
    except OSError:
        return 0


def _count_videos(folder: Path) -> int:
    """Videos in the project folder and below ``felvetelek/`` (which keeps them per test and session)."""
    total = 0
    for _root, dirs, files in os.walk(folder / "felvetelek"):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        total += sum(1 for f in files if not f.startswith("._") and Path(f).suffix.lower() in _VIDEO_EXTS)
    try:
        total += sum(1 for p in folder.iterdir()
                     if p.is_file() and not p.name.startswith("._") and p.suffix.lower() in _VIDEO_EXTS)
    except OSError:
        log.debug("could not list %s to count its videos", folder.name, exc_info=True)
    return total


def recent_projects(limit: int = 8) -> list[Path]:
    raw = user_settings.load().get("recent_projects") or []
    out: list[Path] = []
    seen: set[str] = set()
    for item in raw:
        try:
            p = Path(str(item)).expanduser().resolve()
        except OSError:
            continue
        key = str(p)
        if key in seen or not p.is_dir():
            continue
        seen.add(key)
        out.append(p)
        if len(out) >= limit:
            break
    return out


def remember_project(folder: Path, limit: int = 8) -> None:
    try:
        target = str(Path(folder).expanduser().resolve())
        cur = [str(p) for p in recent_projects(limit)]
        nxt = [target] + [p for p in cur if p != target]
        user_settings.save({"recent_projects": nxt[:limit]})
    except OSError:
        pass


def detect_project_folder(folder: Path) -> Optional[dict[str, Any]]:
    """Return metadata if ``folder`` is a MouseKinetics project or contains recognisable studio files."""
    try:
        folder = Path(folder).expanduser().resolve()
        if not folder.is_dir() or _is_code_repo(folder):
            return None
    except OSError:
        return None

    pf = folder / PROJECT_FILE
    animals_n = _count_animals(folder / ANIMALS_FILE) if (folder / ANIMALS_FILE).is_file() else 0
    videos_n = _count_videos(folder)
    if pf.is_file():
        try:
            data = json.loads(pf.read_text(encoding="utf-8"))
            mtime = int(pf.stat().st_mtime)
        except (OSError, ValueError):
            return None
        if data.get("quick"):
            return None  # a quick analysis is not a project to open
        code = str(data.get("code") or data.get("round_code") or "EXP1")
        return {
            "folder": str(folder),
            "name": str(data.get("name") or folder.name),
            "code": code,
            "kind": "project",
            "animals": animals_n,
            "videos": videos_n,
            "signals": [PROJECT_FILE],
            "mtime": mtime,
        }

    signals: list[str] = []
    for fname in (ANIMALS_FILE, "felvetelek.csv", LADDER_MODEL_FILE, "elemzes.json"):
        if (folder / fname).is_file():
            signals.append(fname)
    if (folder / "felvetelek").is_dir() and videos_n > 0:
        signals.append("felvetelek/")
    try:
        if (folder / "eredmenyek").is_dir() and any(x.is_dir() for x in (folder / "eredmenyek").iterdir()):
            signals.append("eredmenyek/")
        if any(x.is_dir() and x.name.startswith("Egyed_") and x.name.endswith("_eredmenyek") for x in folder.iterdir()):
            signals.append("Egyed_*_eredmenyek")
    except OSError:
        pass

    if not signals:
        return None
    try:
        mtime = int(folder.stat().st_mtime)
    except OSError:
        mtime = 0
    return {
        "folder": str(folder),
        "name": folder.name,
        "code": clean_part(folder.name)[:10].upper() or "EXP1",
        "kind": "candidate",
        "animals": animals_n,
        "videos": videos_n,
        "signals": signals,
        "mtime": mtime,
    }


_SYSTEM_TOPS = {"tmp", "private", "var", "Volumes", "System", "Library", "usr", "etc", "bin", "sbin", "opt", "proc", "sys", "dev"}


def _is_system_path(path: Path, home: Path) -> bool:
    """The file-system root and system/temporary folders are never searched for projects (unless the home folder is inside one)."""
    try:
        path.relative_to(home.resolve())
        return False
    except (ValueError, OSError):
        pass
    parts = path.parts
    return len(parts) <= 1 or parts[1] in _SYSTEM_TOPS


def _default_scan_roots() -> list[Path]:
    home = Path.home()
    candidates = [
        home / "Dokumentumok",
        home / "Documents",
        home / "Asztal",
        home / "Desktop",
        home / "Downloads",
        home / "Letöltések",
        home / "MouseKinetics",
    ]
    out: list[Path] = []
    seen: set[str] = set()
    for c in candidates:
        try:
            r = c.expanduser().resolve()
        except OSError:
            continue
        k = str(r)
        if k not in seen and r.is_dir() and not _is_system_path(r, home):
            seen.add(k)
            out.append(r)
    return out


def discover_projects(
    roots: Optional[list[Path]] = None,
    max_depth: int = 3,
    time_budget_s: float = 1.2,
    limit: int = 12,
) -> list[dict[str, Any]]:
    """Suggest recent projects first, then shallow-scan user folders for existing or recognisable projects."""
    found: dict[str, dict[str, Any]] = {}
    recent_order: list[str] = []

    for rp in recent_projects():
        info = detect_project_folder(rp)
        if info is not None:
            info["source"] = "recent"
            found[info["folder"]] = info
            recent_order.append(info["folder"])

    scan_roots = _default_scan_roots() if roots is None else [Path(r).expanduser().resolve() for r in roots if Path(r).is_dir()]
    deadline = time.monotonic() + time_budget_s
    queue: deque[tuple[Path, int]] = deque((r, 0) for r in scan_roots)
    visited: set[str] = set()

    while queue and time.monotonic() < deadline and len(found) < limit * 2:
        cur, depth = queue.popleft()
        key = str(cur)
        if key in visited:
            continue
        visited.add(key)
        if cur.name.startswith(".") or cur.name in _SKIP_DIRS or _is_code_repo(cur):
            continue
        try:
            if (cur / _BACKUP_INFO_FILE).is_file():
                continue  # a backup copy (backup.INFO_FILE): opening it would make the backup the working project
            if is_quick_folder(cur):
                continue

            if key not in found:
                info = detect_project_folder(cur)
                if info is not None:
                    info["source"] = "discovered"
                    found[key] = info
                    continue  # projects are not nested inside projects
        except OSError:
            continue  # an unreadable folder is left out of the scan, never an error

        if depth >= max_depth:
            continue
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    if entry.name.startswith(".") or entry.name in _SKIP_DIRS:
                        continue
                    queue.append((Path(entry.path), depth + 1))
        except OSError:
            continue

    rec_rank = {p: idx for idx, p in enumerate(recent_order)}
    items = list(found.values())
    items.sort(
        key=lambda it: (
            0 if it["source"] == "recent" else 1,
            rec_rank.get(it["folder"], 999) if it["source"] == "recent" else (0 if it["kind"] == "project" else 1),
            -int(it.get("mtime") or 0),
        )
    )
    return items[:limit]


def init_existing_project(folder: Path) -> Project:
    """Create ``mousekinetics_project.json`` inside a recognised folder without disturbing existing files."""
    folder = Path(folder).expanduser().resolve()
    if (folder / PROJECT_FILE).is_file():
        return open_project(folder)

    tests_found: list[str] = []
    sessions_found: list[str] = []
    res_dir = folder / "eredmenyek"
    if res_dir.is_dir():
        for td in sorted(res_dir.iterdir()):
            if td.is_dir() and clean_part(td.name):
                tkey = clean_part(td.name)
                if tkey not in tests_found:
                    tests_found.append(tkey)
                for sd in sorted(td.iterdir()):
                    if sd.is_dir() and clean_part(sd.name) and sd.name not in sessions_found:
                        sessions_found.append(sd.name)

    rec_dir = folder / "felvetelek"
    if rec_dir.is_dir():
        for f in sorted(rec_dir.rglob("*")):
            if f.is_file() and f.suffix.lower() in _VIDEO_EXTS:
                parsed = parse_filename(f.name)
                if parsed:
                    if parsed.test and parsed.test not in tests_found:
                        tests_found.append(parsed.test)
                    if parsed.time and parsed.time not in sessions_found:
                        sessions_found.append(parsed.time)

    tests = tests_found or ["letra", "hotpad"]
    sessions = [{"name": s, "date": ""} for s in sessions_found] or [{"name": "1. mérés", "date": dt.date.today().isoformat()}]
    code = clean_part(folder.name)[:10].upper() or "EXP1"
    return create_project(folder, folder.name, code, tests, sessions)
