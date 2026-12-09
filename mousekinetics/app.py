"""MouseKinetics Studio – local FastAPI backend. Listens on 127.0.0.1 only."""

from __future__ import annotations

import asyncio
import datetime as dt
import io
import json
import os
import threading
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .core import audit, dialogs
from .core import backup as bk
from .core import settings as ana_settings
from .core.animals import (
    BASE_COLUMNS,
    TEMPLATE_COLUMNS,
    active_on,
    included,
    parse_animals,
    template_rows,
    write_animals,
)
from .core.animals import status as animal_status
from .core.animals import status_text as animal_status_text
from .core.device import detect_device
from .core.naming import RecordingName, clean_part, parse_filename
from .core.project import (
    ANIMALS_FILE,
    CALIB_DIR,
    LADDER_MODEL_FILE,
    Project,
    create_project,
    open_project,
    update_settings,
)
from .modules.analysis import calib_link
from .modules.analysis import engine as ana_engine
from .modules.analysis import inventory as ana_inv
from .modules.analysis import jobs as ana_jobs
from .modules.calib import calibrate as calib
from .modules.export import export as ex_mod
from .modules.journal import journal as jr
from .modules.prep.aruco_sheet import DICTIONARIES, PRESETS, aruco_sheet_pdf, marker_svg
from .modules.prep.qr_cards import Card, card_svg, id_cards_pdf
from .modules.record import recorder as rec
from .modules.review import pose as pose_mod
from .modules.review import pose_ai, pose_train, review
from .modules.stats import stats as st_mod

PKG_DIR = Path(__file__).resolve().parent
STATIC_DIR = PKG_DIR / "static"
BRAND_DIR = PKG_DIR / "assets" / "logo"

app = FastAPI(title="MouseKinetics Studio", version=__version__)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/brand", StaticFiles(directory=str(BRAND_DIR)), name="brand")

_LOCK = threading.Lock()
_STATE: dict[str, Any] = {"project": None}
_DEVICE: dict[str, str] = {}


def _current_project() -> Optional[Project]:
    with _LOCK:
        return _STATE["project"]


_BACKUP = bk.BackupService(_current_project, busy=lambda: _JOBS.busy())


def _start_backup() -> None:
    if not os.environ.get("MKS_BACKUP_OFF"):  # the tests switch the timer off
        _BACKUP.start()
    _BACKUP.touch()


@app.middleware("http")
async def _backup_after_changes(request: Request, call_next):
    response = await call_next(request)
    if request.method != "GET" and request.url.path.startswith("/api/") and response.status_code < 400 \
            and not request.url.path.startswith("/api/backup"):
        _BACKUP.touch()  # copied a few seconds later, once things are quiet
    return response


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
    _release_camera()  # a running camera records into the previous project's folder
    with _LOCK:
        _STATE["project"] = p
    _start_backup()
    return _project_json(p)


@app.post("/api/project/create")
def project_create(req: CreateReq) -> dict[str, Any]:
    if not req.folder.strip():
        raise HTTPException(status_code=400, detail="Add meg a mappát")
    try:
        p = create_project(Path(req.folder.strip()), req.name, req.code, req.tests, [s.model_dump() for s in req.sessions])
    except (FileExistsError, OSError, ValueError) as exc:
        raise _bad(exc) from exc
    _release_camera()  # a running camera records into the previous project's folder
    with _LOCK:
        _STATE["project"] = p
    _start_backup()
    audit.log(p.folder, "projekt", {"name": p.name, "code": p.code, "tests": list(p.tests),
                                    "sessions": [s.key for s in p.sessions], "environment": audit.environment()})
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
    old = {r["Egyed_ID"]: r for r in p.animals()[1]} if (p.folder / ANIMALS_FILE).is_file() else {}
    write_animals(p.folder / ANIMALS_FILE, cols, rows)
    for r in rows:  # life events go into the project log
        before = old.get(r["Egyed_ID"])
        key = (animal_status(r), r.get("Allapot_datum", ""), r.get("Allapot_ok", ""))
        if before is None and old:
            audit.log(p.folder, "allat", {"animal": r["Egyed_ID"], "event": "uj", "group": r.get("Csoport", ""),
                                          "date": r.get("Bevetel_datum", "")}, key=f"uj-{r['Egyed_ID']}")
        elif before is not None and key != (animal_status(before), before.get("Allapot_datum", ""), before.get("Allapot_ok", "")):
            audit.log(p.folder, "allat", {"animal": r["Egyed_ID"], "event": key[0], "date": key[1], "reason": key[2]},
                      key=f"st-{r['Egyed_ID']}")
    return _project_json(p)


