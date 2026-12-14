"""Audit log (protocol) endpoints."""

from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException, Response
from pydantic import BaseModel, Field

from ..core import audit
from ..core import profiles
from ..core.naming import clean_part
from .base import ApiArea


class UserReq(BaseModel):
    name: str = Field(default="", max_length=60)


class ProfileReq(BaseModel):
    name: str = Field(default="", max_length=60)
    activate: bool = True


class AuditApi(ApiArea):
    def register(self) -> None:
        self.route("/api/profiles", self.profiles_get, "GET")
        self.route("/api/profiles", self.profiles_add, "POST")
        self.route("/api/profiles/active", self.profiles_set_active, "PUT")
        self.route("/api/profiles/delete", self.profiles_delete, "POST")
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
        return {"events": rows, "user_name": profiles.active(), "default_user": audit.user_name(),
                "environment": audit.environment(), "actions": audit.ACTIONS}

    def set_user(self, req: UserReq) -> dict[str, Any]:
        # older clients: a typed name is the same as picking a profile of that name
        profiles.add(req.name) if req.name.strip() else profiles.set_active("")
        return {"user_name": profiles.active(), "default_user": audit.user_name()}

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

    # Per-computer list of people who work with the program. Browser and phone app read and set the same list.
    @staticmethod
    def _profiles_json() -> dict[str, Any]:
        return profiles.listing() | {"default_user": audit.user_name()}

    def profiles_get(self) -> dict[str, Any]:
        return self._profiles_json()

    def profiles_add(self, req: ProfileReq) -> dict[str, Any]:
        try:
            profiles.add(req.name, req.activate)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return self._profiles_json()

    def profiles_set_active(self, req: ProfileReq) -> dict[str, Any]:
        try:
            profiles.set_active(req.name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return self._profiles_json()

    def profiles_delete(self, req: ProfileReq) -> dict[str, Any]:
        profiles.remove(req.name)
        return self._profiles_json()
