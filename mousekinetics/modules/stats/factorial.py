"""Primary analysis for factorial designs: one linear mixed model per measure.

``y ~ time * factor A * factor B (+ (1 | animal))``: every animal is measured at several sessions, so the animal is a
random intercept, and the factors (for example a treatment and a dose, chosen from the animal table's columns) are
crossed with time. The result is one Wald test per model term (main effects and interactions), with the p-values of
each term corrected over all measures (Benjamini-Hochberg). The per-group paired tests of the Overview are then
exploratory only: with many groups and few animals each, they cannot carry the conclusion.

``statsmodels`` is optional; without it the result says so.
"""

from __future__ import annotations

import math
import warnings
from typing import Any, Optional

from ...core.animals import included
from ...core.project import Project
from . import explorer


def _label(term: str, names: dict[str, str]) -> str:
    out = []
    for part in term.split(":"):
        key = part.split("(")[-1].rstrip(")").split(",")[0] if part.startswith("C(") else part
        out.append(names.get(key, key))
    return " × ".join(out)


def _bh(ps: list[Optional[float]]) -> list[Optional[float]]:
    """Benjamini-Hochberg q-values; entries that are None stay None."""
    valid = sorted((i for i, p in enumerate(ps) if p is not None and math.isfinite(p)), key=lambda i: ps[i])  # type: ignore[arg-type,return-value]
    out: list[Optional[float]] = [None] * len(ps)
    m = len(valid)
    prev = 1.0
    for rank in range(m - 1, -1, -1):
        i = valid[rank]
        prev = min(prev, min(1.0, float(ps[i]) * m / (rank + 1)))  # type: ignore[arg-type]
        out[i] = round(prev, 6)
    return out


def fit(p: Project, factors: list[str], use_review: bool = True,
        baseline: str = "", compare: str = "") -> dict[str, Any]:
    """Fit the model for every measure of the Overview. ``factors``: one or two animal-table columns."""
    factors = [f for f in dict.fromkeys(factors) if f][:2]
    if not factors:
        return {"ready": False, "reason": "no_factor"}
    try:
        import pandas as pd  # noqa: PLC0415
        import statsmodels.formula.api as smf  # noqa: PLC0415
    except ImportError:
        return {"ready": False, "reason": "no_statsmodels"}

    data = explorer.explore(p, use_review=use_review, group_col=factors[0], baseline=baseline, compare=compare)
    if not data.get("ready"):
        return {"ready": False, "reason": "no_data"}
    _, rows = p.animals()
    level: dict[str, dict[str, str]] = {}
    for r in included(rows):
        level[str(r.get("Egyed_ID", "")).strip()] = {f: (r.get(f) or "").strip() for f in factors}
    names = {"t": "time", **{f"f{i}": f for i, f in enumerate(factors)}}
    fterms = " * ".join(f"C(f{i})" for i in range(len(factors)))
    formula = f"y ~ C(t) * {fterms}"
    sess_order = [s["name"] for s in data["sessions"]]

    results: list[dict[str, Any]] = []
    for m in data["measures"]:
        recs = []
        for a in m["animals"]:
            lv = level.get(a["id"])
            if not lv or any(not lv[f] for f in factors):
                continue
            for sn in sess_order:
                v = (a["values"] or {}).get(sn)
                if v is not None:
                    recs.append({"animal": a["id"], "t": sn, "y": float(v), **{f"f{i}": lv[f] for i, f in enumerate(factors)}})
        entry: dict[str, Any] = {"measure_id": m["id"], "label": m["label"], "label_en": m["label_en"], "unit": m["unit"],
                                 "n_animals": len({r["animal"] for r in recs}), "n_obs": len(recs), "terms": [], "error": ""}
        df = pd.DataFrame(recs)
        if len(recs) < 6 or df["t"].nunique() < 2 or df["animal"].nunique() < 3:
            entry["error"] = "too_few_data"
            results.append(entry)
            continue
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")  # a singular random effect is common with few animals
                fitted = smf.mixedlm(formula, df, groups=df["animal"]).fit(reml=False)
                wald = fitted.wald_test_terms(scalar=True)
            tab = wald.table
            for term, row in tab.iterrows():
                if term in ("Intercept",):
                    continue
                pv = float(row["pvalue"])
                entry["terms"].append({"term": _label(str(term), names), "chi2": round(float(row["statistic"]), 4),
                                       "df": int(row["df_constraint"]), "p_value": round(pv, 6) if math.isfinite(pv) else None})
        except Exception as exc:  # noqa: BLE001 - one measure failing must not stop the others
            entry["error"] = f"{type(exc).__name__}: {exc}"[:160]
        results.append(entry)

    # Benjamini-Hochberg over all measures, separately for every model term
    for term in sorted({t["term"] for r in results for t in r["terms"]}):
        refs = [t for r in results for t in r["terms"] if t["term"] == term]
        for t, q in zip(refs, _bh([t["p_value"] for t in refs]), strict=True):
            t["q_FDR"] = q
    return {"ready": True, "formula": formula, "factors": factors, "sessions": sess_order,
            "measures": results, "note": "exploratory_group_tests"}
