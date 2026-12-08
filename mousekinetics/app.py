"""MouseKinetics Studio – local FastAPI backend. Listens on 127.0.0.1 only."""

from __future__ import annotations

import datetime as dt
import io
import threading
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .core.animals import TEMPLATE_COLUMNS, included, parse_animals, template_rows, write_animals
from .core.device import detect_device
from .core.naming import RecordingName, clean_part, parse_filename
from .core.project import ANIMALS_FILE, Project, create_project, open_project, update_settings
from .modules.prep.aruco_sheet import DICTIONARIES, PRESETS, aruco_sheet_pdf, marker_svg
from .modules.prep.qr_cards import Card, card_svg, id_cards_pdf

PKG_DIR = Path(__file__).resolve().parent
STATIC_DIR = PKG_DIR / "static"
BRAND_DIR = PKG_DIR / "assets" / "logo"

app = FastAPI(title="MouseKinetics Studio", version=__version__)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/brand", StaticFiles(directory=str(BRAND_DIR)), name="brand")

_LOCK = threading.Lock()
_STATE: dict[str, Any] = {"project": None}
_DEVICE: dict[str, str] = {}


def _project() -> Project:
    with _LOCK:
        p = _STATE["project"]
    if p is None:
        raise HTTPException(status_code=409, detail="Nincs megnyitott projekt")
    return p


def _project_json(p: Project) -> dict[str, Any]:
    cols, rows = p.animals()
    return {**p.to_json(), "folder": str(p.folder), "animal_columns": cols, "animals": rows, "included": len(included(rows))}


def _bad(exc: Exception) -> HTTPException:
    msg = str(exc)
    return HTTPException(status_code=400, detail=msg[:1].upper() + msg[1:])


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/favicon.ico")
def favicon() -> FileResponse:
    return FileResponse(STATIC_DIR / "favicon.ico")


@app.get("/api/health")
def health() -> dict[str, Any]:
    if not _DEVICE:
        _DEVICE.update(detect_device())
    return {"status": "ok", "version": __version__, "device": _DEVICE, "aruco_dictionaries": list(DICTIONARIES),
            "aruco_presets": PRESETS, "today": dt.date.today().isoformat()}


# ------------------------------------------------------------------------------------- project
class SessionIn(BaseModel):
    name: str = ""
    date: str = ""


class OpenReq(BaseModel):
    folder: str


class SettingsReq(BaseModel):
    name: str = Field(default="", max_length=120)
    code: str = Field(default="", max_length=24)
    tests: list[str] = Field(default_factory=list)
    sessions: list[SessionIn] = Field(default_factory=list)


class CreateReq(SettingsReq):
    folder: str


@app.post("/api/project/open")
def project_open(req: OpenReq) -> dict[str, Any]:
    try:
        p = open_project(Path(req.folder))
    except (FileNotFoundError, ValueError) as exc:
        raise _bad(exc) from exc
    with _LOCK:
        _STATE["project"] = p
    return _project_json(p)


@app.post("/api/project/create")
def project_create(req: CreateReq) -> dict[str, Any]:
    if not req.folder.strip():
        raise HTTPException(status_code=400, detail="Add meg a mappát")
    try:
        p = create_project(Path(req.folder.strip()), req.name, req.code, req.tests, [s.model_dump() for s in req.sessions])
    except (FileExistsError, OSError, ValueError) as exc:
        raise _bad(exc) from exc
    with _LOCK:
        _STATE["project"] = p
    return _project_json(p)


@app.get("/api/project")
def project_get() -> dict[str, Any]:
    return _project_json(_project())


@app.put("/api/project/settings")
def project_settings(req: SettingsReq) -> dict[str, Any]:
    p = _project()
    try:
        update_settings(p, req.name, req.code, req.tests, [s.model_dump() for s in req.sessions])
    except ValueError as exc:
        raise _bad(exc) from exc
    return _project_json(p)


class AnimalsReq(BaseModel):
    csv_text: str


@app.put("/api/project/animals")
def animals_put(req: AnimalsReq) -> dict[str, Any]:
    p = _project()
    try:
        cols, rows = parse_animals(req.csv_text)
    except ValueError as exc:
        raise _bad(exc) from exc
    write_animals(p.folder / ANIMALS_FILE, cols, rows)
    return _project_json(p)


