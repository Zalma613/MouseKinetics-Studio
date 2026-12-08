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
from .core.project import ANIMALS_FILE, Project, create_project, open_project
from .modules.prep.aruco_sheet import DICTIONARIES, PRESETS, aruco_sheet_pdf, marker_svg
from .modules.prep.qr_cards import Card, card_svg, id_cards_pdf

STATIC_DIR = Path(__file__).resolve().parent / "static"

app = FastAPI(title="MouseKinetics Studio", version=__version__)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

_LOCK = threading.Lock()
_STATE: dict[str, Any] = {"project": None}
_DEVICE: dict[str, str] = {}


def _project() -> Project:
    with _LOCK:
        p = _STATE["project"]
    if p is None:
        raise HTTPException(status_code=409, detail="nincs megnyitott projekt")
    return p


def _project_json(p: Project) -> dict[str, Any]:
    cols, rows = p.animals()
    return {"name": p.name, "round_code": p.round_code, "tests": p.tests, "timepoints": p.timepoints,
            "folder": str(p.folder), "animal_columns": cols, "animals": rows, "included": len(included(rows))}


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
def health() -> dict[str, Any]:
    if not _DEVICE:
        _DEVICE.update(detect_device())
    return {"status": "ok", "version": __version__, "device": _DEVICE, "aruco_dictionaries": list(DICTIONARIES),
            "aruco_presets": PRESETS}


# ------------------------------------------------------------------------------------- project
class OpenReq(BaseModel):
    folder: str


class CreateReq(BaseModel):
    folder: str
    name: str = Field(min_length=1, max_length=120)
    round_code: str = "K1"
    tests: list[str] = Field(default_factory=lambda: ["letra", "hotpad"])
    timepoints: list[str] = Field(default_factory=lambda: ["t0", "t1"])


@app.post("/api/project/open")
def project_open(req: OpenReq) -> dict[str, Any]:
    try:
        p = open_project(Path(req.folder))
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    with _LOCK:
        _STATE["project"] = p
    return _project_json(p)


@app.post("/api/project/create")
def project_create(req: CreateReq) -> dict[str, Any]:
    tests = [clean_part(t) for t in req.tests if clean_part(t)]
    times = [clean_part(t) for t in req.timepoints if clean_part(t)]
    if not tests or not times or not clean_part(req.round_code):
        raise HTTPException(status_code=400, detail="kell legalább egy teszt, egy időpont és egy körkód")
    try:
        p = create_project(Path(req.folder), req.name.strip(), clean_part(req.round_code), tests, times)
    except (FileExistsError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    with _LOCK:
        _STATE["project"] = p
    return _project_json(p)


@app.get("/api/project")
def project_get() -> dict[str, Any]:
    return _project_json(_project())


class AnimalsReq(BaseModel):
    csv_text: str


@app.put("/api/project/animals")
def animals_put(req: AnimalsReq) -> dict[str, Any]:
    p = _project()
    try:
        cols, rows = parse_animals(req.csv_text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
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
                    headers={"Content-Disposition": 'attachment; filename="allatok.csv"'})


# --------------------------------------------------------------------------------- preparation
class CardsReq(BaseModel):
    test: str
    timepoint: str
    date: str = ""
    animals: Optional[list[str]] = None  # None = every included animal
    copies: int = Field(default=1, ge=1, le=5)


@app.post("/api/prep/idcards.pdf")
def prep_idcards(req: CardsReq) -> Response:
    p = _project()
    _, rows = p.animals()
    rows = included(rows)
    if req.animals is not None:
        wanted = {a.strip().upper() for a in req.animals}
        rows = [r for r in rows if r["Egyed_ID"].upper() in wanted]
    date = req.date or dt.date.today().isoformat()
    cards = [Card(animal=r["Egyed_ID"], group=r.get("Csoport", ""), test=clean_part(req.test), time=clean_part(req.timepoint),
                  round=p.round_code, date=date) for r in rows for _ in range(req.copies)]
    try:
        pdf = id_cards_pdf(cards, title=f"ID-kártyák · {p.name}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    fname = f"id_kartyak_{p.round_code}_{clean_part(req.test)}_{clean_part(req.timepoint)}.pdf"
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
        raise HTTPException(status_code=400, detail="adj meg presetet vagy marker-ID-ket")
    try:
        pdf = aruco_sheet_pdf(ids, req.dictionary, req.size_mm, req.quiet_mm, title=title)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="aruco_{req.preset or "egyedi"}_{req.size_mm:g}mm.pdf"'})


class NameReq(BaseModel):
    test: str
    timepoint: str
    animal: str
    trial: int = Field(default=1, ge=1, le=99)
    ext: str = "MOV"


@app.post("/api/prep/filename")
def prep_filename(req: NameReq) -> dict[str, Any]:
    p = _project()
    try:
        name = RecordingName(p.round_code, req.test, req.timepoint, req.animal, req.trial, req.ext).filename()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"filename": name, "parsed": parse_filename(name).__dict__}


@app.get("/api/prep/card-preview.svg")
def prep_card_preview(animal: str = "A1", group: str = "", test: str = "", timepoint: str = "", date: str = "") -> Response:
    p = _STATE.get("project")
    rnd = p.round_code if p else ""
    svg = card_svg(Card(animal=animal[:24] or "A1", group=group[:40], test=clean_part(test), time=clean_part(timepoint),
                        round=rnd, date=date[:20] or dt.date.today().isoformat()))
    return Response(content=svg, media_type="image/svg+xml")


@app.get("/api/prep/aruco-preview.svg")
def prep_aruco_preview(marker_id: int = 0, dictionary: str = "DICT_4X4_50") -> Response:
    if dictionary not in DICTIONARIES:
        raise HTTPException(status_code=400, detail="ismeretlen szótár")
    try:
        svg = marker_svg(dictionary, marker_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(content=svg, media_type="image/svg+xml")
