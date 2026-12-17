"""Export endpoints: figures, tables and the ZIP bundle."""

from __future__ import annotations

import datetime as dt
from typing import Any, Callable, Optional

from fastapi import HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from ..modules.analysis import engine as ana_engine
from ..modules.analysis import inventory as ana_inv
from ..modules.export import export as ex_mod
from .base import ApiArea
from .context import AppContext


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


class ExportApi(ApiArea):
    def __init__(self, ctx: AppContext, missing: Callable[..., list[str]]) -> None:
        self._missing = missing
        self.runner = ex_mod.ExportRunner()
        super().__init__(ctx)

    def register(self) -> None:
        self.route("/api/export", self.export_state, "GET")
        self.route("/api/export/run", self.export_run, "POST")
        self.route("/api/export/status", self.export_status, "GET")
        self.route("/api/export/bundle", self.export_bundle, "GET")
        self.route("/api/export/file", self.export_file, "GET")

    def export_state(self) -> dict[str, Any]:
        p = self.ctx.project()
        e = ana_engine.find_engine()
        missing = self._missing(e.python, ex_mod.PACKAGES) if e else list(ex_mod.PACKAGES.values())
        return {"missing": missing, "runner": self.runner.status(), "files": ex_mod.files(p),
                "source_issues": ana_inv.source_issues(p)}

    def export_run(self, req: ExportReq) -> dict[str, Any]:
        p = self.ctx.project()
        s = ex_mod.clean_settings(req.model_dump())
        if not s["formats"]:
            raise HTTPException(status_code=400, detail="Válassz legalább egy formátumot")
        e = ana_engine.find_engine()
        if e is None:
            raise HTTPException(status_code=409, detail="Nem található a beépített motor")
        need = {k: v for k, v in ex_mod.PACKAGES.items() if (k == "openpyxl" and "excel" in s["formats"])
                or (k == "matplotlib" and "figures" in s["formats"])}
        miss = self._missing(e.python, need, refresh=True) if need else []
        if miss:
            raise HTTPException(status_code=409, detail=f"Hiányzó csomag: {', '.join(miss)}. Az Elemzés lépésben telepíthető.")
        try:
            self.runner.start(e.python, p, s)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"runner": self.runner.status()}

    def export_status(self) -> dict[str, Any]:
        st = self.runner.status()
        out: dict[str, Any] = {"runner": st}
        if st["state"] != "fut":
            out["files"] = ex_mod.files(self.ctx.project())
        return out

    def export_bundle(self) -> FileResponse:
        p = self.ctx.project()
        try:
            tmp = ex_mod.bundle(p)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        name = f"{p.code}_export_{dt.date.today().isoformat()}.zip"
        return FileResponse(tmp, media_type="application/zip", filename=name, content_disposition_type="attachment",
                            background=BackgroundTask(tmp.unlink, missing_ok=True))

    def export_file(self, name: str) -> FileResponse:
        try:
            f = ex_mod.export_file(self.ctx.project(), name)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        media = {".png": "image/png", ".pdf": "application/pdf", ".svg": "image/svg+xml", ".csv": "text/csv",
                 ".ogs": "text/plain; charset=utf-8",
                 ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}.get(f.suffix.lower(), "application/octet-stream")
        return FileResponse(f, media_type=media, filename=f.name,
                            content_disposition_type="inline" if f.suffix.lower() in (".png", ".svg", ".pdf") else "attachment")