class AddAnimalReq(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    group: str = ""
    joined: str = ""


@app.post("/api/project/animals/add")
def animals_add(req: AddAnimalReq) -> dict[str, Any]:
    """Add one animal (e.g. its card was shown during recording but it is not in the table yet)."""
    p = _project()
    cols, rows = p.animals() if (p.folder / ANIMALS_FILE).is_file() else (list(BASE_COLUMNS), [])
    aid = clean_part(req.id)
    if not aid:
        raise HTTPException(status_code=400, detail="Érvénytelen azonosító")
    if any(r["Egyed_ID"].upper() == aid.upper() for r in rows):
        raise HTTPException(status_code=409, detail=f"{aid} már szerepel az állattáblában")
    row = {c: "" for c in cols}
    row.update({"Egyed_ID": aid, "Csoport": req.group.strip(), "Bevon": "igen",
                "Bevetel_datum": req.joined or dt.date.today().isoformat()})
    cols = list(dict.fromkeys(list(cols) + ["Csoport", "Bevon", "Bevetel_datum"]))
    write_animals(p.folder / ANIMALS_FILE, cols, rows + [row])
    audit.log(p.folder, "allat", {"animal": aid, "event": "uj", "group": row["Csoport"], "date": row["Bevetel_datum"]})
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
    if req.animals is None:  # the whole set: only animals that are in the experiment on the session's day
        rows = [r for r in rows if active_on(r, date)]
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
        ids, title = req.ids, "ArUco markers"
    elif req.preset in PRESETS:
        ids, title = PRESETS[req.preset]["ids"], f"ArUco markers – {PRESETS[req.preset]['pdf_label']}"
    else:
        raise HTTPException(status_code=400, detail="Válassz készletet, vagy adj meg azonosítókat")
    try:
        pdf = aruco_sheet_pdf(ids, req.dictionary, req.size_mm, req.quiet_mm, title=title)
    except ValueError as exc:
        raise _bad(exc) from exc
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="aruco_{req.preset or "custom"}_{req.size_mm:g}mm.pdf"'})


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


# --------------------------------------------------------------------------------------- backup
@app.get("/api/backup")
def backup_state() -> dict[str, Any]:
    st = _BACKUP.status()
    p = _current_project()
    st["this_project"] = str(bk.project_dir(Path(st["root"]), p.code, p.name)) if p else ""
    st["backups"] = bk.list_backups(Path(st["root"]))
    return st


class BackupSettingsReq(BaseModel):
    folder: Optional[str] = None  # "" = back to the default (Documents)
    enabled: Optional[bool] = None
    videos: Optional[bool] = None


@app.put("/api/backup/settings")
def backup_settings(req: BackupSettingsReq) -> dict[str, Any]:
    vals: dict[str, Any] = {}
    if req.folder is not None:
        f = req.folder.strip()
        if f:
            path = Path(f).expanduser()
            p = _current_project()
            if p is not None and (path.resolve() == p.folder or p.folder in path.resolve().parents):
                raise HTTPException(status_code=400, detail="A mentés nem lehet a projektmappán belül")
            if not path.is_absolute():
                raise HTTPException(status_code=400, detail="Teljes elérési utat adj meg")
        vals["backup_dir"] = f
    if req.enabled is not None:
        vals["backup_enabled"] = req.enabled
    if req.videos is not None:
        vals["backup_videos"] = req.videos
    ana_settings.save(vals)
    _BACKUP.touch()
    return backup_state()


@app.post("/api/backup/run")
def backup_run() -> dict[str, Any]:
    _project()
    try:
        _BACKUP.run_now()
    except (OSError, ValueError) as exc:
        raise _bad(exc) from exc
    return backup_state()


class RestoreReq(BaseModel):
    backup: str
    target: str


@app.post("/api/backup/restore")
def backup_restore(req: RestoreReq) -> dict[str, Any]:
    """Copy a backup into a new folder and open it there (the original folder is not touched)."""
    if not req.target.strip():
        raise HTTPException(status_code=400, detail="Add meg, hova kerüljön a visszaállított projekt")
    target = Path(req.target.strip()).expanduser()
    try:
        n = bk.restore(Path(req.backup), target)
        p = open_project(target)
    except (OSError, ValueError, FileNotFoundError) as exc:
        raise _bad(exc) from exc
    _release_camera()
    with _LOCK:
        _STATE["project"] = p
    audit.log(p.folder, "visszaallitas", {"from": Path(req.backup).name, "files": n})
    _start_backup()
    return {"project": _project_json(p), "files": n}


# -------------------------------------------------------------------------------------- dialogs
class DialogReq(BaseModel):
    kind: str = "folder"  # folder | file
    title: str = ""
    extensions: list[str] = Field(default_factory=list)


@app.post("/api/dialog")
def native_dialog(req: DialogReq) -> dict[str, Any]:
    """Native folder / file picker (the browser cannot hand over a full local path)."""
    try:
        path = dialogs.choose(req.kind, req.title, req.extensions)
    except (ValueError, RuntimeError, OSError) as exc:
        raise _bad(exc) from exc
    return {"path": path}


# ----------------------------------------------------------------------------------- calibration
DEFAULT_MODEL = PKG_DIR / "assets" / "ladder_model_default.json"


def _ladder_model(p: Project) -> tuple[dict[str, Any], str]:
    own = p.folder / LADDER_MODEL_FILE
    if own.is_file():
        return calib.validate_model(json.loads(own.read_text(encoding="utf-8"))), "projekt"
    return calib.validate_model(json.loads(DEFAULT_MODEL.read_text(encoding="utf-8"))), "alapértelmezett"


def _setup(p: Project) -> calib.LadderSetup:
    model, _ = _ladder_model(p)
    return calib.LadderSetup.from_json(p.ladder, model) if p.ladder else calib.LadderSetup.default(model)


def _calib_json(p: Project) -> dict[str, Any]:
    model, source = _ladder_model(p)
    setup = _setup(p)
    saved = []
    cdir = p.folder / CALIB_DIR
    if cdir.is_dir():
        for f in sorted(cdir.glob("*.json")):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                saved.append({"file": f.name, "video": d.get("video", {}).get("name"), "created": d.get("created"),
                              "rms_mm": d.get("fit", {}).get("rms_mm"), "ok": d.get("fit", {}).get("ok"),
                              "moved": (d.get("drift") or {}).get("moved")})
            except (OSError, ValueError):
                continue
    meta = model.get("metadata", {})
    return {"setup": setup.to_json(), "model": {"name": meta.get("name"), "length_mm": meta.get("length_mm"),
                                                "rung_count": len(model.get("rungs", [])), "source": source},
            "saved": saved, "video_exts": calib.VIDEO_EXTS}


@app.get("/api/calib")
def calib_get() -> dict[str, Any]:
    return _calib_json(_project())


class MarkerIn(BaseModel):
    id: int = Field(ge=0, le=999)
    x_mm: float
    y_mm: float


class SetupReq(BaseModel):
    dictionary: str = "DICT_4X4_50"
    marker_size_mm: float = 25.0
    markers: list[MarkerIn] = Field(default_factory=list)


@app.put("/api/calib/setup")
def calib_setup(req: SetupReq) -> dict[str, Any]:
    p = _project()
    model, _ = _ladder_model(p)
    setup = calib.LadderSetup(req.dictionary, req.marker_size_mm, [calib.MarkerPos(m.id, m.x_mm, m.y_mm) for m in req.markers], model)
    try:
        calib.validate_setup(setup)
    except ValueError as exc:
        raise _bad(exc) from exc
    p.ladder = setup.to_json()
    p.save()
    return _calib_json(p)


class PathReq(BaseModel):
    path: str


@app.post("/api/calib/model")
def calib_model(req: PathReq) -> dict[str, Any]:
    p = _project()
    try:
        model = calib.validate_model(json.loads(Path(req.path).expanduser().read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        raise _bad(exc if isinstance(exc, ValueError) else ValueError(f"a fájl nem olvasható: {Path(req.path).name}")) from exc
    (p.folder / LADDER_MODEL_FILE).write_text(json.dumps(model, ensure_ascii=False, indent=2), encoding="utf-8")
    return _calib_json(p)


def _video_path(path: str) -> Path:
    vp = Path(path).expanduser()
    if not vp.is_file():
        raise HTTPException(status_code=400, detail=f"Nincs ilyen videó: {vp.name or path}")
    if vp.suffix.lower().lstrip(".") not in calib.VIDEO_EXTS:
        raise HTTPException(status_code=400, detail="Ez nem videófájl (mov, mp4, avi, mkv, mts)")
    return vp


@app.post("/api/calib/video")
def calib_video(req: PathReq) -> dict[str, Any]:
    _project()
    vp = _video_path(req.path)
    try:
        info = calib.video_info(vp)
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"video": info, "id_card": calib.scan_id_card(vp)}


class FrameReq(BaseModel):
    path: str
    t_s: float = 0.0


def _fit_at(p: Project, req: FrameReq):
    vp = _video_path(req.path)
    setup = _setup(p)
    try:
        frame, idx = calib.read_frame(vp, req.t_s)
    except ValueError as exc:
        raise _bad(exc) from exc
    return vp, setup, frame, idx, calib.fit_frame(frame, setup)


@app.post("/api/calib/detect")
def calib_detect(req: FrameReq) -> dict[str, Any]:
    p = _project()
    _, _, _, idx, fit = _fit_at(p, req)
    return {"frame_index": idx, "fit": fit.summary()}


@app.get("/api/calib/frame.jpg")
def calib_frame(path: str, t_s: float = 0.0, overlay: bool = True) -> Response:
    p = _project()
    _, setup, frame, _, fit = _fit_at(p, FrameReq(path=path, t_s=t_s))
    img = calib.draw_overlay(frame, fit, setup) if overlay else frame
    return Response(content=calib.encode_jpeg(img), media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.post("/api/calib/drift")
def calib_drift(req: FrameReq) -> dict[str, Any]:
    p = _project()
    vp, setup, _, _, fit = _fit_at(p, req)
    return calib.check_drift(vp, setup, fit)


class SaveReq(FrameReq):
    check_drift: bool = True


@app.post("/api/calib/save")
def calib_save(req: SaveReq) -> dict[str, Any]:
    p = _project()
    vp, setup, _, idx, fit = _fit_at(p, req)
    if not fit.ok:
        raise HTTPException(status_code=400, detail=f"Nem menthető: {fit.message}")
    drift = calib.check_drift(vp, setup, fit) if req.check_drift else None
    scan = calib.scan_id_card(vp)
    card = Card(**scan["card"]) if scan.get("found") else None
    out = calib.save_calibration(p.folder / CALIB_DIR, calib.video_info(vp), req.t_s, idx, fit, setup, drift, card)
    audit.log(p.folder, "kalibracio", {"video": vp.name, "file": out.name, "rms_mm": fit.summary()["rms_mm"], "frame": idx})
    return {"file": out.name, "drift": drift, **_calib_json(p)}


# ------------------------------------------------------------------------------------- recording
REC_DIR = "felvetelek"
_REC: dict[str, Any] = {"recorder": None}


def _make_source(index: int, width: int, height: int, fps: float):
    """Camera frame source (replaced by a synthetic source in tests)."""
    return rec.CameraSource(index, width, height, fps)


def _release_camera() -> None:
    r = _REC["recorder"]
    if r is not None:
        r.stop_camera()
    _REC["recorder"] = None


def _recorder() -> rec.Recorder:
    r = _REC["recorder"]
    if r is None:
        raise HTTPException(status_code=409, detail="A kamera nincs elindítva")
    return r


@app.get("/api/record/cameras")
def record_cameras() -> dict[str, Any]:
    r = _REC["recorder"]
    if r is not None and r.source is not None:
        raise HTTPException(status_code=409, detail="Előbb állítsd le a futó kamerát")
    cams = rec.list_cameras()
    return {"cameras": cams}


class CameraReq(BaseModel):
    index: int = Field(default=0, ge=0, le=16)
    width: int = Field(default=1920, ge=160, le=7680)
    height: int = Field(default=1080, ge=120, le=4320)
    fps: float = Field(default=30.0, ge=1, le=240)
    stop_on_same_card: bool = True
    max_seconds: float = Field(default=600.0, ge=5, le=7200)
    watch: bool = False  # card search starts only when the assistant starts it
    moving_camera: bool = False


@app.post("/api/record/camera")
def record_camera_start(req: CameraReq) -> dict[str, Any]:
    p = _project()
    _release_camera()
    folder = p.folder
    markers = _setup(p).dictionary if p.ladder else None  # the ladder check also counts markers once set up
    def animal_info(aid: str) -> dict[str, Any]:
        try:
            rows = p.animals()[1]
        except (OSError, ValueError):
            return {"exists": True, "active": True, "text": ""}
        row = next((r for r in rows if r["Egyed_ID"].upper() == aid.upper()), None)
        if row is None:
            return {"exists": False, "active": True, "text": ""}
        return {"exists": True, "active": active_on(row, dt.date.today().isoformat()), "text": animal_status_text(row)}

    settings = rec.RecSettings(project_code=p.code, folder=folder, stop_on_same_card=req.stop_on_same_card,
                               max_seconds=req.max_seconds, moving_camera=req.moving_camera, marker_dictionary=markers,
                               animal_info=animal_info)
    r = rec.Recorder(settings, lambda key: folder / REC_DIR / key)
    r.watching = req.watch
    try:
        r.start(_make_source(req.index, req.width, req.height, req.fps))
    except RuntimeError as exc:
        raise _bad(exc) from exc
    _REC["recorder"] = r
    return r.status()


@app.delete("/api/record/camera")
def record_camera_stop() -> dict[str, Any]:
    r = _REC["recorder"]
    if r is not None:
        r.stop_camera()
    return record_status() if r is None else r.status()


class RecSettingsReq(BaseModel):
    stop_on_same_card: bool = True
    max_seconds: float = Field(default=600.0, ge=5, le=7200)
    moving_camera: bool = False


@app.post("/api/record/settings")
def record_settings(req: RecSettingsReq) -> dict[str, Any]:
    r = _recorder()
    with r.lock:
        r.settings.stop_on_same_card = req.stop_on_same_card
        r.settings.max_seconds = req.max_seconds
        r.settings.moving_camera = req.moving_camera
        r.quality.settings.moving_camera = req.moving_camera
    return r.status()


class WatchReq(BaseModel):
    on: bool


@app.post("/api/record/watch")
def record_watch(req: WatchReq) -> dict[str, Any]:
    r = _recorder()
    r.set_watch(req.on)
    return r.status()


@app.post("/api/record/unknown/clear")
def record_unknown_clear() -> dict[str, Any]:
    r = _recorder()
    with r.lock:
        r.unknown_animal = ""
        r.warning = ""
    return r.status()


@app.post("/api/record/reference")
def record_reference() -> dict[str, Any]:
    r = _recorder()
    if not r.set_reference():
        raise HTTPException(status_code=409, detail="Még nincs kép a kamerából")
    return r.status()


class ManualReq(BaseModel):
    animal: str
    test: str
    session: str


@app.post("/api/record/start")
def record_start(req: ManualReq) -> dict[str, Any]:
    p = _project()
    s = _session_or_400(p, req.session)
    if not clean_part(req.animal) or not clean_part(req.test):
        raise HTTPException(status_code=400, detail="Add meg az állatot és a tesztet")
    try:
        _recorder().manual_start(clean_part(req.animal), clean_part(req.test), s.key)
    except RuntimeError as exc:
        raise _bad(exc) from exc
    return _recorder().status()


@app.post("/api/record/stop")
def record_stop() -> dict[str, Any]:
    r = _recorder()
    r.stop_recording()
    return r.status()


@app.get("/api/record/status")
def record_status() -> dict[str, Any]:
    r = _REC["recorder"]
    if r is None:
        return {"state": "off", "message": "A kamera nincs elindítva.", "warning": "", "history": [], "recording": None}
    return r.status()


@app.get("/api/record/stream.mjpg")
async def record_stream() -> StreamingResponse:
    async def frames():
        while True:
            r = _REC["recorder"]
            if r is None or r.source is None:
                break
            jpg = await asyncio.to_thread(r.preview_jpeg)
            if jpg:
                yield b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n"
            await asyncio.sleep(0.08)

    return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame",
                             headers={"Cache-Control": "no-store"})


@app.get("/api/record/preview.jpg")
def record_preview() -> Response:
    jpg = _recorder().preview_jpeg()
    if not jpg:
        raise HTTPException(status_code=404, detail="Még nincs kép")
    return Response(content=jpg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


# ------------------------------------------------------------------------------------- analysis
_JOBS = ana_jobs.JobRunner()
_JOBS.on_done = _BACKUP.touch


def _job_calibrations(job: ana_jobs.Job, folder: Path, names: list[str]) -> dict[str, Any]:
    """Marker calibration of each ladder video (own markers, else a saved calibration); {} = none set up."""
    p = open_project(job.out_dir.parents[2])  # <project>/eredmenyek/<test>/<session>
    cdir = p.folder / CALIB_DIR
    if not p.ladder and not any(cdir.glob("*.json")):
        return {}
    return calib_link.resolve(p, _setup(p), job.session, {n: folder / n for n in names}, cdir, log=job.log.append)


_JOBS.calibrate = _job_calibrations


_INSTALLER = ana_engine.Installer()
_PKG_CACHE: dict[str, list[str]] = {}


def _engine_json(refresh: bool = False) -> dict[str, Any]:
    e = ana_engine.find_engine()
    if e is None:
        return {"found": False, "engine": None, "missing": [], "installer": _INSTALLER.status()}
    if refresh or e.python not in _PKG_CACHE:
        _PKG_CACHE[e.python] = ana_engine.missing_packages(e.python)
    return {"found": True, "engine": e.to_json(), "missing": _PKG_CACHE[e.python], "installer": _INSTALLER.status()}


@app.get("/api/analysis/engine")
def analysis_engine(refresh: bool = False) -> dict[str, Any]:
    return _engine_json(refresh)


class FolderReq(BaseModel):
    folder: str


@app.put("/api/analysis/engine")
def analysis_engine_set(req: FolderReq) -> dict[str, Any]:
    """Use another MouseAnalyzer folder instead of the bundled engine (optional)."""
    try:
        ana_engine.set_engine_folder(req.folder)
    except ValueError as exc:
        raise _bad(exc) from exc
    return _engine_json()


@app.delete("/api/analysis/engine")
def analysis_engine_bundled() -> dict[str, Any]:
    ana_engine.use_bundled()
    return _engine_json()


@app.post("/api/analysis/engine/install")
def analysis_engine_install() -> dict[str, Any]:
    e = ana_engine.find_engine()
    if e is None:
        raise HTTPException(status_code=409, detail="Nincs elemző motor")
    if _JOBS.busy():
        raise HTTPException(status_code=409, detail="Elemzés közben nem telepíthető csomag")
    missing = ana_engine.missing_packages(e.python, {**ana_engine.PACKAGES, **ana_engine.EXTRA_PACKAGES})
    if not missing:
        return _engine_json(refresh=True)
    _PKG_CACHE.pop(e.python, None)
    _INSTALLER.start(e.python, missing)
    return _engine_json()


def _videos_json(p: Project) -> dict[str, Any]:
    st = ana_inv.load_state(p)
    return {"items": ana_inv.scan(p), "sources": st["sources"],
            "kinds": {t: [{"value": k, "label": lab} for k, lab in v] for t, v in ana_inv.KINDS.items()}}


@app.get("/api/analysis/videos")
def analysis_videos() -> dict[str, Any]:
    return _videos_json(_project())


@app.post("/api/analysis/sources")
def analysis_source_add(req: FolderReq) -> dict[str, Any]:
    p = _project()
    try:
        ana_inv.add_source(p, req.folder)
    except ValueError as exc:
        raise _bad(exc) from exc
    return _videos_json(p)


@app.post("/api/analysis/sources/remove")
def analysis_source_remove(req: FolderReq) -> dict[str, Any]:
    p = _project()
    ana_inv.remove_source(p, req.folder)
    return _videos_json(p)


class PathsReq(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=500)


@app.post("/api/analysis/identify")
def analysis_identify(req: PathsReq) -> dict[str, Any]:
    """Read the ID card from the first seconds of recordings whose name says nothing."""
    p = _project()
    known = {i["path"]: i for i in ana_inv.scan(p)}
    found = 0
    for path in req.paths:
        if path not in known:
            continue
        res = calib.scan_id_card(Path(path))
        if res.get("found"):
            ana_inv.remember_card(p, path, res["card"])
            found += 1
    return {**_videos_json(p), "found": found, "checked": len(req.paths)}


class RunReq(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=2000)
    kinds: dict[str, str] = Field(default_factory=dict)  # test -> analysis kind
    runs: int = Field(default=3, ge=1, le=10)
    gate_cm: float = Field(default=60.0, gt=0, le=500)
    cutoff_s: float = Field(default=30.0, gt=0, le=600)
    score_cap_s: float = Field(default=20.0, ge=0, le=600)


@app.post("/api/analysis/run")
def analysis_run(req: RunReq) -> dict[str, Any]:
    p = _project()
    engine = ana_engine.find_engine()
    if engine is None:
        raise HTTPException(status_code=409, detail="Nem található az elemző motor")
    if _INSTALLER.status()["state"] == "fut":
        raise HTTPException(status_code=409, detail="Előbb várd meg, amíg a csomagok települnek")
    known = {i["path"]: i for i in ana_inv.scan(p)}
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for path in req.paths:
        item = known.get(path)
        if item is None or item["status"] == "ismeretlen":
            raise HTTPException(status_code=400, detail=f"Nem tudni, kié ez a videó: {Path(path).name}")
        if item["test"] not in ana_inv.KINDS:
            raise HTTPException(status_code=400, detail=f"Ehhez a teszthez nincs elemző: {item['test']} ({item['name']})")
        groups.setdefault((item["test"], item["session"]), []).append(item)
    if not groups:
        raise HTTPException(status_code=400, detail="Válassz ki legalább egy videót")
    opts = {"runs": req.runs, "gate_cm": req.gate_cm, "cutoff_s": req.cutoff_s, "score_cap_s": req.score_cap_s}
    for (test, session), items in sorted(groups.items()):
        allowed = [k for k, _ in ana_inv.KINDS[test]]
        kind = req.kinds.get(test) or allowed[0]
        if kind not in allowed:
            raise HTTPException(status_code=400, detail=f"Ismeretlen elemzési mód: {kind}")
        _JOBS.submit(engine, kind, test, session, items, ana_inv.out_dir(p, test, session), opts)
    return _JOBS.status()


@app.get("/api/analysis/jobs")
def analysis_jobs() -> dict[str, Any]:
    return _JOBS.status()


class CancelReq(BaseModel):
    id: Optional[int] = None


@app.post("/api/analysis/cancel")
def analysis_cancel(req: CancelReq) -> dict[str, Any]:
    _JOBS.cancel(req.id)
    return _JOBS.status()


@app.get("/api/analysis/results")
def analysis_results() -> dict[str, Any]:
    return {"results": ana_inv.results(_project())}


@app.post("/api/analysis/open")
def analysis_open(req: FolderReq) -> dict[str, Any]:
    p = _project()
    f = Path(req.folder).resolve()
    root = p.folder.resolve()
    if f != root and root not in f.parents:
        raise HTTPException(status_code=400, detail="Csak a projekt mappáján belül nyitható meg mappa")
    if not f.is_dir():
        raise HTTPException(status_code=404, detail="A mappa nem létezik")
    ana_engine.open_folder(f)
    return {"opened": str(f)}


# ------------------------------------------------------------------------------------- review
_PREVIEWS: dict[str, str] = {}  # result folder -> "fut" / error message


@app.get("/api/review/subjects")
def review_subjects() -> dict[str, Any]:
    return {"subjects": review.subjects(_project())}


def _review_detail(p: Project, folder: str) -> dict[str, Any]:
    try:
        d = review.subject_detail(p, folder)
    except ValueError as exc:
        raise _bad(exc) from exc
    d["preview_state"] = _PREVIEWS.get(d["folder"], "")
    return d


@app.get("/api/review/subject")
def review_subject(folder: str) -> dict[str, Any]:
    return _review_detail(_project(), folder)


class AddedEvent(BaseModel):
    t: float
    run: int = 0
    code: str = "KÉZI"
    note: str = ""


class ReviewSave(BaseModel):
    folder: str
    decisions: dict[str, str] = Field(default_factory=dict)
    added: list[AddedEvent] = Field(default_factory=list, max_length=500)
    reviewer: str = ""


@app.put("/api/review/subject")
def review_save(req: ReviewSave) -> dict[str, Any]:
    p = _project()
    try:
        review.save_decisions(p, req.folder, req.decisions, [a.model_dump() for a in req.added], req.reviewer)
    except ValueError as exc:
        raise _bad(exc) from exc
    d = _review_detail(p, req.folder)
    audit.log(p.folder, "atnezes", {"animal": d["animal"], "test": d["test"], "session": d["session"], "summary": d["summary"]},
              who=req.reviewer, key=d["folder"])
    return d


@app.get("/api/review/video")
def review_video(folder: str, preview: bool = False) -> FileResponse:
    p = _project()
    d = _review_detail(p, folder)
    if preview:
        f = Path(d["folder"]) / review.PREVIEW_FILE
        if not f.is_file():
            raise HTTPException(status_code=404, detail="Még nincs előnézet")
        return FileResponse(f, media_type="video/mp4")
    if not d["video"]:
        raise HTTPException(status_code=404, detail="A videó nem található")
    v = Path(d["video"])
    media = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}.get(v.suffix.lower(),
                                                                                                          "application/octet-stream")
    return FileResponse(v, media_type=media)


class FolderOnly(BaseModel):
    folder: str


_POSE = pose_mod.PoseRunner()
_POSE.on_done = _BACKUP.touch
_POSE_TRAIN = pose_train.PoseTrainRunner()


@app.get("/api/review/pose")
def review_pose(folder: str) -> dict[str, Any]:
    p = _project()
    f = review.subject_folder(p, folder)
    return {**pose_mod.state(f), "runner": _POSE.status(str(f)), "batch": _POSE.batch_status()}


class PoseReq(BaseModel):
    folder: str
    start: float = Field(default=0.0, ge=0)
    end: float = Field(default=0.0, ge=0)
    runs_only: bool = False


@app.post("/api/review/pose")
def review_pose_run(req: PoseReq) -> dict[str, Any]:
    p = _project()
    d = _review_detail(p, req.folder)
    if not d["video"]:
        raise HTTPException(status_code=404, detail="A videó nem található")
    engine = ana_engine.find_engine()
    if engine is None:
        raise HTTPException(status_code=409, detail="Nem található az elemző motor")
    f = Path(d["folder"])
    try:
        _POSE.start(engine.python, engine.folder, f, Path(d["video"]), req.start, req.end, runs_only=req.runs_only)
    except ValueError as exc:
        raise _bad(exc) from exc
    return {**pose_mod.state(f), "runner": _POSE.status(str(f)), "batch": _POSE.batch_status()}


class PoseBatchReq(BaseModel):
    folders: list[str] = Field(default_factory=list, max_length=500)
    runs_only: bool = False
    only_missing: bool = True


@app.get("/api/review/pose/batch")
def review_pose_batch_status() -> dict[str, Any]:
    _project()
    return _POSE.batch_status()


@app.post("/api/review/pose/batch")
def review_pose_batch_run(req: PoseBatchReq) -> dict[str, Any]:
    p = _project()
    engine = ana_engine.find_engine()
    if engine is None:
        raise HTTPException(status_code=409, detail="Nem található az elemző motor")
    items: list[tuple[Path, Path, str]] = []
    for fstr in req.folders:
        d = _review_detail(p, fstr)
        if not d["video"]:
            continue
        f = Path(d["folder"])
        if req.only_missing and (f / pose_mod.POSE_FILE).is_file():
            continue
        items.append((f, Path(d["video"]), f"{d['animal']} ({d['session']})"))
    try:
        _POSE.start_batch(engine.python, engine.folder, items, runs_only=req.runs_only)
    except ValueError as exc:
        raise _bad(exc) from exc
    return _POSE.batch_status()


@app.post("/api/review/pose/cancel")
def review_pose_cancel() -> dict[str, Any]:
    _project()
    _POSE.cancel()
    return _POSE.batch_status()


@app.get("/api/ai/settings")
def ai_settings_get() -> dict[str, Any]:
    return pose_ai.ai_settings_public()


class AISettingsReq(BaseModel):
    provider: Optional[str] = None
    api_key: Optional[str] = None
    model: Optional[str] = None
    base_url: Optional[str] = None
    clear: bool = False


@app.put("/api/ai/settings")
def ai_settings_put(req: AISettingsReq) -> dict[str, Any]:
    try:
        return pose_ai.save_ai_settings(
            provider=req.provider,
            api_key=req.api_key,
            model=req.model,
            base_url=req.base_url,
            clear=req.clear,
        )
    except ValueError as exc:
        raise _bad(exc) from exc


class PoseAICheckReq(BaseModel):
    folder: str
    frame: Optional[int] = Field(default=None, ge=0)
    suspects: bool = False
    apply: bool = True
    provider: Optional[str] = None
    model: Optional[str] = None
    base_url: Optional[str] = None


@app.post("/api/review/pose/ai-check")
def review_pose_ai_check(req: PoseAICheckReq) -> dict[str, Any]:
    p = _project()
    d = _review_detail(p, req.folder)
    if not d["video"]:
        raise HTTPException(status_code=404, detail="A videó nem található")
    f = Path(d["folder"])
    frames = pose_ai.pick_suspect_frames(f, limit=8) if req.suspects else ([req.frame] if req.frame is not None else [])
    try:
        res = pose_ai.review_frames(
            f,
            Path(d["video"]),
            frames,
            apply=req.apply,
            model=req.model,
            provider=req.provider,
            base_url=req.base_url,
        )
    except ValueError as exc:
        raise _bad(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"AI hiba: {exc}") from exc
    return {**res, "state": pose_mod.state(f)}


@app.get("/api/review/pose/train")
def review_pose_train_status() -> dict[str, Any]:
    p = _project()
    return _POSE_TRAIN.status(p)


class PoseTrainReq(BaseModel):
    kind: str = "ladder"
    epochs: int = Field(default=15, ge=3, le=100)


@app.post("/api/review/pose/train")
def review_pose_train_start(req: PoseTrainReq) -> dict[str, Any]:
    p = _project()
    engine = ana_engine.find_engine()
    if engine is None:
        raise HTTPException(status_code=409, detail="Nem található az elemző motor")
    try:
        _POSE_TRAIN.start(engine.python, engine.folder, p, req.kind, req.epochs)
    except ValueError as exc:
        raise _bad(exc) from exc
    return _POSE_TRAIN.status(p)


@app.delete("/api/review/pose/train")
def review_pose_train_reset(kind: str = "ladder") -> dict[str, Any]:
    p = _project()
    if kind not in ("ladder", "hotpad"):
        raise HTTPException(status_code=400, detail="Ismeretlen tanítási típus")
    pose_train.remove_custom_model(p.folder, kind)
    return _POSE_TRAIN.status(p)


class PoseFixReq(BaseModel):
    folder: str
    frame: int = Field(ge=0)
    point: str
    x: Optional[float] = None
    y: Optional[float] = None
    who: str = ""


@app.put("/api/review/pose/fix")
def review_pose_fix(req: PoseFixReq) -> dict[str, Any]:
    p = _project()
    f = review.subject_folder(p, req.folder)
    xy = None if req.x is None or req.y is None else [req.x, req.y]
    try:
        fixes = pose_mod.save_fix(f, req.frame, req.point, xy, req.who)
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"fixed": len(fixes)}


@app.post("/api/review/preview")
def review_preview(req: FolderOnly) -> dict[str, Any]:
    p = _project()
    d = _review_detail(p, req.folder)
    if not d["video"]:
        raise HTTPException(status_code=404, detail="A videó nem található")
    key = d["folder"]
    if _PREVIEWS.get(key) == "fut":
        return d

    def work() -> None:
        try:
            review.make_preview(Path(d["video"]), Path(key) / review.PREVIEW_FILE)
            _PREVIEWS.pop(key, None)
        except RuntimeError as exc:
            _PREVIEWS[key] = str(exc)

    _PREVIEWS[key] = "fut"
    threading.Thread(target=work, daemon=True).start()
    return _review_detail(p, req.folder)


# ------------------------------------------------------------------------------------- statistics
_STATS = st_mod.StatsRunner()


def _stats_packages(e: Optional[ana_engine.Engine]) -> list[str]:
    if e is None:
        return list(st_mod.PACKAGES)
    if e.python not in _PKG_CACHE:
        _PKG_CACHE[e.python] = ana_engine.missing_packages(e.python)
    miss = set(_PKG_CACHE[e.python])
    return [x for x in st_mod.PACKAGES if x in miss]


@app.get("/api/stats")
def stats_state() -> dict[str, Any]:
    p = _project()
    e = ana_engine.find_engine()
    return {"overview": st_mod.overview(p), "columns": st_mod.animal_columns(p), "settings": st_mod.load_settings(p),
            "quantities": jr.load_quantities(p), "life_events": st_mod.life_events(p),
            "missing": _stats_packages(e), "runner": _STATS.status(), "results": st_mod.results(p)}


class StatsSettings(BaseModel):
    sessions: list[str] = Field(default_factory=list)
    color: str = ""
    facet: str = ""
    use_review: bool = True
    covariate: str = ""
    comparisons: list[dict[str, str]] = Field(default_factory=list)


@app.put("/api/stats/settings")
def stats_settings(req: StatsSettings) -> dict[str, Any]:
    return {"settings": st_mod.save_settings(_project(), req.model_dump())}


@app.post("/api/stats/run")
def stats_run(req: StatsSettings) -> dict[str, Any]:
    p = _project()
    s = st_mod.save_settings(p, req.model_dump())
    e = ana_engine.find_engine()
    if e is None:
        raise HTTPException(status_code=409, detail="Nem található a beépített statisztikai modul")
    if _stats_packages(e):
        raise HTTPException(status_code=409, detail="Előbb telepítsd a hiányzó csomagokat az Elemzés lépésben")
    if not s["sessions"]:
        raise HTTPException(status_code=400, detail="Válassz legalább egy mérési alkalmat")
    if not s["comparisons"]:
        raise HTTPException(status_code=400, detail="Válassz legalább egy összehasonlítást (melyik oszlop szerint)")
    try:
        _STATS.start(e.python, p, s)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"runner": _STATS.status()}


