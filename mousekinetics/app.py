"""MouseKinetics Studio – local FastAPI backend. Listens on 127.0.0.1 only."""

from __future__ import annotations

import asyncio
import datetime as dt
import io
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from . import __version__
from .core import audit, dialogs
from .core import backup as bk
from .core import integrity
from .core import profiles
from .core import settings as ana_settings
from .core import updater as upd_mod
from .core.animals import (
    BASE_COLUMNS,
    STATUS_COLUMNS,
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
    create_quick_project,
    discover_projects,
    init_existing_project,
    open_project,
    promote_quick,
    remember_project,
    update_settings,
)
from .modules.analysis import calib_link
from .modules.analysis import engine as ana_engine
from .modules.analysis import hotpad_beep
from .modules.analysis import import_results as ana_imp_res
from .modules.analysis import inventory as ana_inv
from .modules.analysis import jobs as ana_jobs
from .modules.analysis import resume as ana_resume
from .modules.calib import calibrate as calib
from .modules.calib import lens as lens_mod
from .modules.export import export as ex_mod
from .modules.journal import journal as jr
from .modules.prep.aruco_sheet import DICTIONARIES, PRESETS, aruco_sheet_pdf, marker_svg
from .modules.prep.qr_cards import Card, card_svg, id_cards_pdf
from .modules.record import recorder as rec
from .modules.review import pose as pose_mod
from .modules.review import agreement, ai_verdict, local_model, pose_ai, pose_train, review, thresholds
from .modules.stats import explorer as st_exp
from .modules.stats import quality_check as st_qc
from .modules.stats import rung_profile as st_rung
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
_SHUTDOWN_CB: Optional[Callable[[], None]] = None


def set_shutdown_callback(cb: Optional[Callable[[], None]]) -> None:
    """Register the launcher's shutdown hook for seamless app restart after updates."""
    global _SHUTDOWN_CB  # noqa: PLW0603
    _SHUTDOWN_CB = cb


def _trigger_shutdown() -> None:
    if _SHUTDOWN_CB is not None:
        _SHUTDOWN_CB()


_UPDATER = upd_mod.UpdateManager(current_version=__version__, on_shutdown=_trigger_shutdown)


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
            and not request.url.path.startswith(("/api/backup", "/api/update")):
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


_ASSET_REF = re.compile(r'((?:href|src)="/static/[^"?]+\.(?:css|js))"')


@app.middleware("http")
async def _revalidate_ui_files(request: Request, call_next):
    """The browser must ask again for every UI file after an update.

    Without a Cache-Control header browsers keep static files by a guess; after an update
    they could mix the new page with an old stylesheet or script, so panels slide over each
    other and the new settings (e.g. the layout skins) do nothing."""
    response = await call_next(request)
    if request.url.path.startswith("/static/") and "cache-control" not in response.headers:
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/")
def index() -> Response:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    html = _ASSET_REF.sub(lambda m: f'{m.group(1)}?v={__version__}"', html)  # a new version means new file URLs
    return Response(content=html, media_type="text/html", headers={"Cache-Control": "no-cache"})


@app.get("/telefon")
def phone_page() -> Response:
    """Camera-only page for a phone: it films and uploads what the computer asks for, nothing else."""
    html = (STATIC_DIR / "telefon.html").read_text(encoding="utf-8").replace("__VERSION__", __version__)
    return Response(content=html, media_type="text/html", headers={"Cache-Control": "no-cache"})


@app.get("/favicon.ico")
def favicon() -> FileResponse:
    return FileResponse(STATIC_DIR / "favicon.ico")


@app.get("/manifest.webmanifest")
def pwa_manifest() -> FileResponse:
    return FileResponse(STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/telefon.webmanifest")
def phone_manifest() -> FileResponse:
    """Own manifest: the phone page installs as its own app (icon on the home screen, no browser bars)."""
    return FileResponse(STATIC_DIR / "telefon.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js")
def pwa_service_worker() -> Response:
    return Response(
        content=(STATIC_DIR / "sw.js").read_text(encoding="utf-8"),
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
    )


@app.get("/api/health")
def health() -> dict[str, Any]:
    if not _DEVICE:
        _DEVICE.update(detect_device())
    return {"status": "ok", "version": __version__, "device": _DEVICE, "aruco_dictionaries": list(DICTIONARIES),
            "aruco_presets": PRESETS, "today": dt.date.today().isoformat()}


# ------------------------------------------------------------------------------------- updater
class CheckUpdateReq(BaseModel):
    force: bool = False


@app.get("/api/update/status")
def update_status() -> dict[str, Any]:
    return _UPDATER.status()


@app.post("/api/update/check")
async def update_check(req: Optional[CheckUpdateReq] = None, force: bool = False) -> dict[str, Any]:
    do_force = force or bool(req and req.force)
    return await asyncio.to_thread(_UPDATER.check, do_force)


@app.post("/api/update/install")
def update_install() -> dict[str, Any]:
    if _JOBS.busy():
        raise HTTPException(status_code=409, detail="Előbb fejezd be a futó felvételt vagy elemzést")
    r = _REC.get("recorder")
    if r is not None and r.status().get("state") == "recording":
        raise HTTPException(status_code=409, detail="Előbb fejezd be a futó felvételt vagy elemzést")
    try:
        return _UPDATER.start_install()
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _tls_listening(port: int) -> bool:
    import socket  # noqa: PLC0415

    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return True
    except OSError:
        return False


@app.get("/api/network/info")
def network_info(request: Request) -> dict[str, Any]:
    from . import launcher  # noqa: PLC0415

    lan_enabled = bool(ana_settings.load().get("lan_access", False))
    ip = launcher.detect_lan_ip()
    port = int(request.url.port or 8010)
    tls_port = port + 1
    https_url = ""
    if request.url.scheme == "https":  # asked through the HTTPS port itself
        tls_port, port = port, port - 1
        https_url = f"https://{ip}:{tls_port}/" if ip else ""
    elif lan_enabled and ip and _tls_listening(tls_port):
        https_url = f"https://{ip}:{tls_port}/"
    return {
        "lan_enabled": lan_enabled,
        "lan_ip": ip,
        "port": port,
        "https_url": https_url,
        "phone_url": f"{https_url}telefon" if https_url else "",
        "lan_url": f"http://{ip}:{port}/" if ip else "",
        "local_url": f"http://127.0.0.1:{port}/",
    }


@app.get("/api/network/qr.svg")
def network_qr(request: Request, target: str = "") -> Response:
    info = network_info(request)
    url = info["phone_url"] if target == "phone" else (info["lan_url"] or info["local_url"])
    target = url or " "
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"></svg>'
    if not url:
        return Response(content=svg, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})
    try:
        import segno  # noqa: PLC0415

        buf = io.BytesIO()
        segno.make(target, error="m", micro=False).save(
            buf, kind="svg", scale=4, border=2, dark="#111111", light="#ffffff", omitsize=True,
        )
        svg = buf.getvalue().decode("utf-8")
    except Exception:  # noqa: BLE001
        pass
    return Response(content=svg, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})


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


@app.get("/api/projects/discover")
def projects_discover() -> dict[str, Any]:
    return {"projects": discover_projects()}


@app.post("/api/project/open")
def project_open(req: OpenReq) -> dict[str, Any]:
    try:
        p = open_project(Path(req.folder))
    except (FileNotFoundError, ValueError) as exc:
        raise _bad(exc) from exc
    _release_camera()  # a running camera records into the previous project's folder
    with _LOCK:
        _STATE["project"] = p
        _REC_SEL.update({"animal": "", "test": "", "session": ""})
    remember_project(p.folder)
    _start_backup()
    return _project_json(p)


@app.post("/api/project/adopt")
def project_adopt(req: OpenReq) -> dict[str, Any]:
    try:
        p = init_existing_project(Path(req.folder))
    except (FileNotFoundError, FileExistsError, OSError, ValueError) as exc:
        raise _bad(exc) from exc
    _release_camera()
    with _LOCK:
        _STATE["project"] = p
        _REC_SEL.update({"animal": "", "test": "", "session": ""})
    remember_project(p.folder)
    _start_backup()
    audit.log(p.folder, "projekt", {"name": p.name, "code": p.code, "tests": list(p.tests),
                                    "sessions": [s.key for s in p.sessions], "environment": audit.environment()})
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
        _REC_SEL.update({"animal": "", "test": "", "session": ""})
    remember_project(p.folder)
    _start_backup()
    audit.log(p.folder, "projekt", {"name": p.name, "code": p.code, "tests": list(p.tests),
                                    "sessions": [s.key for s in p.sessions], "environment": audit.environment()})
    return _project_json(p)


