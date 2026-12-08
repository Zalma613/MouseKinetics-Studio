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
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .animals import BASE_COLUMNS, read_animals, write_animals
from .naming import clean_part

PROJECT_FILE = "mousekinetics_project.json"
ANIMALS_FILE = "allatok.csv"
LADDER_MODEL_FILE = "letramodell.json"
CALIB_DIR = "kalibracio"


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

    @property
    def folder(self) -> Path:
        return Path(self.root)

    def session(self, key: str) -> Session | None:
        k = clean_part(key).lower()
        return next((s for s in self.sessions if s.key.lower() == k), None)

    def to_json(self) -> dict[str, Any]:
        return {"name": self.name, "code": self.code, "tests": list(self.tests),
                "sessions": [asdict(s) | {"key": s.key} for s in self.sessions]}

    def save(self) -> None:
        data = {"name": self.name, "code": self.code, "tests": self.tests, "sessions": [asdict(s) for s in self.sessions]}
        if self.ladder:
            data["ladder"] = self.ladder
        (self.folder / PROJECT_FILE).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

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
                   sessions=sessions, ladder=dict(data.get("ladder") or {}), root=str(folder))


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


def update_settings(proj: Project, name: str, code: str, tests: list[str], sessions: list[Any]) -> Project:
    sess = normalise_sessions(sessions)
    proj.name, proj.code, proj.tests = _check_settings(name, code, tests, sess)
    proj.sessions = sess
    proj.save()
    return proj
