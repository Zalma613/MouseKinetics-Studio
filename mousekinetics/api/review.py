"""Review endpoints: events, pose tracking, AI verdicts, hot-plate beeps and endpoints."""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, Field

from ..core import audit
from ..core.project import Project
from ..modules.analysis import engine as ana_engine
from ..modules.analysis import hotpad_beep
from ..modules.review import (
    agreement,
    validation,
    validation_ai,
    validation_guide,
    validation_sample,
    ai_verdict,
    local_model,
    pose_ai,
    pose_train,
    review,
    thresholds,
)
from ..modules.review import pose as pose_mod
from .base import ApiArea
from .context import AppContext


class AddedEvent(BaseModel):
    t: float
    run: int = 0
    code: str = "KÉZI"
    note: str = ""


class ReviewSave(BaseModel):
    folder: str
    decisions: dict[str, str] = Field(default_factory=dict)
    added: list[AddedEvent] = Field(default_factory=list, max_length=500)
    types: dict[str, str] = Field(default_factory=dict)
    reviewer: str = ""
    blind: bool = False  # reviewed in blind mode (animal ID and session hidden)


class ThresholdReq(BaseModel):
    depth_mm: Optional[float] = None
    depth_px: Optional[float] = None
    who: str = ""


class SampleReq(BaseModel):
    share: float = Field(default=0.10, ge=0.01, le=1.0)
    seed: Optional[int] = None
    who: str = ""


class ValidationScore(BaseModel):
    folder: str
    marks: list[AddedEvent] = Field(default_factory=list, max_length=500)
    complete: bool = False  # watched to the end (also when no fault was marked)
    reviewer: str = ""
    latency_s: Optional[float] = None  # hot plate: the latency timed by hand


class AdjudicationReq(BaseModel):
    folder: str
    decisions: dict[str, bool] = Field(default_factory=dict)  # mark key -> is a real fault
    complete: bool = False
    adjudicator: str = ""


class ValidationAIReq(BaseModel):
    folder: str
    confirm_upload: bool = False


class FolderOnly(BaseModel):
    folder: str


class PoseModelReq(BaseModel):
    kind: str = "ladder"
    path: str = ""


class PoseReq(BaseModel):
    folder: str
    start: float = Field(default=0.0, ge=0)
    end: float = Field(default=0.0, ge=0)
    runs_only: bool = False
    high_accuracy: bool = False


class PoseBatchReq(BaseModel):
    folders: list[str] = Field(default_factory=list, max_length=500)
    runs_only: bool = False
    only_missing: bool = True
    high_accuracy: bool = False


class AISettingsReq(BaseModel):
    provider: Optional[str] = None
    api_key: Optional[str] = None
    model: Optional[str] = None
    base_url: Optional[str] = None
    clear: bool = False


class AIVerdictReq(BaseModel):
    folder: str
    event_ids: Optional[list[str]] = None
    only_open: bool = True
    confirm_upload: bool = False
    provider: Optional[str] = None
    model: Optional[str] = None
    base_url: Optional[str] = None


class AIAcceptReq(BaseModel):
    folder: str
    min_confidence: float = Field(default=0.75, ge=0.5, le=1.0)


class PoseAICheckReq(BaseModel):
    folder: str
    frame: Optional[int] = Field(default=None, ge=0)
    suspects: bool = False
    apply: bool = True
    provider: Optional[str] = None
    model: Optional[str] = None
    base_url: Optional[str] = None


class PoseTrainReq(BaseModel):
    kind: str = "ladder"
    epochs: int = Field(default=15, ge=3, le=100)


class PoseFixReq(BaseModel):
    folder: str
    frame: int = Field(ge=0)
    point: str
    x: Optional[float] = None
    y: Optional[float] = None
    who: str = ""


class HotpadBeepScanReq(BaseModel):
    folder: str
    freq_min: float = Field(default=800.0, ge=100, le=7500)
    freq_max: float = Field(default=6000.0, ge=200, le=7900)
    min_snr_db: float = Field(default=12.0, ge=4, le=40)
    cutoff_s: float = Field(default=30.0, gt=0, le=600)


class HotpadBeepApplyReq(BaseModel):
    folder: str
    t_start: float = Field(ge=0)
    t_stop: float = Field(gt=0)
    cutoff_s: float = Field(default=30.0, gt=0, le=600)