@app.post("/api/quick/start")
def quick_start() -> dict[str, Any]:
    """Analyse one video without a project: a hidden, throw-away project folder is made on the spot."""
    with _LOCK:
        cur = _STATE["project"]
    if cur is not None:
        if cur.quick:
            return _project_json(cur)
        raise HTTPException(status_code=409, detail="Már meg van nyitva egy projekt")
    try:
        p = create_quick_project()
    except (FileExistsError, OSError, ValueError) as exc:
        raise _bad(exc) from exc
    _release_camera()
    with _LOCK:
        _STATE["project"] = p
        _REC_SEL.update({"animal": "", "test": "", "session": ""})
    return _project_json(p)  # not remembered, not backed up: it is not a project unless the user keeps it


class PromoteReq(BaseModel):
    name: str = Field(default="", max_length=120)
    code: str = Field(default="", max_length=24)


@app.post("/api/quick/promote")
def quick_promote(req: PromoteReq) -> dict[str, Any]:
    """The user decided to keep the quick analysis as a project (it stays in its folder)."""
    p = _project()
    if not p.quick:
        raise HTTPException(status_code=409, detail="Ez már egy projekt")
    old = p.code
    code = clean_part(req.code or req.name)[:8].upper() or "EXP1"
    try:
        promote_quick(p, req.name or p.name, code)
    except ValueError as exc:
        raise _bad(exc) from exc
    state = ana_inv.load_state(p)  # videos identified under the quick code now belong to the new code
    for entry in state["identified"].values():
        if str(entry.get("code", "")).upper() == old.upper():
            entry["code"] = p.code
    ana_inv.save_state(p, state)
    remember_project(p.folder)
    _start_backup()
    audit.log(p.folder, "projekt", {"name": p.name, "code": p.code, "tests": list(p.tests),
                                    "sessions": [s.key for s in p.sessions], "environment": audit.environment()})
    return _project_json(p)


@app.get("/api/project")
def project_get() -> dict[str, Any]:
    return _project_json(_project())


def _subject_is_reviewed(s: dict[str, Any]) -> bool:
    if s.get("open", 0) > 0:
        return False
    if (s.get("confirmed", 0) + s.get("rejected", 0) + s.get("added", 0)) > 0:
        return True
    if s.get("found", 0) > 0:
        return True
    folder = s.get("folder")
    return bool(folder and (Path(folder) / review.REVIEW_FILE).is_file())


@app.get("/api/project/integrity")
def project_integrity() -> dict[str, Any]:
    return {"issues": integrity.check(_project())}


@app.get("/api/home/summary")
def home_summary() -> dict[str, Any]:
    with _LOCK:
        p = _STATE["project"]
    if p is None:
        return {
            "open": False, "animals": 0, "recordings": 0, "analyzed": 0,
            "reviewed": 0, "unreviewed": 0, "calibrations": 0, "active_jobs": 0, "steps": {},
        }
    _, rows = p.animals()
    animals_n = len(included(rows))
    items = ana_inv.scan(p)
    rec_n = len(items)
    ana_n = sum(1 for i in items if i["status"] == "elemezve")
    cal_dir = p.folder / CALIB_DIR
    calibs = len(list(cal_dir.glob("*.json"))) if cal_dir.is_dir() else 0
    rev_subs = review.subjects(p)
    rev_n = sum(1 for s in rev_subs if _subject_is_reviewed(s))
    active_jobs = sum(1 for j in _JOBS.status()["jobs"] if j["state"] in ("sorban", "fut"))
    stats_ready = (p.folder / "statisztika" / "osszefoglalo.json").is_file()
    export_ready = (p.folder / "export" / "export.json").is_file()
    journal_ready = (p.folder / "naplo.csv").is_file()
    audit_ready = (p.folder / "jegyzokonyv.jsonl").is_file()
    steps = {
        "projekt": "done" if animals_n > 0 else "",
        "elokeszites": "done" if (rec_n > 0 or calibs > 0 or ana_n > 0) else "",
        "felvetel": "done" if (rec_n > 0 or ana_n > 0) else "",
        "kalibracio": "done" if calibs > 0 else "optional",
        "elemzes": "done" if ana_n > 0 else "",
        "atnezes": "done" if rev_n > 0 else "",
        "statisztika": "done" if stats_ready else "",
        "naplo": "done" if journal_ready else "",
        "export": "done" if export_ready else "",
        "jegyzokonyv": "done" if audit_ready else "",
    }
    return {
        "open": True,
        "animals": animals_n,
        "recordings": rec_n,
        "analyzed": ana_n,
        "reviewed": rev_n,
        "unreviewed": len(rev_subs) - rev_n,
        "calibrations": calibs,
        "active_jobs": active_jobs,
        "steps": steps,
    }


def _progress_matrix(p: Project) -> dict[str, Any]:
    _, raw_rows = p.animals()
    rows = included(raw_rows)
    items = ana_inv.scan(p)
    rev_subs = review.subjects(p)

    def _sess_key(val: str) -> str:
        s = p.session(val)
        return s.key if s is not None else clean_part(val)

    rec_status: dict[tuple[str, str, str], str] = {}
    for it in items:
        aid = str(it.get("animal") or "").upper()
        test = str(it.get("test") or "")
        skey = _sess_key(str(it.get("session") or ""))
        if not (aid and test and skey):
            continue
        k = (aid, test, skey)
        cur = rec_status.get(k)
        st = "analyzed" if it.get("status") == "elemezve" else "recorded"
        if cur != "analyzed":
            rec_status[k] = st

    rev_info: dict[tuple[str, str, str], tuple[bool, str]] = {}
    for sub in rev_subs:
        k = (str(sub["animal"]).upper(), str(sub["test"]), _sess_key(str(sub["session"])))
        prev_done, prev_folder = rev_info.get(k, (False, ""))
        done = prev_done or _subject_is_reviewed(sub)
        folder = prev_folder or str(sub.get("folder") or "")
        rev_info[k] = (done, folder)

    animals_out: list[dict[str, Any]] = []
    totals: dict[str, dict[str, int]] = {
        t: {"total": 0, "recorded": 0, "analyzed": 0, "reviewed": 0}
        for t in p.tests
    }
    for r in rows:
        aid = r["Egyed_ID"]
        cells: dict[str, dict[str, dict[str, str]]] = {}
        for test in p.tests:
            test_cells: dict[str, dict[str, str]] = {}
            for s in p.sessions:
                if s.date and not active_on(r, s.date):
                    test_cells[s.key] = {"state": "inactive", "folder": ""}
                    continue
                k = (aid.upper(), test, s.key)
                rev_done, folder = rev_info.get(k, (False, ""))
                r_st = rec_status.get(k, "")
                if rev_done:
                    cell_state = "reviewed"
                elif r_st == "analyzed" or folder:
                    cell_state = "analyzed"
                elif r_st == "recorded":
                    cell_state = "recorded"
                else:
                    cell_state = "missing"
                test_cells[s.key] = {"state": cell_state, "folder": folder}
                totals[test]["total"] += 1
                if cell_state in ("recorded", "analyzed", "reviewed"):
                    totals[test]["recorded"] += 1
                if cell_state in ("analyzed", "reviewed"):
                    totals[test]["analyzed"] += 1
                if cell_state == "reviewed":
                    totals[test]["reviewed"] += 1
            cells[test] = test_cells
        animals_out.append({"id": aid, "group": r.get("Csoport", ""), "cells": cells})

    return {
        "tests": list(p.tests),
        "sessions": [{"key": s.key, "name": s.name, "date": s.date} for s in p.sessions],
        "animals": animals_out,
        "totals": totals,
    }


@app.get("/api/home/matrix")
def home_matrix() -> dict[str, Any]:
    return _progress_matrix(_project())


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
    size: str = "compact"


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
        pdf = id_cards_pdf(cards, title=f"ID-kártyák · {p.name}", size=req.size)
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
        _REC_SEL.update({"animal": "", "test": "", "session": ""})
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
    setup = calib.LadderSetup.from_json(p.ladder, model) if p.ladder else calib.LadderSetup.default(model)
    setup.lenses = lens_mod.load(p.folder / CALIB_DIR)
    return setup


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
            "saved": saved, "video_exts": calib.VIDEO_EXTS,
            "lenses": [{k: v for k, v in x.items() if k not in ("K", "dist")} for x in setup.lenses],
            "lens_board": lens_mod.BOARD}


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
        frames, idx = calib.read_frames(vp, req.t_s)
    except ValueError as exc:
        raise _bad(exc) from exc
    return vp, setup, frames[0], idx, calib.fit_frames(frames, setup)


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


