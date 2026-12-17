"""MouseKinetics Studio – local FastAPI backend. Listens on 127.0.0.1 only (Wi-Fi mode: see core/netguard.py).

This module only puts the application together: every area of the HTTP API is a class in
``mousekinetics/api/`` (see ``api/base.py``); the names below that start with an underscore are
shortcuts to their shared objects, kept for the launcher and the tests."""

from __future__ import annotations

import os
import threading  # noqa: F401 - the tests reach it as app.threading
from pathlib import Path
from typing import Callable, Optional

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles

from . import __version__
from .api.analysis import AnalysisApi
from .api.audit import AuditApi
from .api.backup import BackupApi
from .api.calib import CalibApi
from .api.context import AppContext
from .api.dialogs import DialogApi
from .api.export import ExportApi
from .api.journal import JournalApi
from .api.pages import PagesApi
from .api.prep import PrepApi
from .api.project import ProjectApi
from .api.record import (  # noqa: F401 - CameraReq is used by the tests
    CameraReq,
    RecordApi,
)
from .api.review import ReviewApi
from .api.stats import StatsApi
from .api.update import UpdateApi
from .api.videos import VideosApi
from .core import backup as bk
from .core import netguard
from .core import updater as upd_mod
from .modules.analysis import (
    engine as ana_engine,  # noqa: F401 - the tests patch it through app.ana_engine
)

PKG_DIR = Path(__file__).resolve().parent
STATIC_DIR = PKG_DIR / "static"
BRAND_DIR = PKG_DIR / "assets" / "logo"

app = FastAPI(title="MouseKinetics Studio", version=__version__)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/brand", StaticFiles(directory=str(BRAND_DIR)), name="brand")

_SHUTDOWN_CB: Optional[Callable[[], None]] = None


def set_shutdown_callback(cb: Optional[Callable[[], None]]) -> None:
    """Register the launcher's shutdown hook for seamless app restart after updates."""
    global _SHUTDOWN_CB  # noqa: PLW0603
    _SHUTDOWN_CB = cb


def _trigger_shutdown() -> None:
    if _SHUTDOWN_CB is not None:
        _SHUTDOWN_CB()


_UPDATER = upd_mod.UpdateManager(current_version=__version__, on_shutdown=_trigger_shutdown)

# ------------------------------------------------------------------------ shared objects
_CTX = AppContext()
_STATE = _CTX.state  # the open project; the tests reset it through this name
_project = _CTX.project

_CALIB = CalibApi(_CTX)
_setup = _CALIB.setup  # the analysis jobs and the recording area use it too

_BACKUP = bk.BackupService(_CTX.current_project, busy=lambda: _JOBS.busy())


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


# the outermost layer: Host/Origin checks and, for other computers, the pairing token and the phone-only paths
app.add_middleware(netguard.NetGuard)

# ------------------------------------------------------------------------ the API areas
_ANALYSIS = AnalysisApi(_CTX, _BACKUP.touch, _setup, _CTX.project_json)
_VIDEOS = VideosApi(_CTX)
_RECORD = RecordApi(_CTX, _ANALYSIS, _VIDEOS, _setup)
_PROJECT = ProjectApi(_CTX, _ANALYSIS, _RECORD, _start_backup)
_STATS_API = StatsApi(_CTX, _ANALYSIS.missing, _PROJECT.progress_matrix)
_EXPORT_API = ExportApi(_CTX, _ANALYSIS.missing)
_UPDATE_API = UpdateApi(_CTX, _UPDATER, _ANALYSIS, _RECORD)

for _area in (
    PagesApi(_CTX, STATIC_DIR), _PROJECT, PrepApi(_CTX), BackupApi(_CTX, _BACKUP, _RECORD, _start_backup), DialogApi(_CTX),
    _CALIB, _RECORD, _ANALYSIS, _VIDEOS, ReviewApi(_CTX, _BACKUP.touch), _STATS_API, _EXPORT_API,
    JournalApi(_CTX), AuditApi(_CTX), _UPDATE_API,
):
    app.include_router(_area.router)

# ------------------------------------------------ shortcuts used by the tests (same objects)
_JOBS = _ANALYSIS.jobs
_INSTALLER = _ANALYSIS.installer
_missing = _ANALYSIS.missing
_PKG_CACHE = _ANALYSIS._pkg_cache
_STATS = _STATS_API.runner
_EXPORT = _EXPORT_API.runner
_PHONE = _RECORD.phone
_release_camera = _RECORD.release_camera
