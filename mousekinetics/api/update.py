"""Update endpoints: status, check and install."""

from __future__ import annotations

import asyncio
from typing import Any, Optional

from fastapi import HTTPException
from pydantic import BaseModel

from ..core import updater as upd_mod
from .analysis import AnalysisApi
from .base import ApiArea
from .context import AppContext
from .record import RecordApi


class CheckUpdateReq(BaseModel):
    force: bool = False


class UpdateApi(ApiArea):
    def __init__(self, ctx: AppContext, updater: upd_mod.UpdateManager, analysis: AnalysisApi, record: RecordApi) -> None:
        self.updater = updater
        self._analysis = analysis
        self._record = record
        super().__init__(ctx)

    def register(self) -> None:
        self.route("/api/update/status", self.update_status, "GET")
        self.route("/api/update/check", self.update_check, "POST")
        self.route("/api/update/install", self.update_install, "POST")

    def update_status(self) -> dict[str, Any]:
        return self.updater.status()

    async def update_check(self, req: Optional[CheckUpdateReq] = None, force: bool = False) -> dict[str, Any]:
        do_force = force or bool(req and req.force)
        return await asyncio.to_thread(self.updater.check, do_force)

    def update_install(self) -> dict[str, Any]:
        if self._analysis.jobs.busy():
            raise HTTPException(status_code=409, detail="Előbb fejezd be a futó felvételt vagy elemzést")
        r = self._record.rec_state.get("recorder")
        if r is not None and r.status().get("state") == "recording":
            raise HTTPException(status_code=409, detail="Előbb fejezd be a futó felvételt vagy elemzést")
        try:
            return self.updater.start_install()
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