@app.post("/api/calib/lens/board.pdf")
def calib_lens_board() -> Response:
    return Response(content=lens_mod.board_pdf(), media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="lencse_tabla.pdf"'})


@app.post("/api/calib/lens")
def calib_lens(req: PathReq) -> dict[str, Any]:
    p = _project()
    vp = _video_path(req.path)
    try:
        prof = lens_mod.calibrate_video(vp)
    except ValueError as exc:
        raise _bad(exc) from exc
    lens_mod.save(p.folder / CALIB_DIR, prof)
    audit.log(p.folder, "lencse", {"video": vp.name, "size": f"{prof['width']}x{prof['height']}", "rms_px": prof["rms_px"],
                                   "frames": prof["frames"], "max_correction_px": prof["max_correction_px"]})
    return _calib_json(p)


@app.delete("/api/calib/lens")
def calib_lens_remove(width: int, height: int) -> dict[str, Any]:
    p = _project()
    lens_mod.remove(p.folder / CALIB_DIR, width, height)
    audit.log(p.folder, "lencse", {"size": f"{width}x{height}", "removed": True})
    return _calib_json(p)


# ------------------------------------------------------------------------------------- recording
REC_DIR = "felvetelek"
_REC: dict[str, Any] = {"recorder": None}
_REC_SEL: dict[str, str] = {"animal": "", "test": "", "session": ""}


def _rec_payload(r: Optional[rec.Recorder] = None) -> dict[str, Any]:
    with _LOCK:
        sel = dict(_REC_SEL)
        proj = _STATE["project"]
    base = (
        r.status()
        if r is not None
        else {"state": "off", "message": "A kamera nincs elindítva.", "warning": "", "history": [], "recording": None}
    )
    return {**base, "selection": sel, "project_code": proj.code if proj else ""}


PHONE_CAMERA_INDEX = 99  # the phone's browser as a camera (frames arrive on /api/record/phone-feed)
_PHONE = rec.PhoneSource()


def _make_source(index: int, width: int, height: int, fps: float):
    """Camera frame source (replaced by a synthetic source in tests)."""
    if index == PHONE_CAMERA_INDEX:
        if not _PHONE.connected:
            raise HTTPException(status_code=409, detail="A telefon még nem küld képet. Kapcsold be rajta az élő kamerát.")
        return _PHONE
    return rec.CameraSource(index, width, height, fps)


@app.websocket("/api/record/phone-feed")
async def record_phone_feed(ws: WebSocket) -> None:
    """The phone's browser sends one JPEG per message; the newest one is the camera picture.

    The computer answers with start/stop commands, so the phone can film the recording itself."""
    await ws.accept()
    _PHONE.new_connection()

    async def send_commands() -> None:
        while True:
            await asyncio.sleep(0.05)
            for cmd in _PHONE.take_commands():
                await ws.send_json(cmd)

    async def send_quality() -> None:
        """The same image checks the computer shows, sent back so they are visible where the camera is."""
        while True:
            await asyncio.sleep(0.6)
            try:
                q = await asyncio.to_thread(_PHONE.check_view)
            except Exception:  # noqa: BLE001 - a failed check must never stop the picture
                continue
            if q:
                await ws.send_json({"quality": {"state": q["state"], "checks": q["checks"]}})

    sender = asyncio.create_task(send_commands())
    checker = asyncio.create_task(send_quality())
    try:
        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            if msg.get("text") == "reference":  # the phone's "remember this set-up" button
                await asyncio.to_thread(_PHONE.save_reference)
                continue
            data = msg.get("bytes")
            if data and len(data) > 4:
                seq = int.from_bytes(data[:4], "big")  # numbered by the phone, so late frames can be dropped
                await asyncio.to_thread(_PHONE.push, data[4:], seq)
                await ws.send_json({"ack": seq})  # the phone sends the next picture only when this one has arrived
    except WebSocketDisconnect:
        pass
    finally:
        sender.cancel()
        checker.cancel()


_PHONE_CHECKS: list[dict[str, Any]] = []  # newest first: the check of each video the phone uploaded


@app.get("/api/record/phone-status")
def record_phone_status() -> dict[str, Any]:
    now = time.time()
    uploads = [{"file": u["dest"].name, "mb": round(u["bytes"] / 1048576, 1), "pending_mb": round(u.get("pending", 0) / 1048576, 1),
                "pieces": u["next"], "idle_s": round(now - u.get("t", now))} for u in _PHONE_UPLOADS.values()]
    return {"connected": _PHONE.connected, "width": _PHONE.width, "height": _PHONE.height, "fps": _PHONE.fps if _PHONE.connected else 0,
            "checks": _PHONE_CHECKS[:5], "uploads": uploads}


@app.get("/api/phone/overview")
def phone_overview() -> dict[str, Any]:
    """Everything the phone app's overview page shows in one answer: state, recent recordings, jobs, recent journal entries."""
    p = _project()
    r = _REC["recorder"]
    st = r.status() if r is not None else {"state": "off", "message": "A kamera nincs elindítva.", "recording": None}
    cur = st.get("recording") or {}
    checks = {c.get("file"): c for c in _PHONE_CHECKS}
    vids = []
    for item in ana_inv.scan(p):
        try:
            mtime = Path(item["path"]).stat().st_mtime
        except OSError:
            continue
        vids.append((mtime, item))
    vids.sort(key=lambda t: t[0], reverse=True)
    recordings = []
    for mtime, item in vids[:25]:
        chk = checks.get(item["name"]) or {}
        recordings.append({"name": item["name"], "animal": item.get("animal", ""), "test": item.get("test", ""),
                           "session": item.get("session", ""), "status": item.get("status", ""), "size_mb": item.get("size_mb", 0),
                           "time": dt.datetime.fromtimestamp(mtime).isoformat(timespec="minutes"),
                           "problems": chk.get("problems", []), "audio": chk.get("audio"), "checked": bool(chk)})
    jobs = [{"id": j["id"], "kind": j["kind_label"], "state": j["state"], "message": j["message"], "videos": j["videos"],
             "elapsed_s": j["elapsed_s"]} for j in _JOBS.status()["jobs"][:6]]
    qs = {q["key"]: q for q in jr.load_quantities(p)}
    rows = sorted(jr.read_entries(p), key=lambda e: e.get("Rogzitve", ""), reverse=True)[:30]
    entries = [{"date": e.get("Datum", ""), "animal": e.get("Egyed_ID", ""), "quantity": qs.get(e.get("Mennyiseg", ""), {}).get("name", e.get("Mennyiseg", "")),
                "value": e.get("Ertek", ""), "unit": e.get("Mertekegyseg", ""), "by": e.get("Rogzitette", "")} for e in rows]
    return {"project": {"name": p.name, "code": p.code},
            "recorder": {"state": st.get("state", "off"), "message": st.get("message", ""),
                         "recording": {"animal": cur.get("animal", ""), "test": cur.get("test", ""), "session": cur.get("session", ""),
                                       "seconds": cur.get("seconds", 0)} if cur else None},
            "phone": {"connected": _PHONE.connected, "fps": _PHONE.fps if _PHONE.connected else 0},
            "recordings": recordings, "jobs": jobs, "journal": entries, "uploads": record_phone_status()["uploads"]}


def _after_phone_upload(p: Project, dest: Path, meta: dict[str, Any], test: str, session: str, animal: str) -> None:
    """Right after a phone video is saved: check the file itself and queue its analysis when automatic analysis is on."""
    from .modules.record import preflight  # noqa: PLC0415

    test = str(meta.get("test") or test)
    session = str(meta.get("session") or session)
    animal = str(meta.get("animal") or animal)
    r = _REC["recorder"]
    try:
        res = preflight.check(dest, want_audio=test == "hotpad", want_fps=0.0)
    except Exception as exc:  # noqa: BLE001 - the check is a courtesy
        res = {"file": dest.name, "problems": [f"Az ellenőrzés nem sikerült: {exc}"]}
    res.update({"animal": animal, "test": test, "session": session, "time": dt.datetime.now().isoformat(timespec="seconds")})
    if r is not None and r.settings.auto_analyze and not any("nem olvasható" in x for x in res.get("problems", [])):
        try:
            res["analysis"] = _queue_auto_analysis(p, dest, test, session, animal, bool(r.settings.moving_camera))
        except Exception as exc:  # noqa: BLE001
            res["analysis"] = f"nem indult: {exc}"
    _PHONE_CHECKS.insert(0, res)
    del _PHONE_CHECKS[20:]
    audit.log(p.folder, "telefon_ellenorzes", {k: res.get(k) for k in ("file", "frames", "fps_real", "audio", "vfr", "problems", "analysis")})


def _queue_auto_analysis(p: Project, path: Path, test: str, session: str, animal: str, moving: bool) -> str:
    """Queue the analysis of a freshly saved recording; returns a short note ('' = nothing queued)."""
    cur_eng = ana_engine.find_engine()
    if cur_eng is None or _missing(cur_eng.python):
        return "elemző csomagok hiányoznak"
    if test not in ana_inv.KINDS:
        return ""
    kind = "hotpad" if test == "hotpad" else ("letra-mozgo" if moving else "letra")
    if kind not in [k for k, _ in ana_inv.KINDS[test]]:
        kind = ana_inv.KINDS[test][0][0]
    known = {str(Path(i["path"]).resolve()): i for i in ana_inv.scan(p)}
    item = known.get(str(path.resolve())) or {
        "path": str(path), "name": path.name, "test": test, "session": session, "animal": animal, "trial": 1, "status": "új",
    }
    job = _JOBS.submit(
        cur_eng, kind, test, session, [item], ana_inv.out_dir(p, test, session),
        {"runs": 3, "gate_cm": 60.0, "cutoff_s": 30.0, "score_cap_s": 20.0},
    )
    return f"#{job.id} {animal} ({kind})"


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
    try:
        cams = rec.list_cameras()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"Kamera keresési hiba: {exc}") from exc
    if _PHONE.connected:
        cams = [*cams, {"index": PHONE_CAMERA_INDEX, "label": "Telefon (böngésző)", "width": _PHONE.width,
                        "height": _PHONE.height, "fps": _PHONE.fps, "max_fps": _PHONE.fps, "thumb": _PHONE.thumb()}]
    return {"cameras": cams}


