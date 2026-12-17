"""Journal (daily measurements) endpoints."""

from __future__ import annotations

from typing import Any, Optional

from fastapi import Response
from pydantic import BaseModel, Field

from ..core import audit
from ..core.naming import clean_part
from ..core.project import Project
from ..modules.journal import journal as jr
from .base import ApiArea


class Quantity(BaseModel):
    key: str = ""
    name: str
    unit: str = ""
    min: Optional[float] = None
    max: Optional[float] = None
    change_pct: Optional[float] = None


class QuantitiesReq(BaseModel):
    quantities: list[Quantity] = Field(max_length=30)


class DayReq(BaseModel):
    date: str
    values: dict[str, dict[str, Optional[str]]] = Field(default_factory=dict)
    recorder: str = ""


class MigrateItem(BaseModel):
    column: str = Field(max_length=80)
    quantity: str = Field(max_length=80)
    date: str = Field(max_length=10)


class MigrateReq(BaseModel):
    items: list[MigrateItem] = Field(max_length=40)
    recorder: str = ""


class ParseReq(BaseModel):
    text: str = Field(max_length=500)


class JournalApi(ApiArea):
    def register(self) -> None:
        self.route("/api/journal", self.state, "GET")
        self.route("/api/journal/quantities", self.quantities, "PUT")
        self.route("/api/journal/day", self.day, "GET")
        self.route("/api/journal/day", self.save_day, "PUT")
        self.route("/api/journal/parse", self.parse, "POST")
        self.route("/api/journal/migrate-preview", self.migrate_preview, "GET")
        self.route("/api/journal/migrate", self.migrate, "POST")
        self.route("/api/journal/series", self.series, "GET")
        self.route("/api/journal/export.csv", self.export_csv, "GET")

    @staticmethod
    def _json(p: Project) -> dict[str, Any]:
        return {"quantities": jr.load_quantities(p), "animals": jr.animals(p), "dates": jr.dates(p)}

    def state(self) -> dict[str, Any]:
        return self._json(self.ctx.project())

    def quantities(self, req: QuantitiesReq) -> dict[str, Any]:
        p = self.ctx.project()
        try:
            jr.save_quantities(p, [q.model_dump() for q in req.quantities])
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        return self._json(p)

    def day(self, date: str) -> dict[str, Any]:
        try:
            return jr.day(self.ctx.project(), date)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc

    def migrate_preview(self) -> dict[str, Any]:
        return {"columns": jr.migratable_columns(self.ctx.project())}

    def migrate(self, req: MigrateReq) -> dict[str, Any]:
        p = self.ctx.project()
        try:
            res = jr.migrate_columns(p, [i.model_dump() for i in req.items], audit.who(req.recorder))
        except (ValueError, OSError) as exc:
            raise self.ctx.bad(exc) from exc
        audit.log(p.folder, "naplo", {"migrated_columns": len(req.items), **res}, who=audit.who(req.recorder), key="migrate")
        return {**res, "columns": jr.migratable_columns(p)}

    def save_day(self, req: DayReq) -> dict[str, Any]:
        p = self.ctx.project()
        try:
            d = jr.save_day(p, req.date, req.values, audit.who(req.recorder))
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        audit.log(p.folder, "naplo", {"date": d["date"], "cells": sum(len(v) for v in d["values"].values())},
                  who=audit.who(req.recorder), key=d["date"])
        return d

    def parse(self, req: ParseReq) -> dict[str, Any]:
        """Understands a dictated line ("13-as állat 14,34 érték, 20 tömeg"); saves nothing."""
        return jr.parse_dictation(self.ctx.project(), req.text)

    def series(self, q: str) -> dict[str, Any]:
        try:
            return jr.series(self.ctx.project(), q)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc

    def export_csv(self) -> Response:
        p = self.ctx.project()
        return Response(content=jr.export_wide(p).encode("utf-8"), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{clean_part(p.code) or "projekt"}_naplo.csv"'})
