"""One fresh, independent application per test: ``make_app_module()`` returns an object with the names the tests use
(``.app``, ``._STATE``, ``._JOBS`` ...), all taken from the application that ``create_app()`` just built."""

from __future__ import annotations

import os
import threading
from types import SimpleNamespace

os.environ.setdefault("MKS_TESTING", "1")  # lets the test client's names count as this computer (core/netguard.py)

from mousekinetics.api.record import CameraReq
from mousekinetics.app import create_app
from mousekinetics.modules.analysis import engine as ana_engine


def make_app_module() -> SimpleNamespace:
    app = create_app()
    s = app.state.studio
    return SimpleNamespace(
        app=app, studio=s, _STATE=s.ctx.state, _CTX=s.ctx, _project=s.ctx.project, _setup=s.calib.setup, _JOBS=s.analysis.jobs,
        _STATS=s.stats.runner, _STATS_API=s.stats, _EXPORT=s.export.runner, _PHONE=s.record.phone, _RECORD=s.record,
        _release_camera=s.record.release_camera, _INSTALLER=s.analysis.installer, _missing=s.analysis.missing,
        _PKG_CACHE=s.analysis._pkg_cache, _UPDATE_API=s.update, CameraReq=CameraReq, ana_engine=ana_engine,
        threading=threading,
    )
