"""Analysis endpoints: engine and packages, the job queue, interrupted runs, results and their import.

The class also owns the job queue and the package installer; other areas reach them as ``jobs``, ``installer`` and ``missing``."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import HTTPException
from pydantic import BaseModel, Field

from ..core import audit
from ..core import settings as ana_settings
from ..core.project import CALIB_DIR, Project, open_project
from ..modules.analysis import calib_link
from ..modules.analysis import engine as ana_engine
from ..modules.analysis import import_results as ana_imp_res
from ..modules.analysis import inventory as ana_inv
from ..modules.analysis import jobs as ana_jobs
from ..modules.analysis import resume as ana_resume
from .base import ApiArea
from .context import AppContext


class FolderReq(BaseModel):
    folder: str


class RunReq(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=2000)
    kinds: dict[str, str] = Field(default_factory=dict)  # test -> analysis kind
    runs: int = Field(default=3, ge=1, le=10)
    gate_cm: float = Field(default=60.0, gt=0, le=500)
    cutoff_s: float = Field(default=30.0, gt=0, le=600)
    score_cap_s: float = Field(default=20.0, ge=0, le=600)
    beep_freq_min: float = Field(default=800.0, ge=100, le=7500)
    beep_freq_max: float = Field(default=6000.0, ge=200, le=7900)
    beep_min_snr: float = Field(default=12.0, ge=4, le=40)
    report_video: bool = True  # False: no annotated hot-plate audit video (saves up to half of the run time)
    workers: int = Field(default=0, ge=0, le=16)  # 0 = sized to this computer
    cfr: bool = True  # variable-frame-rate recordings are analysed from a constant-rate copy


class ResumeReq(BaseModel):
    out_dir: str


class ParallelReq(BaseModel):
    parallel: int = Field(default=1, ge=1, le=4)


class CancelReq(BaseModel):
    id: Optional[int] = None


class ImportResultsPreviewReq(BaseModel):
    folder: str
    video_folder: str = ""
    test: str = ""


class ImportResultsReq(BaseModel):
    folder: str
    session: str
    test: str = ""
    video_folder: str = ""
    add_unknown: bool = True
    overwrite: bool = True


class AnalysisApi(ApiArea):
    def __init__(self, ctx: AppContext, touch_backup: Callable[[], None], setup: Callable[[Project], Any], project_json: Callable[[Project], dict[str, Any]]) -> None:
        self._touch_backup = touch_backup
        self._setup = setup
        self._project_json = project_json
        self.jobs = ana_jobs.JobRunner()
        self.jobs.on_done = touch_backup
        try:
            self.jobs.set_parallel(int(ana_settings.load().get("analysis_parallel", 1)))
        except (TypeError, ValueError):
            pass
        self.jobs.calibrate = self._job_calibrations
        self.installer = ana_engine.Installer()
        self._pkg_cache: dict[tuple[str, tuple[str, ...]], list[str]] = {}
        self._pkg_cache_gen = [0]  # installer generation the cache belongs to
        super().__init__(ctx)

    def register(self) -> None:
        self.route("/api/analysis/engine", self.analysis_engine, "GET")
        self.route("/api/analysis/engine", self.analysis_engine_set, "PUT")
        self.route("/api/analysis/engine", self.analysis_engine_bundled, "DELETE")
        self.route("/api/analysis/engine/install", self.analysis_engine_install, "POST")
        self.route("/api/analysis/run", self.analysis_run, "POST")
        self.route("/api/analysis/interrupted", self.analysis_interrupted, "GET")
        self.route("/api/analysis/resume", self.analysis_resume, "POST")
        self.route("/api/analysis/jobs", self.analysis_jobs, "GET")
        self.route("/api/analysis/parallel", self.analysis_parallel, "POST")
        self.route("/api/analysis/cancel", self.analysis_cancel, "POST")
        self.route("/api/analysis/results", self.analysis_results, "GET")
        self.route("/api/analysis/import-results/preview", self.analysis_import_results_preview, "POST")
        self.route("/api/analysis/import-results", self.analysis_import_results, "POST")
        self.route("/api/analysis/open", self.analysis_open, "POST")

    def _job_calibrations(self, job: ana_jobs.Job, folder: Path, names: list[str]) -> dict[str, Any]:
        """Marker calibration of each ladder video (own markers, else a saved calibration); {} = none set up."""
        p = open_project(job.out_dir.parents[2])  # <project>/eredmenyek/<test>/<session>
        cdir = p.folder / CALIB_DIR
        if not p.ladder and not any(cdir.glob("*.json")):
            return {}
        return calib_link.resolve(p, self._setup(p), job.session, {n: folder / n for n in names}, cdir, log=job.log.append)

    def missing(self, python: str, packages: Optional[dict[str, str]] = None, refresh: bool = False) -> list[str]:
        """Cached ``missing_packages`` (each check starts a Python process); forgotten after every install run."""
        pk = packages or ana_engine.PACKAGES
        gen = self.installer.generation
        if gen != self._pkg_cache_gen[0] or self.installer.status()["state"] == "fut":
            self._pkg_cache.clear()  # nothing cached while packages are being installed
            self._pkg_cache_gen[0] = gen
        key = (python, tuple(sorted(pk)))
        if refresh or key not in self._pkg_cache:
            self._pkg_cache[key] = ana_engine.missing_packages(python, pk)
        return list(self._pkg_cache[key])

    def engine_json(self, refresh: bool = False) -> dict[str, Any]:
        e = ana_engine.find_engine()
        if e is None:
            return {"found": False, "engine": None, "missing": [], "installer": self.installer.status()}
        return {"found": True, "engine": e.to_json(), "missing": self.missing(e.python, refresh=refresh), "installer": self.installer.status()}

    def analysis_engine(self, refresh: bool = False) -> dict[str, Any]:
        return self.engine_json(refresh)

    def analysis_engine_set(self, req: FolderReq) -> dict[str, Any]:
        """Use another MouseAnalyzer folder instead of the bundled engine (optional)."""
        try:
            ana_engine.set_engine_folder(req.folder)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        return self.engine_json()

    def analysis_engine_bundled(self) -> dict[str, Any]:
        ana_engine.use_bundled()
        return self.engine_json()

    def analysis_engine_install(self) -> dict[str, Any]:
        e = ana_engine.find_engine()
        if e is None:
            raise HTTPException(status_code=409, detail="Nincs elemző motor")
        if self.jobs.busy():
            raise HTTPException(status_code=409, detail="Elemzés közben nem telepíthető csomag")
        missing = self.missing(e.python, {**ana_engine.PACKAGES, **ana_engine.EXTRA_PACKAGES}, refresh=True)
        if not missing:
            return self.engine_json(refresh=True)
        self._pkg_cache.clear()
        self.installer.start(e.python, missing)
        return self.engine_json()

    def analysis_run(self, req: RunReq) -> dict[str, Any]:
        p = self.ctx.project()
        engine = ana_engine.find_engine()
        if engine is None:
            raise HTTPException(status_code=409, detail="Nem található az elemző motor")
        if self.installer.status()["state"] == "fut":
            raise HTTPException(status_code=409, detail="Előbb várd meg, amíg a csomagok települnek")
        known = {i["path"]: i for i in ana_inv.scan(p)}
        groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for path in req.paths:
            item = known.get(path)
            if item is None or item["status"] == "ismeretlen":
                raise HTTPException(status_code=400, detail=f"Nem tudni, kié ez a videó: {Path(path).name}")
            if item["status"] == "javasolt":
                raise HTTPException(status_code=400, detail=f"Az azonosítás csak javaslat, erősítsd meg: {Path(path).name}")
            if item["status"] in ("rövid", "nem állat"):
                raise HTTPException(status_code=400, detail=f"Ez nem elemezhető felvétel ({item['warning']}): {Path(path).name}")
            if item["test"] not in ana_inv.KINDS:
                raise HTTPException(status_code=400, detail=f"Ehhez a teszthez nincs elemző: {item['test']} ({item['name']})")
            groups.setdefault((item["test"], item["session"]), []).append(item)
        if not groups:
            raise HTTPException(status_code=400, detail="Válassz ki legalább egy videót")
        opts = {
            "runs": req.runs,
            "gate_cm": req.gate_cm,
            "cutoff_s": req.cutoff_s,
            "score_cap_s": req.score_cap_s,
            "beep_freq_min": req.beep_freq_min,
            "beep_freq_max": req.beep_freq_max,
            "beep_min_snr": req.beep_min_snr,
            "cfr": req.cfr,
            "report_video": req.report_video,
            "workers": req.workers,
        }
        for (test, session), items in sorted(groups.items()):
            allowed = [k for k, _ in ana_inv.KINDS[test]]
            kind = req.kinds.get(test) or allowed[0]
            if kind not in allowed:
                raise HTTPException(status_code=400, detail=f"Ismeretlen elemzési mód: {kind}")
            self.jobs.submit(engine, kind, test, session, items, ana_inv.out_dir(p, test, session), opts)
        return self.jobs.status()

    def analysis_interrupted(self) -> dict[str, Any]:
        runs = ana_resume.interrupted(self.ctx.project().folder, self.jobs.active_dirs())
        return {"runs": [{k: v for k, v in r.items() if k not in ("videos", "options")} | {"left": len(r["videos"])} for r in runs]}

    def analysis_resume(self, req: ResumeReq) -> dict[str, Any]:
        p = self.ctx.project()
        engine = ana_engine.find_engine()
        if engine is None:
            raise HTTPException(status_code=409, detail="Nem található az elemző motor")
        if self.installer.status()["state"] == "fut":
            raise HTTPException(status_code=409, detail="Előbb várd meg, amíg a csomagok települnek")
        run = next((r for r in ana_resume.interrupted(p.folder, self.jobs.active_dirs()) if r["out_dir"] == req.out_dir), None)
        if run is None:
            raise HTTPException(status_code=404, detail="Nincs ilyen megszakadt elemzés")
        if not run["videos"]:
            ana_resume.clear_marker(Path(run["out_dir"]))  # nothing left to run (all done, or the video files are gone): close it
            return self.jobs.status()
        self.jobs.submit(engine, run["kind"], run["test"], run["session"], run["videos"], Path(run["out_dir"]), run["options"])
        return self.jobs.status()

    def analysis_jobs(self) -> dict[str, Any]:
        return self.jobs.status()

    def analysis_parallel(self, req: ParallelReq) -> dict[str, Any]:
        """How many engine analyses may run at once (they share the GPU, so the default is one)."""
        self.jobs.set_parallel(req.parallel)
        ana_settings.save({"analysis_parallel": req.parallel})
        return self.jobs.status()

    def analysis_cancel(self, req: CancelReq) -> dict[str, Any]:
        self.jobs.cancel(req.id)
        return self.jobs.status()

    def analysis_results(self) -> dict[str, Any]:
        return {"results": ana_inv.results(self.ctx.project())}

    def analysis_import_results_preview(self, req: ImportResultsPreviewReq) -> dict[str, Any]:
        try:
            return ana_imp_res.preview_import(self.ctx.project(), req.folder, req.video_folder, req.test)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc

    def analysis_import_results(self, req: ImportResultsReq) -> dict[str, Any]:
        p = self.ctx.project()
        try:
            res = ana_imp_res.import_folder(
                p,
                req.folder,
                req.session,
                test=req.test,
                video_folder=req.video_folder,
                add_unknown=req.add_unknown,
                overwrite=req.overwrite,
            )
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        audit.log(p.folder, "import_eredmeny", res)
        self._touch_backup()
        return {**res, "results": ana_inv.results(p), "project": self._project_json(p)}

    def analysis_open(self, req: FolderReq) -> dict[str, Any]:
        p = self.ctx.project()
        f = Path(req.folder).resolve()
        root = p.folder.resolve()
        if f != root and root not in f.parents:
            raise HTTPException(status_code=400, detail="Csak a projekt mappáján belül nyitható meg mappa")
        if not f.is_dir():
            raise HTTPException(status_code=404, detail="A mappa nem létezik")
        ana_engine.open_folder(f)
        return {"opened": str(f)}
