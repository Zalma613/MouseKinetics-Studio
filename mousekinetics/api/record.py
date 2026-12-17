"""Recording endpoints: cameras, the phone as a camera, start/stop, live picture and phone uploads.

The class owns the recorder, the card selection and the phone link; other areas reach them as ``rec_state``, ``selection`` and ``release_camera``."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from ..core import audit
from ..core.animals import (
    active_on,
)
from ..core.animals import status_text as animal_status_text
from ..core.naming import clean_part
from ..core.project import (
    Project,
)
from ..modules.analysis import engine as ana_engine
from ..modules.analysis import inventory as ana_inv
from ..modules.journal import journal as jr
from ..modules.record import recorder as rec
from .analysis import AnalysisApi
from .base import ApiArea
from .context import REC_DIR, AppContext
from .videos import VideosApi

PHONE_CAMERA_INDEX = 99  # the phone's browser as a camera (frames arrive on /api/record/phone-feed)


class CameraReq(BaseModel):
    index: int = Field(default=0, ge=0, le=99)
    width: int = Field(default=1920, ge=160, le=7680)
    height: int = Field(default=1080, ge=120, le=4320)
    fps: float = Field(default=60.0, ge=1, le=240)
    stop_on_same_card: bool = True
    max_seconds: float = Field(default=600.0, ge=5, le=7200)
    watch: bool = False  # card search starts only when the assistant starts it
    moving_camera: bool = False
    live_analysis: bool = False
    live_mode: str = "ladder"
    auto_analyze: bool = False


class RecSettingsReq(BaseModel):
    stop_on_same_card: bool = True
    max_seconds: float = Field(default=600.0, ge=5, le=7200)
    moving_camera: bool = False
    live_analysis: bool = False
    live_mode: str = "ladder"
    auto_analyze: bool = False


class WatchReq(BaseModel):
    on: bool


class RecSelectionReq(BaseModel):
    animal: str = ""
    test: str = ""
    session: str = ""

log = logging.getLogger(__name__)

MAX_CHUNK_BYTES = 64 * 1024 * 1024  # one piece of a phone upload
MAX_UPLOAD_BYTES = 4 * 1024 ** 3  # one whole phone video
UPLOAD_IDLE_S = 3600  # an upload with no new piece for this long is abandoned


class ManualReq(BaseModel):
    animal: str
    test: str
    session: str


class RecordApi(ApiArea):
    def __init__(self, ctx: AppContext, analysis: AnalysisApi, videos: VideosApi, setup: Callable[[Project], Any]) -> None:
        self._analysis = analysis
        self._videos = videos
        self._setup = setup
        self.rec_state: dict[str, Any] = {"recorder": None}
        self.selection: dict[str, str] = {"animal": "", "test": "", "session": ""}
        self.phone = rec.PhoneSource()
        self.phone_checks: list[dict[str, Any]] = []  # newest first: the check of each video the phone uploaded
        self.phone_uploads: dict[str, dict[str, Any]] = {}  # upload id -> {tmp, dest, next}
        super().__init__(ctx)

    def register(self) -> None:
        self.router.add_api_websocket_route("/api/record/phone-feed", self.record_phone_feed)
        self.route("/api/record/phone-status", self.record_phone_status, "GET")
        self.route("/api/phone/overview", self.phone_overview, "GET")
        self.route("/api/record/cameras", self.record_cameras, "GET")
        self.route("/api/record/camera", self.record_camera_start, "POST")
        self.route("/api/record/camera", self.record_camera_stop, "DELETE")
        self.route("/api/record/settings", self.record_settings, "POST")
        self.route("/api/record/watch", self.record_watch, "POST")
        self.route("/api/record/unknown/clear", self.record_unknown_clear, "POST")
        self.route("/api/record/reference", self.record_reference, "POST")
        self.route("/api/record/selection", self.record_selection_put, "PUT")
        self.route("/api/record/start", self.record_start, "POST")
        self.route("/api/record/stop", self.record_stop, "POST")
        self.route("/api/record/status", self.record_status, "GET")
        self.route("/api/record/stream.mjpg", self.record_stream, "GET")
        self.route("/api/record/preview.jpg", self.record_preview, "GET")
        self.route("/api/record/phone-chunk", self.record_phone_chunk, "POST")

    def _rec_payload(self, r: Optional[rec.Recorder] = None) -> dict[str, Any]:
        with self.ctx.lock:
            sel = dict(self.selection)
            proj = self.ctx.state["project"]
        base = (
            r.status()
            if r is not None
            else {"state": "off", "message": "A kamera nincs elindítva.", "warning": "", "history": [], "recording": None}
        )
        return {**base, "selection": sel, "project_code": proj.code if proj else ""}

    def _make_source(self, index: int, width: int, height: int, fps: float):
        """Camera frame source (replaced by a synthetic source in tests)."""
        if index == PHONE_CAMERA_INDEX:
            if not self.phone.connected:
                raise HTTPException(status_code=409, detail="A telefon még nem küld képet. Kapcsold be rajta az élő kamerát.")
            return self.phone
        return rec.CameraSource(index, width, height, fps)

    async def record_phone_feed(self, ws: WebSocket) -> None:
        """The phone's browser sends one JPEG per message; the newest one is the camera picture.

        The computer answers with start/stop commands, so the phone can film the recording itself."""
        await ws.accept()
        self.phone.new_connection()

        async def send_commands() -> None:
            while True:
                await asyncio.sleep(0.05)
                for cmd in self.phone.take_commands():
                    await ws.send_json(cmd)

        async def send_quality() -> None:
            """The same image checks the computer shows, sent back so they are visible where the camera is."""
            while True:
                await asyncio.sleep(0.6)
                try:
                    q = await asyncio.to_thread(self.phone.check_view)
                except Exception:  # noqa: BLE001 - a failed check must never stop the picture
                    continue
                if q:
                    await ws.send_json({"quality": {"state": q["state"], "checks": q["checks"]}})

        sender = asyncio.create_task(send_commands())
        checker = asyncio.create_task(send_quality())
        try:
            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                if msg.get("text") == "reference":  # the phone's "remember this set-up" button
                    await asyncio.to_thread(self.phone.save_reference)
                    continue
                data = msg.get("bytes")
                if data and len(data) > 4:
                    seq = int.from_bytes(data[:4], "big")  # numbered by the phone, so late frames can be dropped
                    await asyncio.to_thread(self.phone.push, data[4:], seq)
                    await ws.send_json({"ack": seq})  # the phone sends the next picture only when this one has arrived
        except WebSocketDisconnect:
            pass
        finally:
            sender.cancel()
            checker.cancel()

    def cleanup_phone_uploads(self, now: float | None = None, idle_s: float = UPLOAD_IDLE_S) -> int:
        """Drop uploads the phone abandoned: delete the half-written ``.part`` file and forget the entry."""
        now = time.time() if now is None else now
        gone = 0
        for uid, st in list(self.phone_uploads.items()):
            if now - st.get("t", now) < idle_s:
                continue
            self.phone_uploads.pop(uid, None)
            try:
                st["tmp"].unlink(missing_ok=True)
            except OSError:
                log.warning("could not delete the abandoned upload file %s", st["tmp"].name)
            gone += 1
        return gone

    def record_phone_status(self) -> dict[str, Any]:
        self.cleanup_phone_uploads()
        now = time.time()
        uploads = [{"file": u["dest"].name, "mb": round(u["bytes"] / 1048576, 1), "pending_mb": round(u.get("pending", 0) / 1048576, 1),
                    "pieces": u["next"], "idle_s": round(now - u.get("t", now))} for u in self.phone_uploads.values()]
        return {"connected": self.phone.connected, "width": self.phone.width, "height": self.phone.height, "fps": self.phone.fps if self.phone.connected else 0,
                "checks": self.phone_checks[:5], "uploads": uploads}

    def phone_overview(self) -> dict[str, Any]:
        """Everything the phone app's overview page shows in one answer: state, recent recordings, jobs, recent journal entries."""
        p = self.ctx.project()
        r = self.rec_state["recorder"]
        st = r.status() if r is not None else {"state": "off", "message": "A kamera nincs elindítva.", "recording": None}
        cur = st.get("recording") or {}
        checks = {c.get("file"): c for c in self.phone_checks}
        vids = []
        for item in ana_inv.scan(p):
            try:
                mtime = Path(item["path"]).stat().st_mtime
            except OSError:
                continue
            vids.append((mtime, item))
        vids.sort(key=lambda t: t[0], reverse=True)
        recordings = []
        for mtime, item in vids[:25]:
            chk = checks.get(item["name"]) or {}
            recordings.append({"name": item["name"], "animal": item.get("animal", ""), "test": item.get("test", ""),
                               "session": item.get("session", ""), "status": item.get("status", ""), "size_mb": item.get("size_mb", 0),
                               "time": dt.datetime.fromtimestamp(mtime).isoformat(timespec="minutes"),
                               "problems": chk.get("problems", []), "audio": chk.get("audio"), "checked": bool(chk)})
        jobs = [{"id": j["id"], "kind": j["kind_label"], "state": j["state"], "message": j["message"], "videos": j["videos"],
                 "elapsed_s": j["elapsed_s"]} for j in self._analysis.jobs.status()["jobs"][:6]]
        qs = {q["key"]: q for q in jr.load_quantities(p)}
        rows = sorted(jr.read_entries(p), key=lambda e: e.get("Rogzitve", ""), reverse=True)[:30]
        entries = [{"date": e.get("Datum", ""), "animal": e.get("Egyed_ID", ""), "quantity": qs.get(e.get("Mennyiseg", ""), {}).get("name", e.get("Mennyiseg", "")),
                    "value": e.get("Ertek", ""), "unit": e.get("Mertekegyseg", ""), "by": e.get("Rogzitette", "")} for e in rows]
        return {"project": {"name": p.name, "code": p.code},
                "recorder": {"state": st.get("state", "off"), "message": st.get("message", ""),
                             "recording": {"animal": cur.get("animal", ""), "test": cur.get("test", ""), "session": cur.get("session", ""),
                                           "seconds": cur.get("seconds", 0)} if cur else None},
                "phone": {"connected": self.phone.connected, "fps": self.phone.fps if self.phone.connected else 0},
                "recordings": recordings, "jobs": jobs, "journal": entries, "uploads": self.record_phone_status()["uploads"]}

    def _after_phone_upload(self, p: Project, dest: Path, meta: dict[str, Any], test: str, session: str, animal: str) -> None:
        """Right after a phone video is saved: check the file itself and queue its analysis when automatic analysis is on."""
        from ..modules.record import preflight  # noqa: PLC0415

        test = str(meta.get("test") or test)
        session = str(meta.get("session") or session)
        animal = str(meta.get("animal") or animal)
        r = self.rec_state["recorder"]
        try:
            res = preflight.check(dest, want_audio=test == "hotpad", want_fps=0.0)
        except Exception as exc:  # noqa: BLE001 - the check is a courtesy
            res = {"file": dest.name, "problems": [f"Az ellenőrzés nem sikerült: {exc}"]}
        res.update({"animal": animal, "test": test, "session": session, "time": dt.datetime.now().isoformat(timespec="seconds")})
        identified = meta.get("matched_by") not in ("javasolt", "ismeretlen")  # a guess or nothing is never analysed by itself
        if r is not None and r.settings.auto_analyze and identified and not any("nem olvasható" in x for x in res.get("problems", [])):
            try:
                res["analysis"] = self._queue_auto_analysis(p, dest, test, session, animal, bool(r.settings.moving_camera))
            except Exception as exc:  # noqa: BLE001
                res["analysis"] = f"nem indult: {exc}"
        self.phone_checks.insert(0, res)
        del self.phone_checks[20:]
        audit.log(p.folder, "telefon_ellenorzes", {k: res.get(k) for k in ("file", "frames", "fps_real", "audio", "vfr", "problems", "analysis")})

    def _queue_auto_analysis(self, p: Project, path: Path, test: str, session: str, animal: str, moving: bool) -> str:
        """Queue the analysis of a freshly saved recording; returns a short note ('' = nothing queued)."""
        cur_eng = ana_engine.find_engine()
        if cur_eng is None or self._analysis.missing(cur_eng.python):
            return "elemző csomagok hiányoznak"
        if test not in ana_inv.KINDS:
            return ""
        kind = "hotpad" if test == "hotpad" else ("letra-mozgo" if moving else "letra")
        if kind not in [k for k, _ in ana_inv.KINDS[test]]:
            kind = ana_inv.KINDS[test][0][0]
        known = {str(Path(i["path"]).resolve()): i for i in ana_inv.scan(p)}
        item = known.get(str(path.resolve())) or {
            "path": str(path), "name": path.name, "test": test, "session": session, "animal": animal, "trial": 1, "status": "új",
        }
        job = self._analysis.jobs.submit(
            cur_eng, kind, test, session, [item], ana_inv.out_dir(p, test, session),
            {"runs": 3, "gate_cm": 60.0, "cutoff_s": 30.0, "score_cap_s": 20.0},
        )
        return f"#{job.id} {animal} ({kind})"

    def release_camera(self) -> None:
        r = self.rec_state["recorder"]
        if r is not None:
            r.stop_camera()
        self.rec_state["recorder"] = None

    def _recorder(self) -> rec.Recorder:
        r = self.rec_state["recorder"]
        if r is None:
            raise HTTPException(status_code=409, detail="A kamera nincs elindítva")
        return r

    def record_cameras(self) -> dict[str, Any]:
        r = self.rec_state["recorder"]
        if r is not None and r.source is not None:
            raise HTTPException(status_code=409, detail="Előbb állítsd le a futó kamerát")
        try:
            cams = rec.list_cameras()
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Kamera keresési hiba: {exc}") from exc
        if self.phone.connected:
            cams = [*cams, {"index": PHONE_CAMERA_INDEX, "label": "Telefon (böngésző)", "width": self.phone.width,
                            "height": self.phone.height, "fps": self.phone.fps, "max_fps": self.phone.fps, "thumb": self.phone.thumb()}]
        return {"cameras": cams}

    def record_camera_start(self, req: CameraReq) -> dict[str, Any]:
        p = self.ctx.project()
        self.release_camera()
        folder = p.folder
        markers = self._setup(p).dictionary if p.ladder else None  # the ladder check also counts markers once set up
        eng = ana_engine.find_engine()

        def animal_info(aid: str) -> dict[str, Any]:
            try:
                rows = p.animals()[1]
            except (OSError, ValueError):
                return {"exists": True, "active": True, "text": ""}
            row = next((r for r in rows if r["Egyed_ID"].upper() == aid.upper()), None)
            if row is None:
                return {"exists": False, "active": True, "text": ""}
            return {"exists": True, "active": active_on(row, dt.date.today().isoformat()), "text": animal_status_text(row)}

        def on_saved(rec_obj: rec.Recording, path: Path) -> str:
            cur_rec = self.rec_state["recorder"]
            return self._queue_auto_analysis(p, path, rec_obj.test, rec_obj.session, rec_obj.animal,
                                        bool(cur_rec and cur_rec.settings.moving_camera))

        settings = rec.RecSettings(
            project_code=p.code, folder=folder, stop_on_same_card=req.stop_on_same_card,
            max_seconds=req.max_seconds, moving_camera=req.moving_camera, marker_dictionary=markers,
            live_analysis=req.live_analysis, live_mode=req.live_mode, auto_analyze=req.auto_analyze,
            engine_folder=eng.folder if eng else None, on_recording_saved=on_saved,
            animal_info=animal_info,
        )
        r = rec.Recorder(settings, lambda key: folder / REC_DIR / key)
        r.watching = req.watch
        try:
            r.start(self._make_source(req.index, req.width, req.height, req.fps))
        except Exception as exc:
            raise self.ctx.bad(exc) from exc
        self.rec_state["recorder"] = r
        return self._rec_payload(r)

    def record_camera_stop(self) -> dict[str, Any]:
        r = self.rec_state["recorder"]
        if r is not None:
            r.stop_camera()
        return self._rec_payload(r)

    def record_settings(self, req: RecSettingsReq) -> dict[str, Any]:
        r = self._recorder()
        with r.lock:
            r.settings.stop_on_same_card = req.stop_on_same_card
            r.settings.max_seconds = req.max_seconds
            r.settings.moving_camera = req.moving_camera
            r.settings.live_analysis = req.live_analysis
            r.settings.live_mode = "hotpad" if req.live_mode == "hotpad" else "ladder"
            r.settings.auto_analyze = req.auto_analyze
            r.quality.settings.moving_camera = req.moving_camera
        r.live_analyzer.set_enabled(req.live_analysis)
        r.live_analyzer.set_mode(req.live_mode)
        return self._rec_payload(r)

    def record_watch(self, req: WatchReq) -> dict[str, Any]:
        r = self._recorder()
        r.set_watch(req.on)
        return self._rec_payload(r)

    def record_unknown_clear(self) -> dict[str, Any]:
        r = self._recorder()
        with r.lock:
            r.unknown_animal = ""
            r.warning = ""
        return self._rec_payload(r)

    def record_reference(self) -> dict[str, Any]:
        r = self._recorder()
        if not r.set_reference():
            raise HTTPException(status_code=409, detail="Még nincs kép a kamerából")
        return self._rec_payload(r)

    def record_selection_put(self, req: RecSelectionReq) -> dict[str, Any]:
        p = self.ctx.project()
        with self.ctx.lock:
            self.selection["animal"] = clean_part(req.animal) if req.animal.strip() else ""
            self.selection["test"] = clean_part(req.test) if req.test.strip() else ""
            if req.session.strip():
                s = p.session(req.session)
                self.selection["session"] = s.key if s is not None else clean_part(req.session)
            else:
                self.selection["session"] = ""
        return self._rec_payload(self.rec_state["recorder"])

    def record_start(self, req: ManualReq) -> dict[str, Any]:
        p = self.ctx.project()
        s = self.ctx.session_or_400(p, req.session)
        if not clean_part(req.animal) or not clean_part(req.test):
            raise HTTPException(status_code=400, detail="Add meg az állatot és a tesztet")
        with self.ctx.lock:
            self.selection.update({"animal": clean_part(req.animal), "test": clean_part(req.test), "session": s.key})
        try:
            self._recorder().manual_start(clean_part(req.animal), clean_part(req.test), s.key)
        except RuntimeError as exc:
            raise self.ctx.bad(exc) from exc
        return self._rec_payload(self._recorder())

    def record_stop(self) -> dict[str, Any]:
        r = self._recorder()
        r.stop_recording()
        return self._rec_payload(r)

    def record_status(self) -> dict[str, Any]:
        return self._rec_payload(self.rec_state["recorder"])

    async def record_stream(self) -> StreamingResponse:
        async def frames():
            while True:
                r = self.rec_state["recorder"]
                if r is None or r.source is None:
                    break
                jpg = await asyncio.to_thread(r.preview_jpeg)
                if jpg:
                    yield b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n"
                await asyncio.sleep(0.08)

        return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame",
                                 headers={"Cache-Control": "no-store"})

    def record_preview(self) -> Response:
        jpg = self._recorder().preview_jpeg()
        if not jpg:
            raise HTTPException(status_code=404, detail="Még nincs kép")
        return Response(content=jpg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    async def record_phone_chunk(
        self,
        request: Request, id: str, n: int, filename: str, last: int = 0, test: str = "", session: str = "", animal: str = "",
        pending: int = 0,
    ) -> dict[str, Any]:
        """One piece of a video the phone is still recording: appended in order, finished by ``last=1``.

        The phone keeps nothing but the pieces not yet confirmed, so a recording needs no free space there."""
        p = self.ctx.project()
        if not re.fullmatch(r"[A-Za-z0-9_-]{6,64}", id) or n < 0:
            raise HTTPException(status_code=400, detail="Hibás feltöltési azonosító")
        self.cleanup_phone_uploads()
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > MAX_CHUNK_BYTES:
            raise HTTPException(status_code=413, detail="Túl nagy darab")
        st = self.phone_uploads.get(id)
        if st is None:
            if n != 0:
                raise HTTPException(status_code=409, detail="A feltöltés nem kezdődött el", headers={"X-Expected": "0"})
            base = Path(filename or "").name.strip()
            if Path(base).suffix.lower() not in ana_inv.VIDEO_EXTS:
                raise HTTPException(status_code=400, detail="Ez nem videófájl")
            target_dir, dest = self._videos.import_target(p, base, session)
            st = {"tmp": target_dir / f".{dest.name}.{id}.part", "dest": dest, "next": 0, "bytes": 0, "pending": 0, "t": time.time()}
            self.phone_uploads[id] = st
            st["tmp"].write_bytes(b"")
        if n < st["next"]:
            return {"next": st["next"]}  # already stored: the phone repeated it after a lost answer
        if n > st["next"]:
            raise HTTPException(status_code=409, detail="Hiányzó darab", headers={"X-Expected": str(st["next"])})
        data = bytearray()
        async for part in request.stream():
            data += part
            if len(data) > MAX_CHUNK_BYTES:
                raise HTTPException(status_code=413, detail="Túl nagy darab")
        data = bytes(data)
        if st["bytes"] + len(data) > MAX_UPLOAD_BYTES:
            self.phone_uploads.pop(id, None)
            st["tmp"].unlink(missing_ok=True)
            raise HTTPException(status_code=413, detail="A videó túl nagy")
        try:
            with st["tmp"].open("ab") as fh:
                fh.write(data)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Nem menthető: {exc}") from exc
        st["next"] += 1
        st["bytes"] += len(data)
        st["pending"] = max(0, pending)  # bytes the phone still holds (it reports them), for the progress line
        st["t"] = time.time()
        if not last:
            return {"next": st["next"]}
        self.phone_uploads.pop(id, None)
        tmp: Path = st["tmp"]
        if not tmp.exists() or tmp.stat().st_size == 0:
            tmp.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail="A feltöltött videófájl üres")
        dest = st["dest"]
        idx = 2
        while dest.exists():  # taken in the meantime
            dest = dest.with_name(f"{st['dest'].stem}_{idx}{st['dest'].suffix}")
            idx += 1
        tmp.replace(dest)
        out = await self._videos.finish_import(p, dest, test, session, animal)
        threading.Thread(target=self._after_phone_upload, args=(p, dest, out, test, session, animal), daemon=True).start()
        return {"next": st["next"], "done": True, **out}
