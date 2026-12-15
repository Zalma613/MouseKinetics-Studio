"""Calibration endpoints: ladder set-up, camera view fit, lens profiles."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Response
from pydantic import BaseModel, Field

from ..core import audit
from ..core.project import CALIB_DIR, LADDER_MODEL_FILE, Project
from ..modules.calib import calibrate as calib
from ..modules.calib import layout as layout_mod
from ..modules.calib import lens as lens_mod
from ..modules.prep.qr_cards import Card
from .base import ApiArea

DEFAULT_MODEL = Path(__file__).resolve().parent.parent / "assets" / "ladder_model_default.json"


class MarkerIn(BaseModel):
    id: int = Field(ge=0, le=999)
    x_mm: float
    y_mm: float
    rot: int = Field(default=0, ge=0, lt=360)


class SetupReq(BaseModel):
    dictionary: str = "DICT_4X4_50"
    marker_size_mm: float = 25.0
    markers: list[MarkerIn] = Field(default_factory=list)


class PathReq(BaseModel):
    path: str


class FrameReq(BaseModel):
    path: str
    t_s: float = 0.0


class SaveReq(FrameReq):
    check_drift: bool = True


class PointsReq(BaseModel):
    points: dict[str, tuple[float, float]]  # "S", "E" and "m<ID>" -> picture pixels


class MeasureIn(BaseModel):
    a: str
    b: str
    mm: float


class LayoutReq(PointsReq):
    width: int = 0
    height: int = 0
    measures: list[MeasureIn]
    corners: dict[str, list[list[float]]] = Field(default_factory=dict)  # "m<ID>" -> 4 detected corners (picture px)


class CalibApi(ApiArea):
    def register(self) -> None:
        self.route("/api/calib", self.get, "GET")
        self.route("/api/calib/setup", self.put_setup, "PUT")
        self.route("/api/calib/model", self.set_model, "POST")
        self.route("/api/calib/video", self.video, "POST")
        self.route("/api/calib/detect", self.detect, "POST")
        self.route("/api/calib/frame.jpg", self.frame, "GET")
        self.route("/api/calib/drift", self.drift, "POST")
        self.route("/api/calib/save", self.save, "POST")
        self.route("/api/calib/markers_px", self.markers_px, "POST")
        self.route("/api/calib/layout/pairs", self.layout_pairs, "POST")
        self.route("/api/calib/layout", self.layout, "POST")
        self.route("/api/calib/lens/board.pdf", self.lens_board, "POST")
        self.route("/api/calib/lens", self.lens, "POST")
        self.route("/api/calib/lens", self.lens_remove, "DELETE")

    # ------------------------------------------------------------------ helpers (also used by other areas)
    @staticmethod
    def ladder_model(p: Project) -> tuple[dict[str, Any], str]:
        own = p.folder / LADDER_MODEL_FILE
        if own.is_file():
            return calib.validate_model(json.loads(own.read_text(encoding="utf-8"))), "projekt"
        return calib.validate_model(json.loads(DEFAULT_MODEL.read_text(encoding="utf-8"))), "alapértelmezett"

    def setup(self, p: Project) -> calib.LadderSetup:
        model, _ = self.ladder_model(p)
        setup = calib.LadderSetup.from_json(p.ladder, model) if p.ladder else calib.LadderSetup.default(model)
        setup.lenses = lens_mod.load(p.folder / CALIB_DIR)
        return setup

    def _json(self, p: Project) -> dict[str, Any]:
        model, source = self.ladder_model(p)
        setup = self.setup(p)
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

    @staticmethod
    def _video_path(path: str) -> Path:
        vp = Path(path).expanduser()
        if not vp.is_file():
            raise HTTPException(status_code=400, detail=f"Nincs ilyen videó: {vp.name or path}")
        if vp.suffix.lower().lstrip(".") not in calib.VIDEO_EXTS:
            raise HTTPException(status_code=400, detail="Ez nem videófájl (mov, mp4, avi, mkv, mts)")
        return vp

    def _fit_at(self, p: Project, req: FrameReq):
        vp = self._video_path(req.path)
        setup = self.setup(p)
        try:
            frames, idx = calib.read_frames(vp, req.t_s)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        return vp, setup, frames[0], idx, calib.fit_frames(frames, setup)

    # ------------------------------------------------------------------ endpoints
    def get(self) -> dict[str, Any]:
        return self._json(self.ctx.project())

    def put_setup(self, req: SetupReq) -> dict[str, Any]:
        p = self.ctx.project()
        model, _ = self.ladder_model(p)
        setup = calib.LadderSetup(req.dictionary, req.marker_size_mm, [calib.MarkerPos(m.id, m.x_mm, m.y_mm, m.rot) for m in req.markers], model)
        try:
            calib.validate_setup(setup)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        p.ladder = setup.to_json()
        p.save()
        return self._json(p)

    def set_model(self, req: PathReq) -> dict[str, Any]:
        p = self.ctx.project()
        try:
            model = calib.validate_model(json.loads(Path(req.path).expanduser().read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            raise self.ctx.bad(exc if isinstance(exc, ValueError) else ValueError(f"a fájl nem olvasható: {Path(req.path).name}")) from exc
        (p.folder / LADDER_MODEL_FILE).write_text(json.dumps(model, ensure_ascii=False, indent=2), encoding="utf-8")
        return self._json(p)

    def video(self, req: PathReq) -> dict[str, Any]:
        self.ctx.project()
        vp = self._video_path(req.path)
        try:
            info = calib.video_info(vp)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        return {"video": info, "id_card": calib.scan_id_card(vp)}

    def detect(self, req: FrameReq) -> dict[str, Any]:
        p = self.ctx.project()
        _, _, _, idx, fit = self._fit_at(p, req)
        return {"frame_index": idx, "fit": fit.summary()}

    def frame(self, path: str, t_s: float = 0.0, overlay: bool = True) -> Response:
        p = self.ctx.project()
        _, setup, frame, _, fit = self._fit_at(p, FrameReq(path=path, t_s=t_s))
        img = calib.draw_overlay(frame, fit, setup) if overlay else frame
        return Response(content=calib.encode_jpeg(img), media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    def drift(self, req: FrameReq) -> dict[str, Any]:
        p = self.ctx.project()
        vp, setup, _, _, fit = self._fit_at(p, req)
        return calib.check_drift(vp, setup, fit)

    def save(self, req: SaveReq) -> dict[str, Any]:
        p = self.ctx.project()
        vp, setup, _, idx, fit = self._fit_at(p, req)
        if not fit.ok:
            raise HTTPException(status_code=400, detail=f"Nem menthető: {fit.message}")
        drift = calib.check_drift(vp, setup, fit) if req.check_drift else None
        scan = calib.scan_id_card(vp)
        card = Card(**scan["card"]) if scan.get("found") else None
        out = calib.save_calibration(p.folder / CALIB_DIR, calib.video_info(vp), req.t_s, idx, fit, setup, drift, card)
        audit.log(p.folder, "kalibracio", {"video": vp.name, "file": out.name, "rms_mm": fit.summary()["rms_mm"], "frame": idx})
        return {"file": out.name, "drift": drift, **self._json(p)}

    def markers_px(self, req: FrameReq) -> dict[str, Any]:
        """Where the markers are in the picture (video pixels): the places to draw the measuring lines between."""
        p = self.ctx.project()
        _, setup, frame, _, fit = self._fit_at(p, req)
        h, w = frame.shape[:2]
        length = float(setup.model.get("metadata", {}).get("length_mm", 530.0))
        return {"width": w, "height": h, "length_mm": length,
                "markers": [{"id": i, "center": [float(c[:, 0].mean()), float(c[:, 1].mean())], "corners": c.tolist()}
                            for i, c in sorted(fit.corners.items())]}

    def _straight_points(self, p: Project, width: int, height: int, points: dict[str, tuple[float, float]]) -> dict[str, tuple[float, float]]:
        lens = lens_mod.compact(lens_mod.for_size(lens_mod.load(p.folder / CALIB_DIR), width, height)) if width and height else None
        if not lens:
            return points
        keys = list(points)
        st = lens_mod.undistort_px([points[k] for k in keys], lens)
        return {k: (float(a), float(b)) for k, (a, b) in zip(keys, st, strict=True)}

    def layout_pairs(self, req: PointsReq) -> dict[str, Any]:
        self.ctx.project()
        if layout_mod.START not in req.points or layout_mod.END not in req.points:
            raise self.ctx.bad(ValueError("jelöld meg a létra elejét és végét a fokok vonalán"))
        pairs = layout_mod.suggest_pairs(req.points)
        return {"pairs": [list(x) for x in pairs]}

    def layout(self, req: LayoutReq) -> dict[str, Any]:
        """Marker places (mm) from the distances the user measured between pairs of points on the picture."""
        p = self.ctx.project()
        pts = self._straight_points(p, req.width, req.height, req.points)
        length = float(self.setup(p).model.get("metadata", {}).get("length_mm", 530.0))
        measures = [(m.a, m.b, m.mm) for m in req.measures] + [(layout_mod.START, layout_mod.END, length)]
        try:
            out = layout_mod.solve_layout(pts, measures)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        markers = []
        for key, (x, y) in out["positions"].items():
            if not key.startswith("m"):
                continue
            c = req.corners.get(key)
            rot = layout_mod.marker_rotation(list(self._straight_points(p, req.width, req.height,
                                                                        {str(i): (q[0], q[1]) for i, q in enumerate(c)}).values()),
                                             pts[layout_mod.START], pts[layout_mod.END]) if c and len(c) == 4 else 0
            markers.append({"id": int(key[1:]), "x_mm": x, "y_mm": y, "rot": rot})
        return {"markers": sorted(markers, key=lambda m: m["id"]), "rms_mm": out["rms_mm"], "max_mm": out["max_mm"],
                "rigid": out["rigid"]}

    def lens_board(self) -> Response:
        return Response(content=lens_mod.board_pdf(), media_type="application/pdf",
                        headers={"Content-Disposition": 'attachment; filename="lencse_tabla.pdf"'})

    def lens(self, req: PathReq) -> dict[str, Any]:
        p = self.ctx.project()
        vp = self._video_path(req.path)
        try:
            prof = lens_mod.calibrate_video(vp)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        lens_mod.save(p.folder / CALIB_DIR, prof)
        audit.log(p.folder, "lencse", {"video": vp.name, "size": f"{prof['width']}x{prof['height']}", "rms_px": prof["rms_px"],
                                       "frames": prof["frames"], "max_correction_px": prof["max_correction_px"]})
        return self._json(p)

    def lens_remove(self, width: int, height: int) -> dict[str, Any]:
        p = self.ctx.project()
        lens_mod.remove(p.folder / CALIB_DIR, width, height)
        audit.log(p.folder, "lencse", {"size": f"{width}x{height}", "removed": True})
        return self._json(p)