class CameraReq(BaseModel):
    index: int = Field(default=0, ge=0, le=99)
    width: int = Field(default=1920, ge=160, le=7680)
    height: int = Field(default=1080, ge=120, le=4320)
    fps: float = Field(default=60.0, ge=1, le=240)
    stop_on_same_card: bool = True
    max_seconds: float = Field(default=600.0, ge=5, le=7200)
    watch: bool = False  # card search starts only when the assistant starts it
    moving_camera: bool = False
    live_analysis: bool = False
    live_mode: str = "ladder"
    auto_analyze: bool = False


@app.post("/api/record/camera")
def record_camera_start(req: CameraReq) -> dict[str, Any]:
    p = _project()
    _release_camera()
    folder = p.folder
    markers = _setup(p).dictionary if p.ladder else None  # the ladder check also counts markers once set up
    eng = ana_engine.find_engine()

    def animal_info(aid: str) -> dict[str, Any]:
        try:
            rows = p.animals()[1]
        except (OSError, ValueError):
            return {"exists": True, "active": True, "text": ""}
        row = next((r for r in rows if r["Egyed_ID"].upper() == aid.upper()), None)
        if row is None:
            return {"exists": False, "active": True, "text": ""}
        return {"exists": True, "active": active_on(row, dt.date.today().isoformat()), "text": animal_status_text(row)}

    def on_saved(rec_obj: rec.Recording, path: Path) -> str:
        cur_rec = _REC["recorder"]
        return _queue_auto_analysis(p, path, rec_obj.test, rec_obj.session, rec_obj.animal,
                                    bool(cur_rec and cur_rec.settings.moving_camera))

    settings = rec.RecSettings(
        project_code=p.code, folder=folder, stop_on_same_card=req.stop_on_same_card,
        max_seconds=req.max_seconds, moving_camera=req.moving_camera, marker_dictionary=markers,
        live_analysis=req.live_analysis, live_mode=req.live_mode, auto_analyze=req.auto_analyze,
        engine_folder=eng.folder if eng else None, on_recording_saved=on_saved,
        animal_info=animal_info,
    )
    r = rec.Recorder(settings, lambda key: folder / REC_DIR / key)
    r.watching = req.watch
    try:
        r.start(_make_source(req.index, req.width, req.height, req.fps))
    except Exception as exc:  # noqa: BLE001
        raise _bad(exc) from exc
    _REC["recorder"] = r
    return _rec_payload(r)


@app.delete("/api/record/camera")
def record_camera_stop() -> dict[str, Any]:
    r = _REC["recorder"]
    if r is not None:
        r.stop_camera()
    return _rec_payload(r)


class RecSettingsReq(BaseModel):
    stop_on_same_card: bool = True
    max_seconds: float = Field(default=600.0, ge=5, le=7200)
    moving_camera: bool = False
    live_analysis: bool = False
    live_mode: str = "ladder"
    auto_analyze: bool = False


@app.post("/api/record/settings")
def record_settings(req: RecSettingsReq) -> dict[str, Any]:
    r = _recorder()
    with r.lock:
        r.settings.stop_on_same_card = req.stop_on_same_card
        r.settings.max_seconds = req.max_seconds
        r.settings.moving_camera = req.moving_camera
        r.settings.live_analysis = req.live_analysis
        r.settings.live_mode = "hotpad" if req.live_mode == "hotpad" else "ladder"
        r.settings.auto_analyze = req.auto_analyze
        r.quality.settings.moving_camera = req.moving_camera
    r.live_analyzer.set_enabled(req.live_analysis)
    r.live_analyzer.set_mode(req.live_mode)
    return _rec_payload(r)


class WatchReq(BaseModel):
    on: bool


@app.post("/api/record/watch")
def record_watch(req: WatchReq) -> dict[str, Any]:
    r = _recorder()
    r.set_watch(req.on)
    return _rec_payload(r)


@app.post("/api/record/unknown/clear")
def record_unknown_clear() -> dict[str, Any]:
    r = _recorder()
    with r.lock:
        r.unknown_animal = ""
        r.warning = ""
    return _rec_payload(r)


@app.post("/api/record/reference")
def record_reference() -> dict[str, Any]:
    r = _recorder()
    if not r.set_reference():
        raise HTTPException(status_code=409, detail="Még nincs kép a kamerából")
    return _rec_payload(r)


class RecSelectionReq(BaseModel):
    animal: str = ""
    test: str = ""
    session: str = ""


@app.put("/api/record/selection")
def record_selection_put(req: RecSelectionReq) -> dict[str, Any]:
    p = _project()
    with _LOCK:
        _REC_SEL["animal"] = clean_part(req.animal) if req.animal.strip() else ""
        _REC_SEL["test"] = clean_part(req.test) if req.test.strip() else ""
        if req.session.strip():
            s = p.session(req.session)
            _REC_SEL["session"] = s.key if s is not None else clean_part(req.session)
        else:
            _REC_SEL["session"] = ""
    return _rec_payload(_REC["recorder"])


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
    with _LOCK:
        _REC_SEL.update({"animal": clean_part(req.animal), "test": clean_part(req.test), "session": s.key})
    try:
        _recorder().manual_start(clean_part(req.animal), clean_part(req.test), s.key)
    except RuntimeError as exc:
        raise _bad(exc) from exc
    return _rec_payload(_recorder())


@app.post("/api/record/stop")
def record_stop() -> dict[str, Any]:
    r = _recorder()
    r.stop_recording()
    return _rec_payload(r)


@app.get("/api/record/status")
def record_status() -> dict[str, Any]:
    return _rec_payload(_REC["recorder"])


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
try:
    _JOBS.set_parallel(int(ana_settings.load().get("analysis_parallel", 1)))
except (TypeError, ValueError):
    pass


def _job_calibrations(job: ana_jobs.Job, folder: Path, names: list[str]) -> dict[str, Any]:
    """Marker calibration of each ladder video (own markers, else a saved calibration); {} = none set up."""
    p = open_project(job.out_dir.parents[2])  # <project>/eredmenyek/<test>/<session>
    cdir = p.folder / CALIB_DIR
    if not p.ladder and not any(cdir.glob("*.json")):
        return {}
    return calib_link.resolve(p, _setup(p), job.session, {n: folder / n for n in names}, cdir, log=job.log.append)


_JOBS.calibrate = _job_calibrations


_INSTALLER = ana_engine.Installer()
_PKG_CACHE: dict[tuple[str, tuple[str, ...]], list[str]] = {}
_PKG_CACHE_GEN = [0]  # installer generation the cache belongs to


def _missing(python: str, packages: Optional[dict[str, str]] = None, refresh: bool = False) -> list[str]:
    """Cached ``missing_packages`` (each check starts a Python process); forgotten after every install run."""
    pk = packages or ana_engine.PACKAGES
    gen = _INSTALLER.generation
    if gen != _PKG_CACHE_GEN[0] or _INSTALLER.status()["state"] == "fut":
        _PKG_CACHE.clear()  # nothing cached while packages are being installed
        _PKG_CACHE_GEN[0] = gen
    key = (python, tuple(sorted(pk)))
    if refresh or key not in _PKG_CACHE:
        _PKG_CACHE[key] = ana_engine.missing_packages(python, pk)
    return list(_PKG_CACHE[key])


