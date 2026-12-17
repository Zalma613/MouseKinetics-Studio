"""MouseKinetics Studio – local FastAPI backend. Listens on 127.0.0.1 only (Wi-Fi mode: see core/netguard.py).

This module only puts the application together: every area of the HTTP API is a class in
``mousekinetics/api/`` (see ``api/base.py``). ``create_app()`` builds a complete, independent application
(the launcher makes one, every test makes its own); importing this module creates nothing. The shared objects
of an application are on ``app.state.studio``."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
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
from .api.record import RecordApi
from .api.review import ReviewApi
from .api.stats import StatsApi
from .api.update import UpdateApi
from .api.videos import VideosApi
from .core import backup as bk
from .core import netguard
from .core import updater as upd_mod

PKG_DIR = Path(__file__).resolve().parent
STATIC_DIR = PKG_DIR / "static"
BRAND_DIR = PKG_DIR / "assets" / "logo"


def create_app(on_shutdown: Optional[Callable[[], None]] = None) -> FastAPI:
    """Build the whole application. ``on_shutdown`` is the launcher's hook for the restart after an update."""
    app = FastAPI(title="MouseKinetics Studio", version=__version__)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    app.mount("/brand", StaticFiles(directory=str(BRAND_DIR)), name="brand")

    updater = upd_mod.UpdateManager(current_version=__version__, on_shutdown=on_shutdown)

    # -------------------------------------------------------------------- shared objects
    ctx = AppContext()
    calib = CalibApi(ctx)
    jobs_busy: list[Callable[[], bool]] = [lambda: False]  # filled in once the analysis area exists
    backup = bk.BackupService(ctx.current_project, busy=lambda: jobs_busy[0]())

    def start_backup() -> None:
        if not os.environ.get("MKS_BACKUP_OFF"):  # the tests switch the timer off
            backup.start()
        backup.touch()

    @app.middleware("http")
    async def _backup_after_changes(request: Request, call_next):
        response = await call_next(request)
        if request.method != "GET" and request.url.path.startswith("/api/") and response.status_code < 400 \
                and not request.url.path.startswith(("/api/backup", "/api/update")):
            backup.touch()  # copied a few seconds later, once things are quiet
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

    # -------------------------------------------------------------------- the API areas
    analysis = AnalysisApi(ctx, backup.touch, calib.setup, ctx.project_json)
    jobs_busy[0] = lambda: analysis.jobs.busy()
    videos = VideosApi(ctx)
    record = RecordApi(ctx, analysis, videos, calib.setup)
    project = ProjectApi(ctx, analysis, record, start_backup)
    stats = StatsApi(ctx, analysis.missing, project.progress_matrix)
    export = ExportApi(ctx, analysis.missing)
    update = UpdateApi(ctx, updater, analysis, record)

    for area in (
        PagesApi(ctx, STATIC_DIR), project, PrepApi(ctx), BackupApi(ctx, backup, record, start_backup), DialogApi(ctx),
        calib, record, analysis, videos, ReviewApi(ctx, backup.touch), stats, export,
        JournalApi(ctx), AuditApi(ctx), update,
    ):
        app.include_router(area.router)

    app.state.studio = SimpleNamespace(
        ctx=ctx, calib=calib, backup=backup, analysis=analysis, videos=videos, record=record, project=project,
        stats=stats, export=export, update=update, updater=updater,
    )
    return app