class HotpadEndpointReq(BaseModel):
    folder: str
    t_start: float = Field(ge=0)
    t_end: Optional[float] = Field(default=None, ge=0)
    cutoff_s: float = Field(default=30.0, gt=0, le=600)
    censored: bool = False
    event_id: str = ""
    event_code: str = ""
    event_label: str = ""
    reviewer: str = ""


class ReviewApi(ApiArea):
    def __init__(self, ctx: AppContext, touch_backup: Callable[[], None]) -> None:
        self._touch_backup = touch_backup
        self._previews: dict[str, str] = {}  # result folder -> "fut" / error message
        self.pose = pose_mod.PoseRunner()
        self.pose.on_done = touch_backup
        self.pose_train = pose_train.PoseTrainRunner()
        super().__init__(ctx)

    def register(self) -> None:
        self.route("/api/review/subjects", self.review_subjects, "GET")
        self.route("/api/review/agreement", self.review_agreement, "GET")
        self.route("/api/review/validation", self.review_validation, "GET")
        self.route("/api/review/validation.csv", self.review_validation_csv, "GET")
        self.route("/api/review/validation/sample", self.validation_sample_get, "GET")
        self.route("/api/review/validation/sample", self.validation_sample_draw, "POST")
        self.route("/api/review/validation/guide", self.validation_guide_get, "GET")
        self.route("/api/review/validation/ai", self.validation_ai_score, "POST")
        self.route("/api/review/validation/subject", self.validation_subject, "GET")
        self.route("/api/review/validation/subject", self.validation_score, "PUT")
        self.route("/api/review/validation/adjudication", self.validation_adjudication, "GET")
        self.route("/api/review/validation/adjudication", self.validation_adjudication_save, "PUT")
        self.route("/api/review/subject", self.review_subject, "GET")
        self.route("/api/review/subject", self.review_save, "PUT")
        self.route("/api/review/threshold", self.review_threshold, "GET")
        self.route("/api/review/threshold", self.review_threshold_set, "PUT")
        self.route("/api/review/video", self.review_video, "GET")
        self.route("/api/pose/models", self.pose_models_get, "GET")
        self.route("/api/pose/models", self.pose_models_put, "PUT")
        self.route("/api/review/pose", self.review_pose, "GET")
        self.route("/api/review/pose", self.review_pose_run, "POST")
        self.route("/api/review/pose/batch", self.review_pose_batch_status, "GET")
        self.route("/api/review/pose/batch", self.review_pose_batch_run, "POST")
        self.route("/api/review/pose/cancel", self.review_pose_cancel, "POST")
        self.route("/api/ai/settings", self.ai_settings_get, "GET")
        self.route("/api/ai/settings", self.ai_settings_put, "PUT")
        self.route("/api/review/ai-verdict", self.review_ai_verdict_get, "GET")
        self.route("/api/review/ai-verdict", self.review_ai_verdict, "POST")
        self.route("/api/review/local-model", self.review_local_model_status, "GET")
        self.route("/api/review/local-model/train", self.review_local_model_train, "POST")
        self.route("/api/review/ai-verdict/accept", self.review_ai_verdict_accept, "POST")
        self.route("/api/review/pose/ai-check", self.review_pose_ai_check, "POST")
        self.route("/api/review/pose/train", self.review_pose_train_status, "GET")
        self.route("/api/review/pose/train", self.review_pose_train_start, "POST")
        self.route("/api/review/pose/train", self.review_pose_train_reset, "DELETE")
        self.route("/api/review/pose/fix", self.review_pose_fix, "PUT")
        self.route("/api/review/preview", self.review_preview, "POST")
        self.route("/api/review/hotpad/beeps", self.review_hotpad_beeps, "POST")
        self.route("/api/review/hotpad/beeps/apply", self.review_hotpad_beeps_apply, "PUT")
        self.route("/api/review/hotpad/endpoint", self.review_hotpad_endpoint, "PUT")

    def review_subjects(self) -> dict[str, Any]:
        return {"subjects": review.subjects(self.ctx.project())}

    def _subject_folder(self, p: Project, folder: str) -> Path:
        try:
            return review.subject_folder(p, folder)
        except ValueError as exc:  # a folder outside the project's results: 400, not a server error
            raise self.ctx.bad(exc) from exc

    def _review_detail(self, p: Project, folder: str) -> dict[str, Any]:
        try:
            d = review.subject_detail(p, folder)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        d["preview_state"] = self._previews.get(d["folder"], "")
        return d

    def review_agreement(self) -> dict[str, Any]:
        return agreement.compute(self.ctx.project())

    def review_validation(self) -> dict[str, Any]:
        return validation.compute(self.ctx.project())

    def review_validation_csv(self) -> PlainTextResponse:
        return PlainTextResponse(validation.to_csv(validation.compute(self.ctx.project())), media_type="text/csv")

    def validation_sample_get(self) -> dict[str, Any]:
        p = self.ctx.project()
        smp = validation_sample.load(p)
        items = []
        for it in (smp or {}).get("items", []):
            scorers = validation_sample.load_scores(Path(it["folder"]))
            items.append({**it, "kind": it.get("kind", "letra"),
                          "scorers": [{"name": n, "marks": len(v["marks"]), "complete": v["complete"]} for n, v in sorted(scorers.items())],
                          "marks": sum(len(v["marks"]) for v in scorers.values()),
                          "complete": any(v["complete"] for v in scorers.values()),
                          "complete_count": sum(1 for v in scorers.values() if v["complete"])})
        return {"drawn": bool(smp), "seed": (smp or {}).get("seed"), "share": (smp or {}).get("share"),
                "when": (smp or {}).get("drawn"), "items": items}

    def validation_sample_draw(self, req: SampleReq) -> dict[str, Any]:
        p = self.ctx.project()
        validation_sample.draw(p, req.share, req.seed, audit.who(req.who))
        return self.validation_sample_get()

    def validation_guide_get(self, reviewer: str = "") -> dict[str, Any]:
        return validation_guide.guide(self.ctx.project(), audit.who(reviewer))

    def validation_ai_score(self, req: ValidationAIReq) -> dict[str, Any]:
        p = self.ctx.project()
        if not validation_sample.in_sample(p, req.folder):
            raise self.ctx.bad(ValueError("A felvétel nincs a validációs mintában."))
        d = self._review_detail(p, req.folder)
        if not d["video"]:
            raise HTTPException(status_code=404, detail="A videó nem található")
        try:
            rec = validation_ai.score_recording(p, Path(d["folder"]), Path(d["video"]), confirm_upload=req.confirm_upload)
        except validation_ai.ConsentRequired as exc:
            return {"needs_consent": True, "message": str(exc)}
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"AI hiba: {exc}") from exc
        return {"marks": len(rec["marks"]), "model": rec["model"], "sheets": rec["sheets"], "truncated": bool(rec.get("truncated"))}

    def validation_subject(self, folder: str, reviewer: str = "") -> dict[str, Any]:
        try:
            return validation_sample.detail(self.ctx.project(), folder, reviewer)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc

    def validation_adjudication(self, folder: str) -> dict[str, Any]:
        """The marks only one of the two scorers made (without saying whose) and the adjudicator's verdicts so far."""
        p = self.ctx.project()
        if not validation_sample.in_sample(p, folder):
            raise self.ctx.bad(ValueError("A felvétel nincs a validációs mintában."))
        f = Path(folder)
        return {"disagreements": validation_sample.disagreements(f), "adjudication": validation_sample.load_adjudication(f)}

    def validation_adjudication_save(self, req: AdjudicationReq) -> dict[str, Any]:
        try:
            return validation_sample.save_adjudication(self.ctx.project(), req.folder, req.decisions, req.complete,
                                                       audit.who(req.adjudicator))
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc

    def validation_score(self, req: ValidationScore) -> dict[str, Any]:
        try:
            return validation_sample.save_score(self.ctx.project(), req.folder, [m.model_dump() for m in req.marks],
                                                req.complete, audit.who(req.reviewer), req.latency_s)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc

    def review_subject(self, folder: str) -> dict[str, Any]:
        return self._review_detail(self.ctx.project(), folder)

    def review_save(self, req: ReviewSave) -> dict[str, Any]:
        p = self.ctx.project()
        try:
            review.save_decisions(
                p,
                req.folder,
                req.decisions,
                [a.model_dump() for a in req.added],
                audit.who(req.reviewer),
                req.types,
                req.blind,
            )
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        d = self._review_detail(p, req.folder)
        audit.log(p.folder, "atnezes", {"animal": d["animal"], "test": d["test"], "session": d["session"], "summary": d["summary"],
                                        "blind": d.get("blind", False)},
                  who=audit.who(req.reviewer), key=d["folder"])
        return d

    def review_threshold(self) -> dict[str, Any]:
        return thresholds.suggest(self.ctx.project())

    def review_threshold_set(self, req: ThresholdReq) -> dict[str, Any]:
        p = self.ctx.project()
        try:
            src = thresholds.provenance(thresholds.suggest(p), req.depth_mm, req.depth_px)
            data = thresholds.apply(p, req.depth_mm, req.depth_px, audit.who(req.who), src or None)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        audit.log(p.folder, "kuszob", {"depth_mm": data.get("depth_mm"), "depth_px": data.get("depth_px"), "source": data.get("source")},
                  who=audit.who(req.who))
        return thresholds.suggest(p)

    def review_video(self, folder: str, preview: bool = False) -> FileResponse:
        p = self.ctx.project()
        d = self._review_detail(p, folder)
        if preview:
            f = Path(d["folder"]) / review.PREVIEW_FILE
            if not f.is_file():
                raise HTTPException(status_code=404, detail="Még nincs előnézet")
            return FileResponse(f, media_type="video/mp4")
        if not d["video"]:
            raise HTTPException(status_code=404, detail="A videó nem található")
        v = Path(d["video"])
        media = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}.get(v.suffix.lower(),
                                                                                                              "application/octet-stream")
        return FileResponse(v, media_type=media)

    def pose_models_get(self) -> dict[str, Any]:
        with self.ctx.lock:
            proj = self.ctx.state["project"]
        eng = ana_engine.find_engine()
        eng_dir = eng.folder if eng else None
        pdir = proj.folder if proj else None
        custom_l = pose_mod.custom_model_setting("ladder")
        custom_h = pose_mod.custom_model_setting("hotpad")
        return {
            "active": {
                "ladder": pose_mod.resolve_model_info(eng_dir, "static", pdir),
                "hotpad": pose_mod.resolve_model_info(eng_dir, "hotpad", pdir),
            },
            "custom": {
                "ladder": str(custom_l) if custom_l else "",
                "hotpad": str(custom_h) if custom_h else "",
            },
            "recommended_dir": str(pose_mod.models_dir()),
            "discovered": pose_mod.discover_pose_models(pdir, eng_dir),
        }

    def pose_models_put(self, req: PoseModelReq) -> dict[str, Any]:
        try:
            pose_mod.save_custom_model(req.kind, req.path)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        return self.pose_models_get()

    def review_pose(self, folder: str) -> dict[str, Any]:
        p = self.ctx.project()
        f = self._subject_folder(p, folder)
        return {**pose_mod.state(f), "runner": self.pose.status(str(f)), "batch": self.pose.batch_status()}

    def review_pose_run(self, req: PoseReq) -> dict[str, Any]:
        p = self.ctx.project()
        d = self._review_detail(p, req.folder)
        if not d["video"]:
            raise HTTPException(status_code=404, detail="A videó nem található")
        engine = ana_engine.find_engine()
        if engine is None:
            raise HTTPException(status_code=409, detail="Nem található az elemző motor")
        f = Path(d["folder"])
        try:
            self.pose.start(engine.python, engine.folder, f, Path(d["video"]), req.start, req.end,
                        runs_only=req.runs_only, high_accuracy=req.high_accuracy)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        return {**pose_mod.state(f), "runner": self.pose.status(str(f)), "batch": self.pose.batch_status()}

    def review_pose_batch_status(self) -> dict[str, Any]:
        self.ctx.project()
        return self.pose.batch_status()

    def review_pose_batch_run(self, req: PoseBatchReq) -> dict[str, Any]:
        p = self.ctx.project()
        engine = ana_engine.find_engine()
        if engine is None:
            raise HTTPException(status_code=409, detail="Nem található az elemző motor")
        items: list[tuple[Path, Path, str]] = []
        for fstr in req.folders:
            d = self._review_detail(p, fstr)
            if not d["video"]:
                continue
            f = Path(d["folder"])
            if req.only_missing and (f / pose_mod.POSE_FILE).is_file():
                continue
            items.append((f, Path(d["video"]), f"{d['animal']} ({d['session']})"))
        try:
            self.pose.start_batch(engine.python, engine.folder, items, runs_only=req.runs_only,
                              high_accuracy=req.high_accuracy)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        return self.pose.batch_status()

    def review_pose_cancel(self) -> dict[str, Any]:
        self.ctx.project()
        self.pose.cancel()
        return self.pose.batch_status()

    def ai_settings_get(self) -> dict[str, Any]:
        return pose_ai.ai_settings_public()

    def ai_settings_put(self, req: AISettingsReq) -> dict[str, Any]:
        try:
            return pose_ai.save_ai_settings(
                provider=req.provider,
                api_key=req.api_key,
                model=req.model,
                base_url=req.base_url,
                clear=req.clear,
            )
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc

    def review_ai_verdict_get(self, folder: str) -> dict[str, Any]:
        f = Path(self._review_detail(self.ctx.project(), folder)["folder"])
        return {"ai": ai_verdict.load(f), "compare": ai_verdict.compare(f)}

    def review_ai_verdict(self, req: AIVerdictReq) -> dict[str, Any]:
        proj = self.ctx.project()
        d = self._review_detail(proj, req.folder)
        if not d["video"]:
            raise HTTPException(status_code=404, detail="A videó nem található")
        f = Path(d["folder"])
        try:
            res = ai_verdict.verify_events(
                f, Path(d["video"]), event_ids=req.event_ids, only_open=req.only_open, confirm_upload=req.confirm_upload,
                limit=6, project=proj, provider=req.provider, model=req.model, base_url=req.base_url,
            )
        except ai_verdict.ConsentRequired as exc:
            return {"needs_consent": True, "message": str(exc)}
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"AI hiba: {exc}") from exc
        return {**res, "compare": ai_verdict.compare(f)}

    def review_local_model_status(self) -> dict[str, Any]:
        return local_model.status(self.ctx.project())

    def review_local_model_train(self) -> dict[str, Any]:
        try:
            return local_model.train(self.ctx.project())
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc

    def review_ai_verdict_accept(self, req: AIAcceptReq) -> dict[str, Any]:
        p = self.ctx.project()
        f = Path(self._review_detail(p, req.folder)["folder"])
        new = ai_verdict.accept(f, req.min_confidence)["decisions"]
        if new:
            prev = review.load_decisions(f)
            merged = {**prev["decisions"], **new}
            review.save_decisions(p, str(f), merged, prev["added"], str(prev.get("reviewer") or "AI"),
                                  types=prev["types"], blind=bool(prev.get("blind")))
            ai_verdict.mark_accepted(f, list(new))
        return {"accepted": len(new), "detail": self._review_detail(p, str(f)), "compare": ai_verdict.compare(f)}

    def review_pose_ai_check(self, req: PoseAICheckReq) -> dict[str, Any]:
        p = self.ctx.project()
        d = self._review_detail(p, req.folder)
        if not d["video"]:
            raise HTTPException(status_code=404, detail="A videó nem található")
        f = Path(d["folder"])
        frames = pose_ai.pick_suspect_frames(f, limit=8) if req.suspects else ([req.frame] if req.frame is not None else [])
        try:
            res = pose_ai.review_frames(
                f,
                Path(d["video"]),
                frames,
                apply=req.apply,
                model=req.model,
                provider=req.provider,
                base_url=req.base_url,
            )
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"AI hiba: {exc}") from exc
        return {**res, "state": pose_mod.state(f)}

    def review_pose_train_status(self) -> dict[str, Any]:
        p = self.ctx.project()
        return self.pose_train.status(p)

    def review_pose_train_start(self, req: PoseTrainReq) -> dict[str, Any]:
        p = self.ctx.project()
        engine = ana_engine.find_engine()
        if engine is None:
            raise HTTPException(status_code=409, detail="Nem található az elemző motor")
        try:
            self.pose_train.start(engine.python, engine.folder, p, req.kind, req.epochs)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        return self.pose_train.status(p)

    def review_pose_train_reset(self, kind: str = "ladder") -> dict[str, Any]:
        p = self.ctx.project()
        if kind not in ("ladder", "hotpad"):
            raise HTTPException(status_code=400, detail="Ismeretlen tanítási típus")
        pose_train.remove_custom_model(p.folder, kind)
        return self.pose_train.status(p)

    def review_pose_fix(self, req: PoseFixReq) -> dict[str, Any]:
        p = self.ctx.project()
        f = self._subject_folder(p, req.folder)
        xy = None if req.x is None or req.y is None else [req.x, req.y]
        try:
            fixes = pose_mod.save_fix(f, req.frame, req.point, xy, audit.who(req.who))
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        return {"fixed": len(fixes)}

    def review_preview(self, req: FolderOnly) -> dict[str, Any]:
        p = self.ctx.project()
        d = self._review_detail(p, req.folder)
        if not d["video"]:
            raise HTTPException(status_code=404, detail="A videó nem található")
        key = d["folder"]
        if self._previews.get(key) == "fut":
            return d

        def work() -> None:
            try:
                review.make_preview(Path(d["video"]), Path(key) / review.PREVIEW_FILE)
                self._previews.pop(key, None)
            except RuntimeError as exc:
                self._previews[key] = str(exc)
            except Exception as exc:  # noqa: BLE001 - e.g. FFmpeg cannot be started: never leave it "fut" for ever
                self._previews[key] = f"Az előnézet nem készült el: {exc}"

        self._previews[key] = "fut"
        threading.Thread(target=work, daemon=True).start()
        return self._review_detail(p, req.folder)

    async def review_hotpad_beeps(self, req: HotpadBeepScanReq) -> dict[str, Any]:
        p = self.ctx.project()
        try:
            f = review.subject_folder(p, req.folder)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        if review.subject_kind(f) != "hotpad":
            raise HTTPException(status_code=400, detail="A csippanás-keresés csak hotpad felvételhez érhető el")
        ev = review.load_events(f)
        video = review.find_video(f, ev["video_name"])
        if video is None:
            raise HTTPException(status_code=404, detail="A videó nem található")
        try:
            res = await asyncio.to_thread(
                hotpad_beep.detect_video_beeps,
                video, req.freq_min, req.freq_max, req.min_snr_db, req.cutoff_s,
            )
        except (OSError, ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        stem = hotpad_beep._safe_id(review.subject_stem(f))
        (f / f"egyed_{stem}{hotpad_beep.BEEP_CACHE_SUFFIX}").write_text(
            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        return res

    def review_hotpad_beeps_apply(self, req: HotpadBeepApplyReq) -> dict[str, Any]:
        p = self.ctx.project()
        try:
            f = review.subject_folder(p, req.folder)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        if review.subject_kind(f) != "hotpad":
            raise HTTPException(status_code=400, detail="A csippanás-idő csak hotpad felvételre menthető")
        try:
            applied = hotpad_beep.apply_beep_times_to_subject(f, req.t_start, req.t_stop, req.cutoff_s)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        review.save_hotpad_endpoint(
            p,
            req.folder,
            {
                "t_start": applied["t_start"],
                "t_end": applied["t_stop"],
                "raw_latency_s": applied["raw_latency_s"],
                "latency_s": applied["latency_s"],
                "cutoff_s": req.cutoff_s,
                "censored": applied["censored"],
                "source": applied["source"],
                "event_id": "",
                "event_code": "BEEP_STOP",
                "event_label": "Vég csippanás",
            },
        )
        audit.log(
            p.folder,
            "hotpad_csippanas",
            {"animal": review.subject_stem(f), "session": f.parent.name, **applied},
            key=str(f),
        )
        self._touch_backup()
        return {**self._review_detail(p, req.folder), "beep_applied": applied}

    def review_hotpad_endpoint(self, req: HotpadEndpointReq) -> dict[str, Any]:
        p = self.ctx.project()
        try:
            f = review.subject_folder(p, req.folder)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        if review.subject_kind(f) != "hotpad":
            raise HTTPException(status_code=400, detail="A mérés vége csak hotpad felvételre menthető")
        try:
            ep = hotpad_beep.apply_hotpad_endpoint_to_subject(
                f,
                req.t_start,
                t_end=req.t_end,
                cutoff_s=req.cutoff_s,
                censored=req.censored,
                event_id=req.event_id,
                event_code=req.event_code,
                event_label=req.event_label,
            )
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        review.save_hotpad_endpoint(p, req.folder, ep, confirm_event_id=req.event_id, reviewer=audit.who(req.reviewer))
        audit.log(
            p.folder,
            "hotpad_vegpont",
            {"animal": review.subject_stem(f), "session": f.parent.name, **ep},
            who=audit.who(req.reviewer),
            key=str(f),
        )
        self._touch_backup()
        return {**self._review_detail(p, req.folder), "endpoint_applied": ep}