def _engine_json(refresh: bool = False) -> dict[str, Any]:
    e = ana_engine.find_engine()
    if e is None:
        return {"found": False, "engine": None, "missing": [], "installer": _INSTALLER.status()}
    return {"found": True, "engine": e.to_json(), "missing": _missing(e.python, refresh=refresh), "installer": _INSTALLER.status()}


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
    missing = _missing(e.python, {**ana_engine.PACKAGES, **ana_engine.EXTRA_PACKAGES}, refresh=True)
    if not missing:
        return _engine_json(refresh=True)
    _PKG_CACHE.clear()
    _INSTALLER.start(e.python, missing)
    return _engine_json()


def _videos_json(p: Project) -> dict[str, Any]:
    st = ana_inv.load_state(p)
    try:
        columns = [c for c in p.animals()[0] if c not in ("Egyed_ID", "Megjegyzes") and c not in STATUS_COLUMNS]
    except (OSError, ValueError):
        columns = []
    return {"items": ana_inv.scan(p), "sources": st["sources"], "animal_columns": columns,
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


def _match_imported_video(
    p: Project, dest: Path, default_test: str, default_session: str, default_animal: str
) -> tuple[str, dict[str, Any]]:
    """Try strict filename -> QR ID card -> loose filename token matching."""
    parsed = parse_filename(dest.name)
    if parsed is not None:
        return "fájlnév", {"animal": parsed.animal, "test": parsed.test, "session": parsed.time}

    try:
        res = calib.scan_id_card(dest)
    except Exception:  # noqa: BLE001 - unreadable/tiny clips still keep loose matching
        res = {}
    if res.get("found") and isinstance(res.get("card"), dict):
        card = res["card"]
        ana_inv.remember_card(p, str(dest.resolve()), card, how="QR-kártya")
        return "QR-kártya", {"animal": card.get("animal", ""), "test": card.get("test", ""), "session": card.get("time", "")}

    tokens = [tok for tok in re.split(r"[^A-Za-z0-9]+", dest.stem) if tok]
    low_tokens = [t.lower() for t in tokens]

    matched_animal = ""
    _, rows = p.animals()
    # Match longest animal IDs first so e.g. 'B14' does not lose to 'B1'
    ids = sorted([str(r.get("Egyed_ID", "")).strip() for r in rows if r.get("Egyed_ID")], key=len, reverse=True)
    for aid in ids:
        if aid.lower() in low_tokens or clean_part(aid).lower() in low_tokens:
            matched_animal = aid
            break
    if not matched_animal and default_animal.strip():
        matched_animal = clean_part(default_animal)

    matched_test = ""
    if any(t in ("letra", "ladder") for t in low_tokens):
        matched_test = "letra"
    elif any(t in ("hotpad", "hotplate") for t in low_tokens):
        matched_test = "hotpad"
    else:
        for t in p.tests:
            if t.lower() in low_tokens:
                matched_test = t
                break
    if not matched_test:
        dt_clean = clean_part(default_test)
        matched_test = dt_clean if dt_clean in p.tests else (p.tests[0] if p.tests else "")

    matched_session = ""
    for s in p.sessions:
        cand = {s.key.lower(), clean_part(s.name).lower()}
        if any(tok in cand for tok in low_tokens):
            matched_session = s.key
            break
    if not matched_session:
        ds = p.session(default_session) if default_session else None
        matched_session = ds.key if ds is not None else (p.sessions[0].key if p.sessions else "")

    if p.quick and not matched_animal:
        matched_animal = clean_part(dest.stem)[:24] or "Video"  # the video's own name stands for the animal
    if matched_animal and matched_test and matched_session:
        card_meta = {"animal": matched_animal, "test": matched_test, "time": matched_session, "round": p.code}
        ana_inv.remember_card(p, str(dest.resolve()), card_meta, how="fájlnév (felismerve)")
        return "fájlnév (felismerve)", {"animal": matched_animal, "test": matched_test, "session": matched_session}
    return "ismeretlen", {}


@app.post("/api/analysis/import-video")
async def analysis_import_video(
    request: Request, filename: str, test: str = "", session: str = "", animal: str = ""
) -> dict[str, Any]:
    """Stream one dropped/picked video file into ``felvetelek/`` and auto-match animal/test/session."""
    p = _project()
    base = Path(filename or "").name.strip()
    if not base:
        raise HTTPException(status_code=400, detail="Hiányzó fájlnév")
    ext = Path(base).suffix.lower()
    if ext not in ana_inv.VIDEO_EXTS:
        raise HTTPException(status_code=400, detail="Ez nem videófájl (mov, mp4, avi, mkv, mts)")

    target_dir, dest = _import_target(p, base, session)

    tmp = target_dir / f".{dest.name}.{os.getpid()}.part"
    size = 0
    try:
        with tmp.open("wb") as fh:
            async for chunk in request.stream():
                if chunk:
                    fh.write(chunk)
                    size += len(chunk)
        if size == 0:
            raise HTTPException(status_code=400, detail="A feltöltött videófájl üres")
        tmp.replace(dest)
    except HTTPException:
        tmp.unlink(missing_ok=True)
        raise
    except OSError as exc:
        tmp.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"Nem menthető: {exc}") from exc

    return await _finish_import(p, dest, test, session, animal)


def _import_target(p: Project, base: str, session: str) -> tuple[Path, Path]:
    """Folder and a free file name for an imported or phone-uploaded video."""
    ext = Path(base).suffix.lower()
    sess_obj = p.session(session) if session else None
    sub_dir = sess_obj.key if sess_obj is not None else "import"
    target_dir = p.folder / REC_DIR / sub_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    stem = Path(base).stem
    dest = target_dir / f"{stem}{ext}"
    idx = 2
    while dest.exists():
        dest = target_dir / f"{stem}_{idx}{ext}"
        idx += 1
    return target_dir, dest


def _quick_add_animal(p: Project, animal: str) -> None:
    """A quick analysis keeps no animal table of its own: each video's animal is added as it comes."""
    aid = clean_part(animal)
    if not aid:
        return
    cols, rows = p.animals() if (p.folder / ANIMALS_FILE).is_file() else (list(BASE_COLUMNS), [])
    if any(r["Egyed_ID"].upper() == aid.upper() for r in rows):
        return
    row = {c: "" for c in cols}
    row.update({"Egyed_ID": aid, "Bevon": "igen", "Bevetel_datum": dt.date.today().isoformat()})
    cols = list(dict.fromkeys(list(cols) + ["Csoport", "Bevon", "Bevetel_datum"]))
    write_animals(p.folder / ANIMALS_FILE, cols, rows + [row])


async def _finish_import(p: Project, dest: Path, test: str, session: str, animal: str) -> dict[str, Any]:
    matched_by, meta = await asyncio.to_thread(_match_imported_video, p, dest, test, session, animal)
    if p.quick and meta.get("animal"):
        _quick_add_animal(p, meta["animal"])
    audit.log(p.folder, "import", {"file": dest.name, "matched_by": matched_by, "animal": meta.get("animal", "")})
    return {"file": dest.name, "path": str(dest.resolve()), "matched_by": matched_by, **meta, **_videos_json(p)}


_PHONE_UPLOADS: dict[str, dict[str, Any]] = {}  # upload id -> {tmp, dest, next}


