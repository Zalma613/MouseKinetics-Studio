"""Statistics endpoints: overview, quality check, rung profile, explorer, test run and its files."""

from __future__ import annotations

from typing import Any, Callable, Optional

from fastapi import HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from ..core.project import Project
from ..modules.analysis import engine as ana_engine
from ..modules.journal import journal as jr
from ..modules.analysis import inventory as ana_inv
from ..modules.stats import explorer as st_exp
from ..modules.stats import count_survival as st_cs
from ..modules.stats import factorial as st_factorial
from ..modules.stats import quality_check as st_qc
from ..modules.stats import rung_profile as st_rung
from ..modules.stats import stats as st_mod
from .base import ApiArea
from .context import AppContext


class StatsSettings(BaseModel):
    sessions: list[str] = Field(default_factory=list)
    color: str = ""
    facet: str = ""
    use_review: bool = True
    covariate: str = ""
    primary: str = ""
    include_undecided_hotpad: bool = False
    approve_fallback_scale: bool = False
    comparisons: list[dict[str, str]] = Field(default_factory=list)


class UnlockReq(BaseModel):
    reason: str = ""


class StatsApi(ApiArea):
    def __init__(self, ctx: AppContext, missing: Callable[..., list[str]],
                 progress_matrix: Callable[[Project], dict[str, Any]]) -> None:
        self._missing = missing
        self._progress_matrix = progress_matrix
        self.runner = st_mod.StatsRunner()
        super().__init__(ctx)

    def register(self) -> None:
        self.route("/api/stats", self.stats_state, "GET")
        self.route("/api/stats/quality-check", self.stats_quality_check, "GET")
        self.route("/api/stats/rung-profile", self.stats_rung_profile, "GET")
        self.route("/api/stats/rung-profile.csv", self.stats_rung_profile_csv, "GET")
        self.route("/api/stats/explore", self.stats_explore, "GET")
        self.route("/api/stats/explore.csv", self.stats_explore_csv, "GET")
        self.route("/api/stats/model", self.stats_model, "GET")
        self.route("/api/stats/count-model", self.stats_count_model, "GET")
        self.route("/api/stats/survival-model", self.stats_survival_model, "GET")
        self.route("/api/stats/settings", self.stats_settings, "PUT")
        self.route("/api/stats/plan/lock", self.stats_plan_lock, "POST")
        self.route("/api/stats/plan/unlock", self.stats_plan_unlock, "POST")
        self.route("/api/stats/run", self.stats_run, "POST")
        self.route("/api/stats/status", self.stats_status, "GET")
        self.route("/api/stats/file", self.stats_file, "GET")

    def _stats_packages(self, e: Optional[ana_engine.Engine]) -> list[str]:
        if e is None:
            return list(st_mod.PACKAGES)
        # its own list: matplotlib is not among the analysis packages, so it was never reported missing here
        return self._missing(e.python, {x: x for x in st_mod.PACKAGES})

    def stats_state(self) -> dict[str, Any]:
        p = self.ctx.project()
        e = ana_engine.find_engine()
        return {"overview": st_mod.overview(p), "columns": st_mod.animal_columns(p), "settings": st_mod.load_settings(p), "primary_options": st_mod.primary_options(),
                "quantities": jr.load_quantities(p), "life_events": st_mod.life_events(p),
                "missing": self._stats_packages(e), "runner": self.runner.status(), "results": st_mod.results(p),
                "source_issues": ana_inv.source_issues(p)}

    def stats_quality_check(self) -> dict[str, Any]:
        p = self.ctx.project()
        return st_qc.run_quality_check(p, self._progress_matrix(p))

    def stats_rung_profile(self, use_review: bool = True) -> dict[str, Any]:
        return st_rung.compute_rung_profile(self.ctx.project(), use_review=use_review)

    def stats_rung_profile_csv(self, use_review: bool = True) -> Response:
        prof = st_rung.compute_rung_profile(self.ctx.project(), use_review=use_review)
        csv_txt = st_rung.rung_profile_csv(prof)
        return Response(
            csv_txt.encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="letrafok_hoterkep.csv"'},
        )

    def stats_explore(
        self,
        use_review: bool = True,
        group_col: str = "Csoport",
        stat_test: str = "auto",
        baseline: str = "",
        compare: str = "",
        min_group_n: int = 3,
    ) -> dict[str, Any]:
        return st_exp.explore(
            self.ctx.project(),
            use_review=use_review,
            group_col=group_col,
            stat_test=stat_test if stat_test in ("auto", "parametric", "nonparametric") else "auto",
            baseline=baseline,
            compare=compare,
            min_group_n=min_group_n,
        )

    def stats_model(self, factors: str = "Csoport", use_review: bool = True,
                    baseline: str = "", compare: str = "") -> dict[str, Any]:
        """Primary mixed model per measure; ``factors`` is a comma-separated list of animal-table columns."""
        return st_factorial.fit(self.ctx.project(), [f.strip() for f in factors.split(",")],
                                use_review=use_review, baseline=baseline, compare=compare)

    def stats_count_model(self, factors: str = "Csoport", use_review: bool = True, outcome: str = "Mancs_Labhiba_Db",
                          family: str = "negbin") -> dict[str, Any]:
        """Foot-fault counts per run: GEE with a log-exposure offset (steps, else crossing time)."""
        return st_cs.fit_counts(self.ctx.project(), [f.strip() for f in factors.split(",")], use_review=use_review,
                                outcome=outcome, family="poisson" if family == "poisson" else "negbin")

    def stats_survival_model(self, factors: str = "Csoport", use_review: bool = True) -> dict[str, Any]:
        """Hot-plate latency as a time to an event (censored at the cap): Cox model, robust by animal."""
        p = self.ctx.project()
        return st_cs.fit_survival(p, [f.strip() for f in factors.split(",")], use_review=use_review,
                                  include_undecided=bool(st_mod.load_settings(p).get("include_undecided_hotpad")))

    def stats_explore_csv(
        self,
        use_review: bool = True,
        group_col: str = "Csoport",
        stat_test: str = "auto",
        baseline: str = "",
        compare: str = "",
    ) -> Response:
        data = st_exp.explore(
            self.ctx.project(),
            use_review=use_review,
            group_col=group_col,
            stat_test=stat_test if stat_test in ("auto", "parametric", "nonparametric") else "auto",
            baseline=baseline,
            compare=compare,
        )
        csv_txt = "\ufeff" + st_exp.explore_csv(data)
        return Response(
            csv_txt.encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="osszehasonlitas_valtozas.csv"'},
        )

    def stats_settings(self, req: StatsSettings) -> dict[str, Any]:
        try:
            return {"settings": st_mod.save_settings(self.ctx.project(), req.model_dump())}
        except st_mod.PlanLocked as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    def stats_plan_lock(self, req: StatsSettings) -> dict[str, Any]:
        p = self.ctx.project()
        try:
            st_mod.save_settings(p, req.model_dump())
        except st_mod.PlanLocked:
            pass  # already locked: the lock stays as it is
        st_mod.lock_plan(p)
        return {"settings": st_mod.load_settings(p)}

    def stats_plan_unlock(self, req: UnlockReq) -> dict[str, Any]:
        p = self.ctx.project()
        try:
            st_mod.unlock_plan(p, req.reason)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"settings": st_mod.load_settings(p)}

    def stats_run(self, req: StatsSettings) -> dict[str, Any]:
        p = self.ctx.project()
        try:
            s = st_mod.save_settings(p, req.model_dump())
        except st_mod.PlanLocked:
            s = st_mod.load_settings(p)  # a locked plan runs as locked, whatever the form shows
        e = ana_engine.find_engine()
        if e is None:
            raise HTTPException(status_code=409, detail="Nem található a beépített statisztikai modul")
        if self._stats_packages(e):
            raise HTTPException(status_code=409, detail="Előbb telepítsd a hiányzó csomagokat az Elemzés lépésben")
        if not s["sessions"]:
            raise HTTPException(status_code=400, detail="Válassz legalább egy mérési alkalmat")
        if not s["comparisons"]:
            raise HTTPException(status_code=400, detail="Válassz legalább egy összehasonlítást (melyik oszlop szerint)")
        if not s.get("primary"):
            raise HTTPException(status_code=400, detail="Futtatás előtt válaszd ki az elsődleges végpontot (a Beállítások közt). Előre rögzített, hogy a többi eredmény feltáró maradjon.")
        try:
            self.runner.start(e.python, p, s)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"runner": self.runner.status()}

    def stats_status(self) -> dict[str, Any]:
        st = self.runner.status()
        out: dict[str, Any] = {"runner": st}
        if st["state"] != "fut":
            out["results"] = st_mod.results(self.ctx.project())
        return out

    def stats_file(self, name: str) -> FileResponse:
        try:
            f = st_mod.result_file(self.ctx.project(), name)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        media = {".png": "image/png", ".pdf": "application/pdf", ".csv": "text/csv"}.get(f.suffix.lower(), "application/octet-stream")
        disp = "inline" if f.suffix.lower() in (".png", ".pdf") else "attachment"
        return FileResponse(f, media_type=media, filename=f.name, content_disposition_type=disp)
