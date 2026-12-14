"""Audit log (protocol) endpoints."""

from __future__ import annotations

import json
from typing import Any

from fastapi import Response
from pydantic import BaseModel, Field

from ..core import audit
from ..core import settings as ana_settings
from ..core.naming import clean_part
from .base import ApiArea


class UserReq(BaseModel):
    name: str = Field(default="", max_length=60)


class AuditApi(ApiArea):
    def register(self) -> None:
        self.route("/api/audit", self.state, "GET")
        self.route("/api/audit/user", self.set_user, "PUT")
        self.route("/api/audit/methods", self.methods, "GET")
        self.route("/api/audit/export.csv", self.export_csv, "GET")

    def state(self) -> dict[str, Any]:
        p = self.ctx.project()
        ev = audit.read(p.folder)
        rows = [{"time": e.get("time", ""), "first_time": e.get("first_time", ""), "action": e.get("action", ""),
                 "label": audit.ACTIONS.get(e.get("action", ""), e.get("action", "")), "who": e.get("who", ""),
                 "studio": e.get("studio", ""), "engine": e.get("engine", ""), "text": audit.summary_text(e), "details": e.get("details", {})}
                for e in reversed(ev)]
        return {"events": rows, "user_name": str(ana_settings.load().get("user_name") or ""), "default_user": audit.user_name(),
                "environment": audit.environment(), "actions": audit.ACTIONS}

    def set_user(self, req: UserReq) -> dict[str, Any]:
        ana_settings.save({"user_name": req.name.strip()})
        return {"user_name": req.name.strip(), "default_user": audit.user_name()}

    def methods(self, lang: str = "en") -> dict[str, Any]:
        return {"text": audit.methods_text(self.ctx.project().folder, "hu" if lang == "hu" else "en")}

    def export_csv(self) -> Response:
        p = self.ctx.project()
        lines = ["Ido;Muvelet;Ki;Studio;Motor;Osszefoglalo;Reszletek"]
        for e in audit.read(p.folder):
            cells = [e.get("time", ""), audit.ACTIONS.get(e.get("action", ""), e.get("action", "")), e.get("who", ""), e.get("studio", ""),
                     e.get("engine", ""), audit.summary_text(e), json.dumps(e.get("details", {}), ensure_ascii=False)]
            lines.append(";".join('"' + str(c).replace('"', '""') + '"' for c in cells))
        return Response(content=("﻿" + "\n".join(lines) + "\n").encode("utf-8"), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{clean_part(p.code) or "projekt"}_jegyzokonyv.csv"'})