@app.post("/api/record/phone-chunk")
async def record_phone_chunk(
    request: Request, id: str, n: int, filename: str, last: int = 0, test: str = "", session: str = "", animal: str = "",
    pending: int = 0,
) -> dict[str, Any]:
    """One piece of a video the phone is still recording: appended in order, finished by ``last=1``.

    The phone keeps nothing but the pieces not yet confirmed, so a recording needs no free space there."""
    p = _project()
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,64}", id) or n < 0:
        raise HTTPException(status_code=400, detail="Hibás feltöltési azonosító")
    st = _PHONE_UPLOADS.get(id)
    if st is None:
        if n != 0:
            raise HTTPException(status_code=409, detail="A feltöltés nem kezdődött el", headers={"X-Expected": "0"})
        base = Path(filename or "").name.strip()
        if Path(base).suffix.lower() not in ana_inv.VIDEO_EXTS:
            raise HTTPException(status_code=400, detail="Ez nem videófájl")
        target_dir, dest = _import_target(p, base, session)
        st = {"tmp": target_dir / f".{dest.name}.{id}.part", "dest": dest, "next": 0, "bytes": 0, "pending": 0, "t": time.time()}
        _PHONE_UPLOADS[id] = st
        st["tmp"].write_bytes(b"")
    if n < st["next"]:
        return {"next": st["next"]}  # already stored: the phone repeated it after a lost answer
    if n > st["next"]:
        raise HTTPException(status_code=409, detail="Hiányzó darab", headers={"X-Expected": str(st["next"])})
    data = await request.body()
    try:
        with st["tmp"].open("ab") as fh:
            fh.write(data)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Nem menthető: {exc}") from exc
    st["next"] += 1
    st["bytes"] += len(data)
    st["pending"] = max(0, pending)  # bytes the phone still holds (it reports them), for the progress line
    st["t"] = time.time()
    if not last:
        return {"next": st["next"]}
    _PHONE_UPLOADS.pop(id, None)
    tmp: Path = st["tmp"]
    if not tmp.exists() or tmp.stat().st_size == 0:
        tmp.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="A feltöltött videófájl üres")
    dest = st["dest"]
    idx = 2
    while dest.exists():  # taken in the meantime
        dest = dest.with_name(f"{st['dest'].stem}_{idx}{st['dest'].suffix}")
        idx += 1
    tmp.replace(dest)
    out = await _finish_import(p, dest, test, session, animal)
    threading.Thread(target=_after_phone_upload, args=(p, dest, out, test, session, animal), daemon=True).start()
    return {"next": st["next"], "done": True, **out}


class RunReq(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=2000)
    kinds: dict[str, str] = Field(default_factory=dict)  # test -> analysis kind
    runs: int = Field(default=3, ge=1, le=10)
    gate_cm: float = Field(default=60.0, gt=0, le=500)
    cutoff_s: float = Field(default=30.0, gt=0, le=600)
    score_cap_s: float = Field(default=20.0, ge=0, le=600)
    beep_freq_min: float = Field(default=800.0, ge=100, le=7500)
    beep_freq_max: float = Field(default=6000.0, ge=200, le=7900)
    beep_min_snr: float = Field(default=12.0, ge=4, le=40)
    cfr: bool = True  # variable-frame-rate recordings are analysed from a constant-rate copy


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
    opts = {
        "runs": req.runs,
        "gate_cm": req.gate_cm,
        "cutoff_s": req.cutoff_s,
        "score_cap_s": req.score_cap_s,
        "beep_freq_min": req.beep_freq_min,
        "beep_freq_max": req.beep_freq_max,
        "beep_min_snr": req.beep_min_snr,
        "cfr": req.cfr,
    }
    for (test, session), items in sorted(groups.items()):
        allowed = [k for k, _ in ana_inv.KINDS[test]]
        kind = req.kinds.get(test) or allowed[0]
        if kind not in allowed:
            raise HTTPException(status_code=400, detail=f"Ismeretlen elemzési mód: {kind}")
        _JOBS.submit(engine, kind, test, session, items, ana_inv.out_dir(p, test, session), opts)
    return _JOBS.status()


@app.get("/api/analysis/interrupted")
def analysis_interrupted() -> dict[str, Any]:
    runs = ana_resume.interrupted(_project().folder, _JOBS.active_dirs())
    return {"runs": [{k: v for k, v in r.items() if k not in ("videos", "options")} | {"left": len(r["videos"])} for r in runs]}


class ResumeReq(BaseModel):
    out_dir: str


@app.post("/api/analysis/resume")
def analysis_resume(req: ResumeReq) -> dict[str, Any]:
    p = _project()
    engine = ana_engine.find_engine()
    if engine is None:
        raise HTTPException(status_code=409, detail="Nem található az elemző motor")
    if _INSTALLER.status()["state"] == "fut":
        raise HTTPException(status_code=409, detail="Előbb várd meg, amíg a csomagok települnek")
    run = next((r for r in ana_resume.interrupted(p.folder, _JOBS.active_dirs()) if r["out_dir"] == req.out_dir), None)
    if run is None:
        raise HTTPException(status_code=404, detail="Nincs ilyen megszakadt elemzés")
    if not run["videos"]:
        ana_resume.clear_marker(Path(run["out_dir"]))  # nothing left to run (all done, or the video files are gone): close it
        return _JOBS.status()
    _JOBS.submit(engine, run["kind"], run["test"], run["session"], run["videos"], Path(run["out_dir"]), run["options"])
    return _JOBS.status()


@app.get("/api/analysis/jobs")
def analysis_jobs() -> dict[str, Any]:
    return _JOBS.status()


class ParallelReq(BaseModel):
    parallel: int = Field(default=1, ge=1, le=4)


@app.post("/api/analysis/parallel")
def analysis_parallel(req: ParallelReq) -> dict[str, Any]:
    """How many engine analyses may run at once (they share the GPU, so the default is one)."""
    _JOBS.set_parallel(req.parallel)
    ana_settings.save({"analysis_parallel": req.parallel})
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


class ImportResultsPreviewReq(BaseModel):
    folder: str
    video_folder: str = ""
    test: str = ""


@app.post("/api/analysis/import-results/preview")
def analysis_import_results_preview(req: ImportResultsPreviewReq) -> dict[str, Any]:
    try:
        return ana_imp_res.preview_import(_project(), req.folder, req.video_folder, req.test)
    except ValueError as exc:
        raise _bad(exc) from exc


class ImportResultsReq(BaseModel):
    folder: str
    session: str
    test: str = ""
    video_folder: str = ""
    add_unknown: bool = True
    overwrite: bool = True


@app.post("/api/analysis/import-results")
def analysis_import_results(req: ImportResultsReq) -> dict[str, Any]:
    p = _project()
    try:
        res = ana_imp_res.import_folder(
            p,
            req.folder,
            req.session,
            test=req.test,
            video_folder=req.video_folder,
            add_unknown=req.add_unknown,
            overwrite=req.overwrite,
        )
    except ValueError as exc:
        raise _bad(exc) from exc
    audit.log(p.folder, "import_eredmeny", res)
    _BACKUP.touch()
    return {**res, "results": ana_inv.results(p), "project": _project_json(p)}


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


def _subject_folder(p: Project, folder: str) -> Path:
    try:
        return review.subject_folder(p, folder)
    except ValueError as exc:  # a folder outside the project's results: 400, not a server error
        raise _bad(exc) from exc


def _review_detail(p: Project, folder: str) -> dict[str, Any]:
    try:
        d = review.subject_detail(p, folder)
    except ValueError as exc:
        raise _bad(exc) from exc
    d["preview_state"] = _PREVIEWS.get(d["folder"], "")
    return d


@app.get("/api/review/agreement")
def review_agreement() -> dict[str, Any]:
    return agreement.compute(_project())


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
    types: dict[str, str] = Field(default_factory=dict)
    reviewer: str = ""
    blind: bool = False  # reviewed in blind mode (animal ID and session hidden)


@app.put("/api/review/subject")
def review_save(req: ReviewSave) -> dict[str, Any]:
    p = _project()
    try:
        review.save_decisions(
            p,
            req.folder,
            req.decisions,
            [a.model_dump() for a in req.added],
            _who(req.reviewer),
            req.types,
            req.blind,
        )
    except ValueError as exc:
        raise _bad(exc) from exc
    d = _review_detail(p, req.folder)
    audit.log(p.folder, "atnezes", {"animal": d["animal"], "test": d["test"], "session": d["session"], "summary": d["summary"],
                                    "blind": d.get("blind", False)},
              who=_who(req.reviewer), key=d["folder"])
    return d


@app.get("/api/review/threshold")
def review_threshold() -> dict[str, Any]:
    return thresholds.suggest(_project())


class ThresholdReq(BaseModel):
    depth_mm: Optional[float] = None
    depth_px: Optional[float] = None
    who: str = ""


@app.put("/api/review/threshold")
def review_threshold_set(req: ThresholdReq) -> dict[str, Any]:
    p = _project()
    try:
        data = thresholds.apply(p, req.depth_mm, req.depth_px, _who(req.who))
    except ValueError as exc:
        raise _bad(exc) from exc
    audit.log(p.folder, "kuszob", {"depth_mm": data.get("depth_mm"), "depth_px": data.get("depth_px")}, who=_who(req.who))
    return thresholds.suggest(p)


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