@app.get("/api/templates/animals.csv")
def animals_template(groups: int = 2, per_group: int = 5) -> Response:
    groups = max(1, min(groups, 26))
    per_group = max(1, min(per_group, 200))
    buf = io.StringIO()
    buf.write(";".join(TEMPLATE_COLUMNS) + "\n")
    for r in template_rows(groups, per_group):
        buf.write(";".join(r[c] for c in TEMPLATE_COLUMNS) + "\n")
    return Response(content=("﻿" + buf.getvalue()).encode("utf-8"), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="allatok_minta.csv"'})


# --------------------------------------------------------------------------------- preparation
def _session_or_400(p: Project, key: str):
    s = p.session(key)
    if s is None:
        raise HTTPException(status_code=400, detail=f"Nincs ilyen mérési alkalom: {key}")
    return s


class CardsReq(BaseModel):
    test: str
    session: str
    animals: Optional[list[str]] = None  # None = every included animal
    copies: int = Field(default=1, ge=1, le=5)


@app.post("/api/prep/idcards.pdf")
def prep_idcards(req: CardsReq) -> Response:
    p = _project()
    s = _session_or_400(p, req.session)
    _, rows = p.animals()
    rows = included(rows)
    if req.animals is not None:
        wanted = {a.strip().upper() for a in req.animals}
        rows = [r for r in rows if r["Egyed_ID"].upper() in wanted]
    date = s.date or dt.date.today().isoformat()
    cards = [Card(animal=r["Egyed_ID"], group=r.get("Csoport", ""), test=clean_part(req.test), time=s.key,
                  round=p.code, date=date, time_label=s.name) for r in rows for _ in range(req.copies)]
    try:
        pdf = id_cards_pdf(cards, title=f"ID-kártyák · {p.name}")
    except ValueError as exc:
        raise _bad(exc) from exc
    fname = f"id_kartyak_{p.code}_{clean_part(req.test)}_{s.key}.pdf"
    return Response(content=pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{fname}"'})


class ArucoReq(BaseModel):
    preset: Optional[str] = None
    ids: Optional[list[int]] = None
    dictionary: str = "DICT_4X4_50"
    size_mm: float = 25.0
    quiet_mm: float = 5.0


@app.post("/api/prep/aruco.pdf")
def prep_aruco(req: ArucoReq) -> Response:
    if req.ids:
        ids, title = req.ids, "ArUco markerek"
    elif req.preset in PRESETS:
        ids, title = PRESETS[req.preset]["ids"], f"ArUco markerek – {PRESETS[req.preset]['label']}"
    else:
        raise HTTPException(status_code=400, detail="Válassz készletet, vagy adj meg azonosítókat")
    try:
        pdf = aruco_sheet_pdf(ids, req.dictionary, req.size_mm, req.quiet_mm, title=title)
    except ValueError as exc:
        raise _bad(exc) from exc
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="aruco_{req.preset or "egyedi"}_{req.size_mm:g}mm.pdf"'})


class NameReq(BaseModel):
    test: str
    session: str
    animal: str
    trial: int = Field(default=1, ge=1, le=99)
    ext: str = "MOV"


@app.post("/api/prep/filename")
def prep_filename(req: NameReq) -> dict[str, Any]:
    p = _project()
    s = _session_or_400(p, req.session)
    try:
        name = RecordingName(p.code, req.test, s.key, req.animal, req.trial, req.ext).filename()
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"filename": name, "parsed": parse_filename(name).__dict__}


@app.get("/api/prep/card-preview.svg")
def prep_card_preview(animal: str = "A1", group: str = "", test: str = "", session: str = "") -> Response:
    p = _STATE.get("project")
    code = p.code if p else "EXP1"
    s = p.session(session) if (p and session) else None
    date = s.date if (s and s.date) else dt.date.today().isoformat()
    svg = card_svg(Card(animal=animal[:24] or "A1", group=group[:40], test=clean_part(test),
                        time=s.key if s else clean_part(session), round=code, date=date,
                        time_label=s.name if s else session))
    return Response(content=svg, media_type="image/svg+xml")


@app.get("/api/prep/aruco-preview.svg")
def prep_aruco_preview(marker_id: int = 0, dictionary: str = "DICT_4X4_50") -> Response:
    if dictionary not in DICTIONARIES:
        raise HTTPException(status_code=400, detail="Ismeretlen szótár")
    try:
        svg = marker_svg(dictionary, marker_id)
    except ValueError as exc:
        raise _bad(exc) from exc
    return Response(content=svg, media_type="image/svg+xml")
