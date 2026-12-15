"""Video list, source folders, ID-card reading and video import."""

from __future__ import annotations

import asyncio
import datetime as dt
import os
import re
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from ..core import audit
from ..core.animals import BASE_COLUMNS, STATUS_COLUMNS, write_animals
from ..core.naming import clean_part, parse_filename
from ..core.project import ANIMALS_FILE, Project
from ..modules.analysis import inventory as ana_inv
from ..modules.calib import calibrate as calib
from .analysis import FolderReq
from .base import ApiArea
from .context import REC_DIR


class PathsReq(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=500)


class VideosApi(ApiArea):
    def register(self) -> None:
        self.route("/api/analysis/videos", self.analysis_videos, "GET")
        self.route("/api/analysis/sources", self.analysis_source_add, "POST")
        self.route("/api/analysis/sources/remove", self.analysis_source_remove, "POST")
        self.route("/api/analysis/identify", self.analysis_identify, "POST")
        self.route("/api/analysis/import-video", self.analysis_import_video, "POST")

    def videos_json(self, p: Project) -> dict[str, Any]:
        st = ana_inv.load_state(p)
        try:
            columns = [c for c in p.animals()[0] if c not in ("Egyed_ID", "Megjegyzes") and c not in STATUS_COLUMNS]
        except (OSError, ValueError):
            columns = []
        return {"items": ana_inv.scan(p), "sources": st["sources"], "animal_columns": columns,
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

    def _match_imported_video(
        self,
        p: Project, dest: Path, default_test: str, default_session: str, default_animal: str
    ) -> tuple[str, dict[str, Any]]:
        """Try strict filename -> QR ID card -> loose filename token matching."""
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

        tokens = [tok for tok in re.split(r"[^A-Za-z0-9]+", dest.stem) if tok]
        low_tokens = [t.lower() for t in tokens]

        matched_animal = ""
        _, rows = p.animals()
        # Match longest animal IDs first so e.g. 'B14' does not lose to 'B1'
        ids = sorted([str(r.get("Egyed_ID", "")).strip() for r in rows if r.get("Egyed_ID")], key=len, reverse=True)
        for aid in ids:
            if aid.lower() in low_tokens or clean_part(aid).lower() in low_tokens:
                matched_animal = aid
                break
        if not matched_animal and default_animal.strip():
            matched_animal = clean_part(default_animal)

        matched_test = ""
        if any(t in ("letra", "ladder") for t in low_tokens):
            matched_test = "letra"
        elif any(t in ("hotpad", "hotplate") for t in low_tokens):
            matched_test = "hotpad"
        else:
            for t in p.tests:
                if t.lower() in low_tokens:
                    matched_test = t
                    break
        if not matched_test:
            dt_clean = clean_part(default_test)
            matched_test = dt_clean if dt_clean in p.tests else (p.tests[0] if p.tests else "")

        matched_session = ""
        for s in p.sessions:
            cand = {s.key.lower(), clean_part(s.name).lower()}
            if any(tok in cand for tok in low_tokens):
                matched_session = s.key
                break
        if not matched_session:
            ds = p.session(default_session) if default_session else None
            matched_session = ds.key if ds is not None else (p.sessions[0].key if p.sessions else "")

        if p.quick and not matched_animal:
            matched_animal = clean_part(dest.stem)[:24] or "Video"  # the video's own name stands for the animal
        if matched_animal and matched_test and matched_session:
            card_meta = {"animal": matched_animal, "test": matched_test, "time": matched_session, "round": p.code}
            ana_inv.remember_card(p, str(dest.resolve()), card_meta, how="fájlnév (felismerve)")
            return "fájlnév (felismerve)", {"animal": matched_animal, "test": matched_test, "session": matched_session}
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