@app.get("/api/pose/models")
def pose_models_get() -> dict[str, Any]:
    with _LOCK:
        proj = _STATE["project"]
    eng = ana_engine.find_engine()
    eng_dir = eng.folder if eng else None
    pdir = proj.folder if proj else None
    custom_l = pose_mod.custom_model_setting("ladder")
    custom_h = pose_mod.custom_model_setting("hotpad")
    return {
        "active": {
            "ladder": pose_mod.resolve_model_info(eng_dir, "static", pdir),
            "hotpad": pose_mod.resolve_model_info(eng_dir, "hotpad", pdir),
        },
        "custom": {
            "ladder": str(custom_l) if custom_l else "",
            "hotpad": str(custom_h) if custom_h else "",
        },
        "recommended_dir": str(pose_mod.models_dir()),
        "discovered": pose_mod.discover_pose_models(pdir, eng_dir),
    }


class PoseModelReq(BaseModel):
    kind: str = "ladder"
    path: str = ""


@app.put("/api/pose/models")
def pose_models_put(req: PoseModelReq) -> dict[str, Any]:
    try:
        pose_mod.save_custom_model(req.kind, req.path)
    except ValueError as exc:
        raise _bad(exc) from exc
    return pose_models_get()


@app.get("/api/review/pose")
def review_pose(folder: str) -> dict[str, Any]:
    p = _project()
    f = _subject_folder(p, folder)
    return {**pose_mod.state(f), "runner": _POSE.status(str(f)), "batch": _POSE.batch_status()}


class PoseReq(BaseModel):
    folder: str
    start: float = Field(default=0.0, ge=0)
    end: float = Field(default=0.0, ge=0)
    runs_only: bool = False
    high_accuracy: bool = False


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
        _POSE.start(engine.python, engine.folder, f, Path(d["video"]), req.start, req.end,
                    runs_only=req.runs_only, high_accuracy=req.high_accuracy)
    except ValueError as exc:
        raise _bad(exc) from exc
    return {**pose_mod.state(f), "runner": _POSE.status(str(f)), "batch": _POSE.batch_status()}


class PoseBatchReq(BaseModel):
    folders: list[str] = Field(default_factory=list, max_length=500)
    runs_only: bool = False
    only_missing: bool = True
    high_accuracy: bool = False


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
        _POSE.start_batch(engine.python, engine.folder, items, runs_only=req.runs_only,
                          high_accuracy=req.high_accuracy)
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


class AIVerdictReq(BaseModel):
    folder: str
    event_ids: Optional[list[str]] = None
    only_open: bool = True
    confirm_upload: bool = False
    provider: Optional[str] = None
    model: Optional[str] = None
    base_url: Optional[str] = None


@app.get("/api/review/ai-verdict")
def review_ai_verdict_get(folder: str) -> dict[str, Any]:
    f = Path(_review_detail(_project(), folder)["folder"])
    return {"ai": ai_verdict.load(f), "compare": ai_verdict.compare(f)}


@app.post("/api/review/ai-verdict")
def review_ai_verdict(req: AIVerdictReq) -> dict[str, Any]:
    proj = _project()
    d = _review_detail(proj, req.folder)
    if not d["video"]:
        raise HTTPException(status_code=404, detail="A videó nem található")
    f = Path(d["folder"])
    try:
        res = ai_verdict.verify_events(
            f, Path(d["video"]), event_ids=req.event_ids, only_open=req.only_open, confirm_upload=req.confirm_upload,
            limit=6, project=proj, provider=req.provider, model=req.model, base_url=req.base_url,
        )
    except ai_verdict.ConsentRequired as exc:
        return {"needs_consent": True, "message": str(exc)}
    except ValueError as exc:
        raise _bad(exc) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"AI hiba: {exc}") from exc
    return {**res, "compare": ai_verdict.compare(f)}


@app.get("/api/review/local-model")
def review_local_model_status() -> dict[str, Any]:
    return local_model.status(_project())


@app.post("/api/review/local-model/train")
def review_local_model_train() -> dict[str, Any]:
    try:
        return local_model.train(_project())
    except ValueError as exc:
        raise _bad(exc) from exc


class AIAcceptReq(BaseModel):
    folder: str
    min_confidence: float = Field(default=0.75, ge=0.5, le=1.0)


@app.post("/api/review/ai-verdict/accept")
def review_ai_verdict_accept(req: AIAcceptReq) -> dict[str, Any]:
    p = _project()
    f = Path(_review_detail(p, req.folder)["folder"])
    new = ai_verdict.accept(f, req.min_confidence)["decisions"]
    if new:
        prev = review.load_decisions(f)
        merged = {**prev["decisions"], **new}
        review.save_decisions(p, str(f), merged, prev["added"], str(prev.get("reviewer") or "AI"),
                              types=prev["types"], blind=bool(prev.get("blind")))
        ai_verdict.mark_accepted(f, list(new))
    return {"accepted": len(new), "detail": _review_detail(p, str(f)), "compare": ai_verdict.compare(f)}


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
    f = _subject_folder(p, req.folder)
    xy = None if req.x is None or req.y is None else [req.x, req.y]
    try:
        fixes = pose_mod.save_fix(f, req.frame, req.point, xy, _who(req.who))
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
        except Exception as exc:  # noqa: BLE001 - e.g. FFmpeg cannot be started: never leave it "fut" for ever
            _PREVIEWS[key] = f"Az előnézet nem készült el: {exc}"

    _PREVIEWS[key] = "fut"
    threading.Thread(target=work, daemon=True).start()
    return _review_detail(p, req.folder)


class HotpadBeepScanReq(BaseModel):
    folder: str
    freq_min: float = Field(default=800.0, ge=100, le=7500)
    freq_max: float = Field(default=6000.0, ge=200, le=7900)
    min_snr_db: float = Field(default=12.0, ge=4, le=40)
    cutoff_s: float = Field(default=30.0, gt=0, le=600)


class HotpadBeepApplyReq(BaseModel):
    folder: str
    t_start: float = Field(ge=0)
    t_stop: float = Field(gt=0)
    cutoff_s: float = Field(default=30.0, gt=0, le=600)


