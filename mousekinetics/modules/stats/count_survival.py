"""Models for counts and for times to an event, fitted on the individual runs/measurements.

* Ladder foot faults are counts per run: a Poisson or negative-binomial GEE (animal = cluster, exchangeable working
  correlation, robust standard errors) with ``log(exposure)`` as the offset. The exposure is the step count the pose
  analysis counted (``Lepesek_Db``); only when a run has none, the estimated number of steps (step cadence x crossing
  time), and the result says which. The crossing time is the last resort. This is a population-averaged model (GEE), not
  the random-effects GLMM of the main report (``engine/stats_engine.py``), so the numbers differ; the result says so.
* Hot-plate latency is a time to an event that is cut off at the score cap (an animal still on the plate is censored).
  The censoring rule and the cap come from the main report's engine (``hotpad_censored``, the row's own
  ``Pontozasi_Plafon_mp``); rows scored with different caps are not compared.
  Cox model ``time ~ time-point * factor``; with several time points per animal the standard errors are cluster-robust
  by animal (no frailty term). Several measurements of one animal at one time point are aggregated explicitly: the
  first one is used and the number left out is reported.

``statsmodels`` is optional; without it the result says so.
"""

from __future__ import annotations

import importlib.util
import math
import sys
import warnings
from pathlib import Path
from typing import Any

from ...core.animals import included
from ...core.project import Project
from ..export import run_export as rex
from .factorial import _bh, _label

MIN_ANIMALS = 4
GEE_NOTE = ("GEE (populációs átlag, állatonkénti klaszter-robusztus SE): felfedező nézet. A fő riport kevert modellt (GLMM, "
            "állatonkénti random hatás) használ, ezért az értékek eltérhetnek.")