@app.get("/api/stats/status")
def stats_status() -> dict[str, Any]:
    st = _STATS.status()
    out: dict[str, Any] = {"runner": st}
    if st["state"] != "fut":
        out["results"] = st_mod.results(_project())
    return out


@app.get("/api/stats/file")
def stats_file(name: str) -> FileResponse:
    try:
        f = st_mod.result_file(_project(), name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    media = {".png": "image/png", ".pdf": "application/pdf", ".csv": "text/csv"}.get(f.suffix.lower(), "application/octet-stream")
    disp = "inline" if f.suffix.lower() in (".png", ".pdf") else "attachment"
    return FileResponse(f, media_type=media, filename=f.name, content_disposition_type=disp)


# ------------------------------------------------------------------------------------- journal
def _journal_json(p: Project) -> dict[str, Any]:
    return {"quantities": jr.load_quantities(p), "animals": jr.animals(p), "dates": jr.dates(p)}


@app.get("/api/journal")
def journal_state() -> dict[str, Any]:
    return _journal_json(_project())


class Quantity(BaseModel):
    key: str = ""
    name: str
    unit: str = ""
    min: Optional[float] = None
    max: Optional[float] = None
    change_pct: Optional[float] = None


class QuantitiesReq(BaseModel):
    quantities: list[Quantity] = Field(max_length=30)


@app.put("/api/journal/quantities")
def journal_quantities(req: QuantitiesReq) -> dict[str, Any]:
    p = _project()
    try:
        jr.save_quantities(p, [q.model_dump() for q in req.quantities])
    except ValueError as exc:
        raise _bad(exc) from exc
    return _journal_json(p)


@app.get("/api/journal/day")
def journal_day(date: str) -> dict[str, Any]:
    try:
        return jr.day(_project(), date)
    except ValueError as exc:
        raise _bad(exc) from exc


class DayReq(BaseModel):
    date: str
    values: dict[str, dict[str, Optional[str]]] = Field(default_factory=dict)
    recorder: str = ""


@app.put("/api/journal/day")
def journal_save(req: DayReq) -> dict[str, Any]:
    p = _project()
    try:
        d = jr.save_day(p, req.date, req.values, req.recorder)
    except ValueError as exc:
        raise _bad(exc) from exc
    audit.log(p.folder, "naplo", {"date": d["date"], "cells": sum(len(v) for v in d["values"].values())},
              who=req.recorder, key=d["date"])
    return d


@app.get("/api/journal/series")
def journal_series(q: str) -> dict[str, Any]:
    try:
        return jr.series(_project(), q)
    except ValueError as exc:
        raise _bad(exc) from exc


@app.get("/api/journal/export.csv")
def journal_export() -> Response:
    p = _project()
    return Response(content=jr.export_wide(p).encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{clean_part(p.code) or "projekt"}_naplo.csv"'})


# ------------------------------------------------------------------------------------- audit log
@app.get("/api/audit")
def audit_state() -> dict[str, Any]:
    p = _project()
    ev = audit.read(p.folder)
    rows = [{"time": e.get("time", ""), "first_time": e.get("first_time", ""), "action": e.get("action", ""),
             "label": audit.ACTIONS.get(e.get("action", ""), e.get("action", "")), "who": e.get("who", ""),
             "studio": e.get("studio", ""), "engine": e.get("engine", ""), "text": audit.summary_text(e), "details": e.get("details", {})}
            for e in reversed(ev)]
    return {"events": rows, "user_name": str(ana_settings.load().get("user_name") or ""), "default_user": audit.user_name(),
            "environment": audit.environment(), "actions": audit.ACTIONS}


class UserReq(BaseModel):
    name: str = Field(default="", max_length=60)


@app.put("/api/audit/user")
def audit_user(req: UserReq) -> dict[str, Any]:
    ana_settings.save({"user_name": req.name.strip()})
    return {"user_name": req.name.strip(), "default_user": audit.user_name()}


@app.get("/api/audit/methods")
def audit_methods(lang: str = "en") -> dict[str, Any]:
    return {"text": audit.methods_text(_project().folder, "hu" if lang == "hu" else "en")}


@app.get("/api/audit/export.csv")
def audit_export() -> Response:
    p = _project()
    lines = ["Ido;Muvelet;Ki;Studio;Motor;Osszefoglalo;Reszletek"]
    for e in audit.read(p.folder):
        cells = [e.get("time", ""), audit.ACTIONS.get(e.get("action", ""), e.get("action", "")), e.get("who", ""), e.get("studio", ""),
                 e.get("engine", ""), audit.summary_text(e), json.dumps(e.get("details", {}), ensure_ascii=False)]
        lines.append(";".join('"' + str(c).replace('"', '""') + '"' for c in cells))
    return Response(content=("﻿" + "\n".join(lines) + "\n").encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{clean_part(p.code) or "projekt"}_jegyzokonyv.csv"'})


# ------------------------------------------------------------------------------------- export
_EXPORT = ex_mod.ExportRunner()


@app.get("/api/export")
def export_state() -> dict[str, Any]:
    p = _project()
    e = ana_engine.find_engine()
    missing = ana_engine.missing_packages(e.python, ex_mod.PACKAGES) if e else list(ex_mod.PACKAGES.values())
    return {"missing": missing, "runner": _EXPORT.status(), "files": ex_mod.files(p)}


class ExportReq(BaseModel):
    formats: list[str] = Field(default_factory=list)
    figure_formats: list[str] = Field(default_factory=lambda: ["svg", "pdf", "png"])
    use_review: bool = True
    width_mm: float = 85
    font_pt: float = 8


@app.post("/api/export/run")
def export_run(req: ExportReq) -> dict[str, Any]:
    p = _project()
    s = ex_mod.clean_settings(req.model_dump())
    if not s["formats"]:
        raise HTTPException(status_code=400, detail="Válassz legalább egy formátumot")
    e = ana_engine.find_engine()
    if e is None:
        raise HTTPException(status_code=409, detail="Nem található a beépített motor")
    need = {k: v for k, v in ex_mod.PACKAGES.items() if (k == "openpyxl" and "excel" in s["formats"])
            or (k == "matplotlib" and "figures" in s["formats"])}
    miss = ana_engine.missing_packages(e.python, need) if need else []
    if miss:
        raise HTTPException(status_code=409, detail=f"Hiányzó csomag: {', '.join(miss)}. Az Elemzés lépésben telepíthető.")
    try:
        _EXPORT.start(e.python, p, s)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"runner": _EXPORT.status()}


@app.get("/api/export/status")
def export_status() -> dict[str, Any]:
    st = _EXPORT.status()
    out: dict[str, Any] = {"runner": st}
    if st["state"] != "fut":
        out["files"] = ex_mod.files(_project())
    return out


@app.get("/api/export/file")
def export_file(name: str) -> FileResponse:
    try:
        f = ex_mod.export_file(_project(), name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    media = {".png": "image/png", ".pdf": "application/pdf", ".svg": "image/svg+xml", ".csv": "text/csv",
             ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}.get(f.suffix.lower(), "application/octet-stream")
    return FileResponse(f, media_type=media, filename=f.name,
                        content_disposition_type="inline" if f.suffix.lower() in (".png", ".svg", ".pdf") else "attachment")
