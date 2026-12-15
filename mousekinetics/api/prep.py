"""Preparation endpoints: ID cards, ArUco sheets, file names."""

from __future__ import annotations

import datetime as dt
from typing import Any, Optional

from fastapi import HTTPException, Response
from pydantic import BaseModel, Field

from ..core.animals import active_on, included
from ..core.naming import RecordingName, clean_part, parse_filename
from ..modules.prep.aruco_sheet import (
    DICTIONARIES,
    PRESETS,
    aruco_sheet_pdf,
    marker_svg,
)
from ..modules.prep.qr_cards import Card, card_svg, id_cards_pdf
from .base import ApiArea


class CardsReq(BaseModel):
    test: str
    session: str
    animals: Optional[list[str]] = None  # None = every included animal
    copies: int = Field(default=1, ge=1, le=5)
    size: str = "compact"


class ArucoReq(BaseModel):
    preset: Optional[str] = None
    ids: Optional[list[int]] = None
    dictionary: str = "DICT_4X4_50"
    size_mm: float = 25.0
    quiet_mm: float = 5.0


class NameReq(BaseModel):
    test: str
    session: str
    animal: str
    trial: int = Field(default=1, ge=1, le=99)
    ext: str = "MOV"


class PrepApi(ApiArea):
    def register(self) -> None:
        self.route("/api/prep/idcards.pdf", self.idcards, "POST")
        self.route("/api/prep/aruco.pdf", self.aruco, "POST")
        self.route("/api/prep/filename", self.filename, "POST")
        self.route("/api/prep/card-preview.svg", self.card_preview, "GET")
        self.route("/api/prep/aruco-preview.svg", self.aruco_preview, "GET")

    def idcards(self, req: CardsReq) -> Response:
        p = self.ctx.project()
        s = self.ctx.session_or_400(p, req.session)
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
            raise self.ctx.bad(exc) from exc
        fname = f"id_kartyak_{p.code}_{clean_part(req.test)}_{s.key}.pdf"
        return Response(content=pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{fname}"'})

    def aruco(self, req: ArucoReq) -> Response:
        if req.ids:
            ids, title = req.ids, "ArUco markers"
        elif req.preset in PRESETS:
            ids, title = PRESETS[req.preset]["ids"], f"ArUco markers – {PRESETS[req.preset]['pdf_label']}"
        else:
            raise HTTPException(status_code=400, detail="Válassz készletet, vagy adj meg azonosítókat")
        try:
            pdf = aruco_sheet_pdf(ids, req.dictionary, req.size_mm, req.quiet_mm, title=title)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        return Response(content=pdf, media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="aruco_{req.preset or "custom"}_{req.size_mm:g}mm.pdf"'})

    def filename(self, req: NameReq) -> dict[str, Any]:
        p = self.ctx.project()
        s = self.ctx.session_or_400(p, req.session)
        try:
            name = RecordingName(p.code, req.test, s.key, req.animal, req.trial, req.ext).filename()
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        return {"filename": name, "parsed": parse_filename(name).__dict__}

    def card_preview(self, animal: str = "A1", group: str = "", test: str = "", session: str = "") -> Response:
        p = self.ctx.state.get("project")
        code = p.code if p else "EXP1"
        s = p.session(session) if (p and session) else None
        date = s.date if (s and s.date) else dt.date.today().isoformat()
        svg = card_svg(Card(animal=animal[:24] or "A1", group=group[:40], test=clean_part(test),
                            time=s.key if s else clean_part(session), round=code, date=date,
                            time_label=s.name if s else session))
        return Response(content=svg, media_type="image/svg+xml")

    def aruco_preview(self, marker_id: int = 0, dictionary: str = "DICT_4X4_50") -> Response:
        if dictionary not in DICTIONARIES:
            raise HTTPException(status_code=400, detail="Ismeretlen szótár")
        try:
            svg = marker_svg(dictionary, marker_id)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        return Response(content=svg, media_type="image/svg+xml")