@app.post("/api/review/hotpad/beeps")
async def review_hotpad_beeps(req: HotpadBeepScanReq) -> dict[str, Any]:
    p = _project()
    try:
        f = review.subject_folder(p, req.folder)
    except ValueError as exc:
        raise _bad(exc) from exc
    if review.subject_kind(f) != "hotpad":
        raise HTTPException(status_code=400, detail="A csippanás-keresés csak hotpad felvételhez érhető el")
    ev = review.load_events(f)
    video = review.find_video(f, ev["video_name"])
    if video is None:
        raise HTTPException(status_code=404, detail="A videó nem található")
    try:
        res = await asyncio.to_thread(
            hotpad_beep.detect_video_beeps,
            video, req.freq_min, req.freq_max, req.min_snr_db, req.cutoff_s,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    stem = hotpad_beep._safe_id(review.subject_stem(f))
    (f / f"egyed_{stem}{hotpad_beep.BEEP_CACHE_SUFFIX}").write_text(
        json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8",
    )
    return res


@app.put("/api/review/hotpad/beeps/apply")
def review_hotpad_beeps_apply(req: HotpadBeepApplyReq) -> dict[str, Any]:
    p = _project()
    try:
        f = review.subject_folder(p, req.folder)
    except ValueError as exc:
        raise _bad(exc) from exc
    if review.subject_kind(f) != "hotpad":
        raise HTTPException(status_code=400, detail="A csippanás-idő csak hotpad felvételre menthető")
    try:
        applied = hotpad_beep.apply_beep_times_to_subject(f, req.t_start, req.t_stop, req.cutoff_s)
    except ValueError as exc:
        raise _bad(exc) from exc
    review.save_hotpad_endpoint(
        p,
        req.folder,
        {
            "t_start": applied["t_start"],
            "t_end": applied["t_stop"],
            "raw_latency_s": applied["raw_latency_s"],
            "latency_s": applied["latency_s"],
            "cutoff_s": req.cutoff_s,
            "censored": applied["censored"],
            "source": applied["source"],
            "event_id": "",
            "event_code": "BEEP_STOP",
            "event_label": "Vég csippanás",
        },
    )
    audit.log(
        p.folder,
        "hotpad_csippanas",
        {"animal": review.subject_stem(f), "session": f.parent.name, **applied},
        key=str(f),
    )
    _BACKUP.touch()
    return {**_review_detail(p, req.folder), "beep_applied": applied}


class HotpadEndpointReq(BaseModel):
    folder: str
    t_start: float = Field(ge=0)
    t_end: Optional[float] = Field(default=None, ge=0)
    cutoff_s: float = Field(default=30.0, gt=0, le=600)
    censored: bool = False
    event_id: str = ""
    event_code: str = ""
    event_label: str = ""
    reviewer: str = ""


@app.put("/api/review/hotpad/endpoint")
def review_hotpad_endpoint(req: HotpadEndpointReq) -> dict[str, Any]:
    p = _project()
    try:
        f = review.subject_folder(p, req.folder)
    except ValueError as exc:
        raise _bad(exc) from exc
    if review.subject_kind(f) != "hotpad":
        raise HTTPException(status_code=400, detail="A mérés vége csak hotpad felvételre menthető")
    try:
        ep = hotpad_beep.apply_hotpad_endpoint_to_subject(
            f,
            req.t_start,
            t_end=req.t_end,
            cutoff_s=req.cutoff_s,
            censored=req.censored,
            event_id=req.event_id,
            event_code=req.event_code,
            event_label=req.event_label,
        )
    except ValueError as exc:
        raise _bad(exc) from exc
    review.save_hotpad_endpoint(p, req.folder, ep, confirm_event_id=req.event_id, reviewer=_who(req.reviewer))
    audit.log(
        p.folder,
        "hotpad_vegpont",
        {"animal": review.subject_stem(f), "session": f.parent.name, **ep},
        who=_who(req.reviewer),
        key=str(f),
    )
    _BACKUP.touch()
    return {**_review_detail(p, req.folder), "endpoint_applied": ep}


# ------------------------------------------------------------------------------------- statistics
_STATS = st_mod.StatsRunner()


def _stats_packages(e: Optional[ana_engine.Engine]) -> list[str]:
    if e is None:
        return list(st_mod.PACKAGES)
    # its own list: matplotlib is not among the analysis packages, so it was never reported missing here
    return _missing(e.python, {x: x for x in st_mod.PACKAGES})


@app.get("/api/stats")
def stats_state() -> dict[str, Any]:
    p = _project()
    e = ana_engine.find_engine()
    return {"overview": st_mod.overview(p), "columns": st_mod.animal_columns(p), "settings": st_mod.load_settings(p),
            "quantities": jr.load_quantities(p), "life_events": st_mod.life_events(p),
            "missing": _stats_packages(e), "runner": _STATS.status(), "results": st_mod.results(p)}


@app.get("/api/stats/quality-check")
def stats_quality_check() -> dict[str, Any]:
    p = _project()
    return st_qc.run_quality_check(p, _progress_matrix(p))


@app.get("/api/stats/rung-profile")
def stats_rung_profile(use_review: bool = True) -> dict[str, Any]:
    return st_rung.compute_rung_profile(_project(), use_review=use_review)


@app.get("/api/stats/rung-profile.csv")
def stats_rung_profile_csv(use_review: bool = True) -> Response:
    prof = st_rung.compute_rung_profile(_project(), use_review=use_review)
    csv_txt = st_rung.rung_profile_csv(prof)
    return Response(
        csv_txt.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="letrafok_hoterkep.csv"'},
    )


@app.get("/api/stats/explore")
def stats_explore(
    use_review: bool = True,
    group_col: str = "Csoport",
    stat_test: str = "auto",
    baseline: str = "",
    compare: str = "",
) -> dict[str, Any]:
    return st_exp.explore(
        _project(),
        use_review=use_review,
        group_col=group_col,
        stat_test=stat_test if stat_test in ("auto", "parametric", "nonparametric") else "auto",
        baseline=baseline,
        compare=compare,
    )


@app.get("/api/stats/explore.csv")
def stats_explore_csv(
    use_review: bool = True,
    group_col: str = "Csoport",
    stat_test: str = "auto",
    baseline: str = "",
    compare: str = "",
) -> Response:
    data = st_exp.explore(
        _project(),
        use_review=use_review,
        group_col=group_col,
        stat_test=stat_test if stat_test in ("auto", "parametric", "nonparametric") else "auto",
        baseline=baseline,
        compare=compare,
    )
    csv_txt = "\ufeff" + st_exp.explore_csv(data)
    return Response(
        csv_txt.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="osszehasonlitas_valtozas.csv"'},
    )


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
        d = jr.save_day(p, req.date, req.values, _who(req.recorder))
    except ValueError as exc:
        raise _bad(exc) from exc
    audit.log(p.folder, "naplo", {"date": d["date"], "cells": sum(len(v) for v in d["values"].values())},
              who=_who(req.recorder), key=d["date"])
    return d


class ParseReq(BaseModel):
    text: str = Field(max_length=500)


@app.post("/api/journal/parse")
def journal_parse(req: ParseReq) -> dict[str, Any]:
    """Understands a dictated line ("13-as állat 14,34 érték, 20 tömeg"); saves nothing."""
    return jr.parse_dictation(_project(), req.text)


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
def _who(given: str = "") -> str:
    """Who is doing it: the name sent with the request, else the active profile (else the computer's account name)."""
    return (given or "").strip() or audit.user_name()


@app.get("/api/audit")
def audit_state() -> dict[str, Any]:
    p = _project()
    ev = audit.read(p.folder)
    rows = [{"time": e.get("time", ""), "first_time": e.get("first_time", ""), "action": e.get("action", ""),
             "label": audit.ACTIONS.get(e.get("action", ""), e.get("action", "")), "who": e.get("who", ""),
             "studio": e.get("studio", ""), "engine": e.get("engine", ""), "text": audit.summary_text(e), "details": e.get("details", {})}
            for e in reversed(ev)]
    return {"events": rows, "user_name": profiles.active(), "default_user": audit.user_name(),
            "environment": audit.environment(), "actions": audit.ACTIONS}


class UserReq(BaseModel):
    name: str = Field(default="", max_length=60)


@app.put("/api/audit/user")
def audit_user(req: UserReq) -> dict[str, Any]:
    # older clients: a typed name is the same as picking a profile of that name
    profiles.add(req.name) if req.name.strip() else profiles.set_active("")
    return {"user_name": profiles.active(), "default_user": audit.user_name()}


# ------------------------------------------------------------------------------------- profiles
# Per-computer list of people who work with the program. Browser and phone app both read and set the same list.
def _profiles_json() -> dict[str, Any]:
    return profiles.listing() | {"default_user": audit.user_name()}


@app.get("/api/profiles")
def profiles_get() -> dict[str, Any]:
    return _profiles_json()


class ProfileReq(BaseModel):
    name: str = Field(default="", max_length=60)
    activate: bool = True


@app.post("/api/profiles")
def profiles_add(req: ProfileReq) -> dict[str, Any]:
    try:
        profiles.add(req.name, req.activate)
    except ValueError as exc:
        raise _bad(exc) from exc
    return _profiles_json()


@app.put("/api/profiles/active")
def profiles_set_active(req: ProfileReq) -> dict[str, Any]:
    try:
        profiles.set_active(req.name)
    except ValueError as exc:
        raise _bad(exc) from exc
    return _profiles_json()


@app.post("/api/profiles/delete")
def profiles_delete(req: ProfileReq) -> dict[str, Any]:
    profiles.remove(req.name)
    return _profiles_json()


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
    missing = _missing(e.python, ex_mod.PACKAGES) if e else list(ex_mod.PACKAGES.values())
    return {"missing": missing, "runner": _EXPORT.status(), "files": ex_mod.files(p)}


class OriginExportOpts(BaseModel):
    plots: list[str] = Field(default_factory=lambda: ["line_err"])
    summary: str = "mean_sem"
    stat_test: str = "auto"
    include_individual: bool = True
    include_stats_table: bool = True
    include_script: bool = True


class ExportReq(BaseModel):
    formats: list[str] = Field(default_factory=list)
    figure_formats: list[str] = Field(default_factory=lambda: ["svg", "pdf", "png"])
    use_review: bool = True
    width_mm: float = 85
    font_pt: float = 8
    origin: Optional[OriginExportOpts] = None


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
    miss = _missing(e.python, need, refresh=True) if need else []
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


@app.get("/api/export/bundle")
def export_bundle() -> FileResponse:
    p = _project()
    try:
        tmp = ex_mod.bundle(p)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    name = f"{p.code}_export_{dt.date.today().isoformat()}.zip"
    return FileResponse(tmp, media_type="application/zip", filename=name, content_disposition_type="attachment",
                        background=BackgroundTask(tmp.unlink, missing_ok=True))


@app.get("/api/export/file")
def export_file(name: str) -> FileResponse:
    try:
        f = ex_mod.export_file(_project(), name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    media = {".png": "image/png", ".pdf": "application/pdf", ".svg": "image/svg+xml", ".csv": "text/csv",
             ".ogs": "text/plain; charset=utf-8",
             ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}.get(f.suffix.lower(), "application/octet-stream")
    return FileResponse(f, media_type=media, filename=f.name,
                        content_disposition_type="inline" if f.suffix.lower() in (".png", ".svg", ".pdf") else "attachment")
