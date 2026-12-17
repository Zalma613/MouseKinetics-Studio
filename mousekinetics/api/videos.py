"""Video list, source folders, ID-card reading and video import."""

from __future__ import annotations

import asyncio
import datetime as dt
import os
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from ..core import audit
from ..core.animals import BASE_COLUMNS, STATUS_COLUMNS, write_animals
from ..core.naming import clean_part, parse_filename
from ..core.project import ANIMALS_FILE, Project
from ..modules.analysis import identify
from ..modules.analysis import inventory as ana_inv
from ..modules.calib import calibrate as calib
from .analysis import FolderReq
from .base import ApiArea
from .context import REC_DIR


class PathsReq(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=500)


class TemplateReq(BaseModel):
    folder: str
    template: str = ""


class ConfirmReq(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=500)
    test: str = ""  # explicit choice for what the file name does not say
    session: str = ""


def _summary(how_fields: dict[str, str]) -> str:
    vals = list(dict.fromkeys(how_fields.values()))
    return vals[0] if len(vals) == 1 else "megadva / javaslat"
class NotAnimalReq(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=500)
    on: bool = True


class VideosApi(ApiArea):
    def register(self) -> None:
        self.route("/api/analysis/videos", self.analysis_videos, "GET")
        self.route("/api/analysis/sources", self.analysis_source_add, "POST")
        self.route("/api/analysis/sources/remove", self.analysis_source_remove, "POST")
        self.route("/api/analysis/identify", self.analysis_identify, "POST")
        self.route("/api/analysis/template", self.analysis_template, "POST")
        self.route("/api/analysis/confirm", self.analysis_confirm, "POST")
        self.route("/api/analysis/import-video", self.analysis_import_video, "POST")
        self.route("/api/analysis/not-animal", self.analysis_not_animal, "POST")

    def videos_json(self, p: Project) -> dict[str, Any]:
        st = ana_inv.load_state(p)
        try:
            columns = [c for c in p.animals()[0] if c not in ("Egyed_ID", "Megjegyzes") and c not in STATUS_COLUMNS]
        except (OSError, ValueError):
            columns = []
        return {"items": ana_inv.scan(p), "sources": st["sources"], "templates": st["templates"], "animal_columns": columns,
                "kinds": {t: [{"value": k, "label": lab} for k, lab in v] for t, v in ana_inv.KINDS.items()}}

    def analysis_videos(self) -> dict[str, Any]:
        return self.videos_json(self.ctx.project())

    def analysis_source_add(self, req: FolderReq) -> dict[str, Any]:
        p = self.ctx.project()
        try:
            ana_inv.add_source(p, req.folder)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        return self.videos_json(p)

    def analysis_template(self, req: TemplateReq) -> dict[str, Any]:
        p = self.ctx.project()
        try:
            ana_inv.set_template(p, req.folder, req.template)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        return self.videos_json(p)

    def analysis_source_remove(self, req: FolderReq) -> dict[str, Any]:
        p = self.ctx.project()
        ana_inv.remove_source(p, req.folder)
        return self.videos_json(p)

    def analysis_identify(self, req: PathsReq) -> dict[str, Any]:
        """Read the ID card from the first seconds of recordings whose name says nothing."""
        p = self.ctx.project()
        known = {i["path"]: i for i in ana_inv.scan(p)}
        found = 0
        for path in req.paths:
            if path not in known:
                continue
            res = calib.scan_id_card(Path(path))
            if res.get("found"):
                ana_inv.remember_card(p, path, res["card"])
                found += 1
        return {**self.videos_json(p), "found": found, "checked": len(req.paths)}

    def analysis_confirm(self, req: ConfirmReq) -> dict[str, Any]:
        """Accept the suggested identification of videos (animal etc. found in the file name), one click for many."""
        p = self.ctx.project()
        known = {i["path"]: i for i in ana_inv.scan(p)}
        ds = p.session(req.session) if req.session else None
        test = clean_part(req.test) if clean_part(req.test) in p.tests else ""
        confirmed, skipped = 0, 0
        for path in req.paths:
            it = known.get(path)
            if it is None or it["status"] not in ("javasolt", "ismeretlen") or not it["animal"]:
                skipped += 1
                continue
            hf = dict(it.get("how_fields") or {})
            t, s = it["test"], it["session"]
            if not t and test:
                t, hf["test"] = test, "megadva"
            if not s and ds is not None:
                s, hf["session"] = ds.key, "megadva"
            if not (t and s):
                skipped += 1
                continue
            hf["animal"] = hf.get("animal", "megerősítve")
            hf = {k: ("megerősítve" if str(v).startswith("javaslat") else v) for k, v in hf.items()}
            ana_inv.remember_card(p, str(Path(path).resolve()), {"animal": it["animal"], "test": t, "time": s, "round": p.code,
                                                                  "how_fields": hf}, how="megerősítve")
            audit.log(p.folder, "azonositas_megerositve", {"file": Path(path).name, "animal": it["animal"]})
            confirmed += 1
        return {**self.videos_json(p), "confirmed": confirmed, "skipped": skipped}
    def analysis_not_animal(self, req: NotAnimalReq) -> dict[str, Any]:
        """Mark files (calibration clips, test shots) as "not an animal recording": they leave the analysis.

        Files in the project's recordings folder are moved to ``kalibracio/felvetelek``; files elsewhere are only marked."""
        p = self.ctx.project()
        known = {i["path"] for i in ana_inv.scan(p)}
        paths = [x for x in req.paths if x in known]
        moved: list[str] = []
        if req.on:  # calibration clips belong in kalibracio/felvetelek, not among the recordings
            moved, paths = ana_inv.move_to_calibration(p, paths)
        changed = ana_inv.mark_not_animal(p, paths, req.on) + len(moved)
        audit.log(p.folder, "nem_allat_felvetel", {"files": len(req.paths), "on": req.on, "moved": len(moved)})
        return {**self.videos_json(p), "changed": changed, "moved": len(moved)}

    def _match_imported_video(
        self,
        p: Project, dest: Path, default_test: str, default_session: str, default_animal: str
    ) -> tuple[str, dict[str, Any]]:
        """Strict filename -> QR ID card -> what the user gave -> a suggestion from the name. Never a silent default."""
        parsed = parse_filename(dest.name)
        if parsed is not None:
            return "fájlnév", {"animal": parsed.animal, "test": parsed.test, "session": parsed.time}

        try:
            res = calib.scan_id_card(dest)
        except Exception:  # noqa: BLE001 - unreadable/tiny clips still keep loose matching
            res = {}
        if res.get("found") and isinstance(res.get("card"), dict):
            card = res["card"]
            ana_inv.remember_card(p, str(dest.resolve()), card, how="QR-kártya")
            return "QR-kártya", {"animal": card.get("animal", ""), "test": card.get("test", ""), "session": card.get("time", "")}

        # nothing certain: only what the user gave explicitly is kept, a name match is a suggestion (see identify.py)
        explicit_animal = clean_part(default_animal) if default_animal.strip() else ""
        explicit_test = clean_part(default_test) if clean_part(default_test) in p.tests else ""
        ds = p.session(default_session) if default_session else None
        explicit_session = ds.key if ds is not None else ""
        fields: dict[str, str] = {}
        how_fields: dict[str, str] = {}
        if explicit_animal:
            fields["animal"], how_fields["animal"] = explicit_animal, "megadva"
        elif p.quick:
            fields["animal"], how_fields["animal"] = clean_part(dest.stem)[:24] or "Video", "videó neve (gyors elemzés)"
        sug: dict[str, Any] = {"ambiguous": {}}
        if not fields.get("animal"):
            sug = identify.suggest(p, dest.name, [str(r.get("Egyed_ID", "")) for r in p.animals()[1]])
        for key, given in (("test", explicit_test), ("session", explicit_session)):
            if given:
                fields[key], how_fields[key] = given, "megadva"
            elif p.quick:  # a quick analysis has one test and one session: nothing else to choose from
                fields[key] = (p.tests[0] if key == "test" else p.sessions[0].key) if (p.tests if key == "test" else p.sessions) else ""
                if fields[key]:
                    how_fields[key] = "gyors elemzés"
        if not fields.get("animal"):
            for key in ("test", "session"):
                if not fields.get(key) and sug.get(key):
                    how_fields[key] = "javaslat (fájlnév)"
        if not fields.get("animal") and (explicit_test or explicit_session):  # keep what the user chose for the file
            kept = {k: v for k, v in how_fields.items() if k in ("test", "session")}
            ana_inv.remember_card(p, str(dest.resolve()), {"animal": "", "test": fields.get("test", ""),
                                                           "time": fields.get("session", ""), "round": p.code, "how_fields": kept},
                                  how="megadva")
        if fields.get("animal"):
            card_meta = {"animal": fields["animal"], "test": fields.get("test", ""), "time": fields.get("session", ""),
                         "round": p.code, "how_fields": how_fields}
            ana_inv.remember_card(p, str(dest.resolve()), card_meta, how=_summary(how_fields))
            if all(fields.get(k) for k in ("animal", "test", "session")):
                return _summary(how_fields), {"animal": fields["animal"], "test": fields["test"], "session": fields["session"]}
            return "ismeretlen", {}
        if sug.get("animal"):
            return "javasolt", {"animal": sug["animal"], "test": sug.get("test") or fields.get("test", ""),
                                "session": sug.get("session") or fields.get("session", "")}
        return "ismeretlen", {}

    async def analysis_import_video(
        self,
        request: Request, filename: str, test: str = "", session: str = "", animal: str = ""
    ) -> dict[str, Any]:
        """Stream one dropped/picked video file into ``felvetelek/`` and auto-match animal/test/session."""
        p = self.ctx.project()
        base = Path(filename or "").name.strip()
        if not base:
            raise HTTPException(status_code=400, detail="Hiányzó fájlnév")
        ext = Path(base).suffix.lower()
        if ext not in ana_inv.VIDEO_EXTS:
            raise HTTPException(status_code=400, detail="Ez nem videófájl (mov, mp4, avi, mkv, mts)")

        target_dir, dest = self.import_target(p, base, session)

        tmp = target_dir / f".{dest.name}.{os.getpid()}.part"
        size = 0
        try:
            with tmp.open("wb") as fh:
                async for chunk in request.stream():
                    if chunk:
                        fh.write(chunk)
                        size += len(chunk)
            if size == 0:
                raise HTTPException(status_code=400, detail="A feltöltött videófájl üres")
            tmp.replace(dest)
        except HTTPException:
            tmp.unlink(missing_ok=True)
            raise
        except OSError as exc:
            tmp.unlink(missing_ok=True)
            raise HTTPException(status_code=500, detail=f"Nem menthető: {exc}") from exc

        return await self.finish_import(p, dest, test, session, animal)

    def import_target(self, p: Project, base: str, session: str) -> tuple[Path, Path]:
        """Folder and a free file name for an imported or phone-uploaded video."""
        ext = Path(base).suffix.lower()
        sess_obj = p.session(session) if session else None
        sub_dir = sess_obj.key if sess_obj is not None else "import"
        target_dir = p.folder / REC_DIR / sub_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        stem = Path(base).stem
        dest = target_dir / f"{stem}{ext}"
        idx = 2
        while dest.exists():
            dest = target_dir / f"{stem}_{idx}{ext}"
            idx += 1
        return target_dir, dest

    def _quick_add_animal(self, p: Project, animal: str) -> None:
        """A quick analysis keeps no animal table of its own: each video's animal is added as it comes."""
        aid = clean_part(animal)
        if not aid:
            return
        cols, rows = p.animals() if (p.folder / ANIMALS_FILE).is_file() else (list(BASE_COLUMNS), [])
        if any(r["Egyed_ID"].upper() == aid.upper() for r in rows):
            return
        row = {c: "" for c in cols}
        row.update({"Egyed_ID": aid, "Bevon": "igen", "Bevetel_datum": dt.date.today().isoformat()})
        cols = list(dict.fromkeys(list(cols) + ["Csoport", "Bevon", "Bevetel_datum"]))
        write_animals(p.folder / ANIMALS_FILE, cols, rows + [row])

    async def finish_import(self, p: Project, dest: Path, test: str, session: str, animal: str) -> dict[str, Any]:
        matched_by, meta = await asyncio.to_thread(self._match_imported_video, p, dest, test, session, animal)
        if p.quick and meta.get("animal"):
            self._quick_add_animal(p, meta["animal"])
        audit.log(p.folder, "import", {"file": dest.name, "matched_by": matched_by, "animal": meta.get("animal", "")})
        return {"file": dest.name, "path": str(dest.resolve()), "matched_by": matched_by, **meta, **self.videos_json(p)}