def engine() -> Any:
    """The bundled statistics engine (``engine/stats_engine.py``): its hot plate rules are the ones of the main report."""
    mod = sys.modules.get("stats_engine")
    if mod is not None and hasattr(mod, "hotpad_censored"):
        return mod
    path = Path(__file__).resolve().parents[2] / "engine" / "stats_engine.py"
    spec = importlib.util.spec_from_file_location("stats_engine", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["stats_engine"] = mod
    spec.loader.exec_module(mod)
    return mod


def _levels(p: Project, factors: list[str]) -> dict[str, dict[str, str]]:
    _, rows = p.animals()
    return {str(r.get("Egyed_ID", "")).strip(): {f: (r.get(f) or "").strip() for f in factors} for r in included(rows)}


def _load(p: Project, use_review: bool) -> dict[str, Any]:
    sessions = [{"key": s.key, "name": s.name, "date": s.date} for s in p.sessions]
    return rex.load({"project": str(p.folder), "sessions": sessions, "use_review": bool(use_review)})


def _wald(fitted: Any, names: dict[str, str]) -> list[dict[str, Any]]:
    out = []
    tab = fitted.wald_test_terms(scalar=True).table
    for term, row in tab.iterrows():
        if term == "Intercept":
            continue
        pv = float(row["pvalue"])
        out.append({"term": _label(str(term), names), "chi2": round(float(row["statistic"]), 4),
                    "df": int(row["df_constraint"]), "p_value": round(pv, 6) if math.isfinite(pv) else None})
    return out


def _fdr(terms_by_entry: list[list[dict[str, Any]]]) -> None:
    for term in sorted({t["term"] for ts in terms_by_entry for t in ts}):
        refs = [t for ts in terms_by_entry for t in ts if t["term"] == term]
        for t, q in zip(refs, _bh([t["p_value"] for t in refs]), strict=True):
            t["q_FDR"] = q


def exposure_of(run: dict[str, Any]) -> tuple[float | None, str]:
    """Exposure of a run and its kind: the counted steps (``steps``), else the estimated steps (cadence x crossing time,
    ``steps_estimated``), else the crossing time (``time``); (None, "") if none is known."""
    n = run.get("Lepesek_Db")
    if isinstance(n, (int, float)) and math.isfinite(n) and n > 0:
        return float(n), "steps"
    t = run.get("Teljes_Athaladasi_Ido_mp")
    c = run.get("Lepesfrekvencia_Hz")
    if isinstance(t, (int, float)) and isinstance(c, (int, float)) and t > 0 and c > 0 and math.isfinite(t * c):
        return max(1.0, float(c) * float(t)), "steps_estimated"
    if isinstance(t, (int, float)) and t > 0 and math.isfinite(t):
        return float(t), "time"
    return None, ""


def fit_counts(p: Project, factors: list[str], use_review: bool = True, outcome: str = "Mancs_Labhiba_Db",
               family: str = "negbin") -> dict[str, Any]:
    """Count model of ``outcome`` per run with a log-exposure offset; GEE clustered on the animal."""
    factors = [f for f in dict.fromkeys(factors) if f][:2]
    if not factors:
        return {"ready": False, "reason": "no_factor"}
    try:
        import numpy as np  # noqa: PLC0415
        import pandas as pd  # noqa: PLC0415
        import statsmodels.api as sm  # noqa: PLC0415
        import statsmodels.formula.api as smf  # noqa: PLC0415
    except ImportError:
        return {"ready": False, "reason": "no_statsmodels"}
    data = _load(p, use_review)
    level = _levels(p, factors)
    recs = []
    kinds: dict[str, int] = {}
    for r in data["runs"]:
        v = r.get(outcome)
        lv = level.get(r["Egyed_ID"])
        exp_v, kind = exposure_of(r)
        if not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 or not lv or any(not lv[f] for f in factors) or exp_v is None:
            continue
        kinds[kind] = kinds.get(kind, 0) + 1
        recs.append({"y": float(v), "animal": r["Egyed_ID"], "t": r["Meresi_alkalom"], "exposure": exp_v, "kind": kind,
                     **{f"f{i}": lv[f] for i, f in enumerate(factors)}})
    if not recs:
        return {"ready": False, "reason": "no_data"}
    # one exposure kind per model: offsets of different kinds are not comparable. The counted steps are preferred
    # whenever at least half of the runs have them; otherwise the most common kind (the result names it).
    kind = "steps" if kinds.get("steps", 0) * 2 >= len(recs) else max(kinds, key=lambda k: kinds[k])
    df = pd.DataFrame([r for r in recs if r["kind"] == kind])
    out: dict[str, Any] = {"ready": True, "outcome": outcome, "exposure": kind, "n_runs": len(df), "n_animals": int(df["animal"].nunique()),
                           "runs_per_animal": round(len(df) / max(1, df["animal"].nunique()), 2), "dropped_runs": len(recs) - len(df),
                           "model": "GEE", "terms": [], "error": "", "model_note": GEE_NOTE,
                           "exposure_note": {"steps": "a számolt lépésszám (Lepesek_Db)",
                                             "steps_estimated": "becsült lépésszám (kadencia × áthaladási idő): nincs számolt lépés",
                                             "time": "áthaladási idő: nincs sem számolt, sem becsülhető lépésszám"}[kind]}
    if df["animal"].nunique() < MIN_ANIMALS or df["t"].nunique() < 1:
        return {**out, "error": "too_few_data"}
    names = {"t": "time", **{f"f{i}": f for i, f in enumerate(factors)}}
    terms = " * ".join(f"C(f{i})" for i in range(len(factors)))
    formula = f"y ~ C(t) * {terms}" if df["t"].nunique() > 1 else f"y ~ {terms}"
    off = np.log(df["exposure"].to_numpy())
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            fam = sm.families.Poisson()
            if family == "negbin":
                pois = smf.glm(formula, df, family=sm.families.Poisson(), offset=off).fit()
                mu = pois.fittedvalues.to_numpy()
                dof = max(1, len(df) - len(pois.params))
                alpha = float(np.sum(((df["y"].to_numpy() - mu) ** 2 - mu) / np.maximum(mu, 1e-9) ** 2) / dof)
                alpha = min(max(alpha, 1e-4), 50.0)
                fam = sm.families.NegativeBinomial(alpha=alpha)
                out["alpha"] = round(alpha, 4)
                out["model"] = "GEE negative binomial"
            else:
                out["model"] = "GEE Poisson"
            fitted = smf.gee(formula, "animal", df, family=fam, offset=off, cov_struct=sm.cov_struct.Exchangeable()).fit()
        out["terms"] = _wald(fitted, names)
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {exc}"[:160]
    out["formula"] = f"{formula} + offset(log {kind})"
    _fdr([out["terms"]])
    return out


def fit_survival(p: Project, factors: list[str], use_review: bool = True, include_undecided: bool = False) -> dict[str, Any]:
    """Cox model of the hot-plate latency (censored at the cap), time point x factor, robust by animal.

    Censoring and cap follow the main report: the row's own ``Pontozasi_Plafon_mp``, and a source that is a maximum, a
    video end or a value at the cap is censored. A trial with no detected reaction and no decision is left out (counted),
    unless ``include_undecided``."""
    factors = [f for f in dict.fromkeys(factors) if f][:2]
    if not factors:
        return {"ready": False, "reason": "no_factor"}
    try:
        import pandas as pd  # noqa: PLC0415
        import statsmodels.formula.api as smf  # noqa: PLC0415
    except ImportError:
        return {"ready": False, "reason": "no_statsmodels"}
    data = _load(p, use_review)
    level = _levels(p, factors)
    se = engine()
    seen: set[tuple[str, str]] = set()
    recs = []
    dropped = 0
    undecided = 0
    for r in data["hot"]:
        v = r.get("Allat_Ideje_mp")
        lv = level.get(r["Egyed_ID"])
        if not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0 or not lv or any(not lv[f] for f in factors):
            continue
        src = r.get("Allat_Ideje_Forras")
        if se.hotpad_undecided(src) and not include_undecided:
            undecided += 1
            continue
        key = (r["Egyed_ID"], r["Meresi_alkalom"])
        if key in seen:  # several measurements of one animal at one time point: the first is used, the rest are counted
            dropped += 1
            continue
        seen.add(key)
        cap = se.hotpad_cap(r.get("Pontozasi_Plafon_mp"))
        recs.append({"animal": r["Egyed_ID"], "t": r["Meresi_alkalom"], "time": min(float(v), cap), "cap": cap,
                     "event": 0 if se.hotpad_censored(src, float(v), cap) else 1,
                     **{f"f{i}": lv[f] for i, f in enumerate(factors)}})
    caps = sorted({x["cap"] for x in recs})
    if len(caps) > 1:  # latencies scored with different caps are not comparable (the main report refuses them too)
        return {"ready": False, "reason": "mixed_caps", "caps": caps}
    out: dict[str, Any] = {"ready": bool(recs), "cap_s": caps[0] if caps else None, "excluded_undecided": undecided,
                           "include_undecided": bool(include_undecided), "model": "Cox, cluster-robust by animal (no frailty)", "terms": [],
                           "aggregation": "first_per_animal_and_session", "dropped_measurements": dropped, "error": ""}
    if not recs:
        return {"ready": False, "reason": "no_data"}
    df = pd.DataFrame(recs)
    out.update({"n_animals": int(df["animal"].nunique()), "n_obs": len(df), "n_events": int(df["event"].sum()),
                "n_censored": int(len(df) - df["event"].sum())})
    if df["animal"].nunique() < MIN_ANIMALS or out["n_events"] < 3:
        return {**out, "error": "too_few_data"}
    names = {"t": "time", **{f"f{i}": f for i, f in enumerate(factors)}}
    terms = " * ".join(f"C(f{i})" for i in range(len(factors)))
    formula = f"time ~ C(t) * {terms}" if df["t"].nunique() > 1 else f"time ~ {terms}"
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            fitted = smf.phreg(formula, df, status=df["event"].to_numpy()).fit(groups=df["animal"].to_numpy()) \
                if df["t"].nunique() > 1 else smf.phreg(formula, df, status=df["event"].to_numpy()).fit()
        out["terms"] = _wald(fitted, names)
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {exc}"[:160]
    out["formula"] = formula
    _fdr([out["terms"]])
    return out
