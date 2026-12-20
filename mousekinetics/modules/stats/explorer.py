"""Instant all-data comparison, within-group change, Origin-style p-values, and chart series."""

from __future__ import annotations

import csv
import datetime as dt
import io
import math
from typing import Any, Optional

from ...core.project import Project
from ..export import run_export as rex
from ..journal import journal as jr
from ..review import kinematics
from . import stats as st_mod

LADDER_LABELS_HU: dict[str, str] = {
    "Teljes_Athaladasi_Ido_mp": "Létra: áthaladási idő",
    "Netto_Mozgasi_Ido_mp": "Létra: nettó mozgásidő",
    "Megallasok_OsszIdeje_mp": "Létra: megállások ideje",
    "Mancs_Labhiba_Db": "Létra: mancshibák / futás",
    "Orr_Lenezes_Db": "Létra: orr lenézés / futás",
    "Atlagsebesseg_cm_mp": "Létra: átlagsebesség",
    "Gerinc_Szog_fok": "Póz: gerincív szöge",
    "Orr_Lehajlas_pct": "Póz: orr lehajlás",
    "Max_Mancs_Melyseg_mm": "Póz: max. mancs-mélység",
    "Lepeshossz_mm": "Póz: átlagos lépéshossz",
    "Lepesfrekvencia_Hz": "Póz: lépésfrekvencia",
    "Poz_Sebesseg_cm_mp": "Póz: sebesség",
    "Lepesek_Db": "Póz: lépések száma",
    "Hibas_Lepes_Db": "Póz: hibás lépések",
    "Hibaarany_pct": "Póz: hibaarány (hibás lépések)",
    "Lepes_Pont_Atlag": "Póz: lépéspont átlaga (6 = helyes)",
    "Lepes_Pont_Helyes_pct": "Póz: helyesen letett lépések",
    "Lepes_Fok_Szabaly_pct": "Póz: fok-szabállyal számolt lépések aránya",
}

HOTPAD_LABELS_HU: dict[str, str] = {
    "Allat_Ideje_mp": "Hotpad: latencia (idő a lapon)",
    "Hotpad_TestHossz_px": "Hotpad póz: testhossz",
    "Hotpad_Osszehuzodas_pct": "Hotpad póz: összehúzódás",
    "Hotpad_Fordulasi_Seb_fok_mp": "Hotpad póz: fordulási sebesség",
    "Hotpad_Gerinc_Gorbulet_fok": "Hotpad póz: gerinc görbület",
}


def _clean_num(v: Any) -> Optional[float]:
    if isinstance(v, (int, float)):
        x = float(v)
        return x if math.isfinite(x) else None
    return None


def _box_summary(vals: list[float]) -> dict[str, Optional[float]]:
    if not vals:
        return {
            "n": 0, "mean": None, "sd": None, "sem": None,
            "median": None, "q1": None, "q3": None, "iqr": None,
            "min": None, "max": None, "whisker_lo": None, "whisker_hi": None,
        }
    st = rex._desc_stats(vals)
    sv = sorted(vals)
    q1, q3 = st["q1"], st["q3"]
    iqr = st["iqr"]
    lo_fence = q1 - 1.5 * iqr
    hi_fence = q3 + 1.5 * iqr
    inside = [x for x in sv if lo_fence <= x <= hi_fence] or sv
    return {
        "n": int(st["n"]),
        "mean": round(st["mean"], 4) if math.isfinite(st["mean"]) else None,
        "sd": round(st["sd"], 4) if math.isfinite(st["sd"]) else None,
        "sem": round(st["sem"], 4) if math.isfinite(st["sem"]) else None,
        "median": round(st["median"], 4) if math.isfinite(st["median"]) else None,
        "q1": round(q1, 4) if math.isfinite(q1) else None,
        "q3": round(q3, 4) if math.isfinite(q3) else None,
        "iqr": round(iqr, 4) if math.isfinite(iqr) else None,
        "min": round(sv[0], 4),
        "max": round(sv[-1], 4),
        "whisker_lo": round(inside[0], 4),
        "whisker_hi": round(inside[-1], 4),
    }


def _two_group_test(sc_stats: Any, v1: list[float], v2: list[float], use_param: bool) -> tuple[str, float, float]:
    if len(set(v1)) < 2 and len(set(v2)) < 2 and v1[0] == v2[0]:
        return ("Welch t-test" if use_param else "Mann-Whitney U"), 0.0, 1.0
    if use_param:
        res = sc_stats.ttest_ind(v1, v2, equal_var=False)
        return "Welch t-test", float(res.statistic), float(res.pvalue)
    res = sc_stats.mannwhitneyu(v1, v2, alternative="two-sided")
    return "Mann-Whitney U", float(res.statistic), float(res.pvalue)


def _mean_sd(v: list[float]) -> tuple[float, float]:
    n = len(v)
    m = sum(v) / n
    return m, (math.sqrt(sum((x - m) ** 2 for x in v) / (n - 1)) if n > 1 else 0.0)


def hedges_g(v1: list[float], v2: list[float]) -> Optional[dict[str, float]]:
    """Hedges' g (small-sample corrected standardised mean difference, group 2 minus group 1) with an approximate 95 % CI."""
    n1, n2 = len(v1), len(v2)
    if n1 < 2 or n2 < 2:
        return None
    m1, s1 = _mean_sd(v1)
    m2, s2 = _mean_sd(v2)
    dof = n1 + n2 - 2
    sp = math.sqrt(((n1 - 1) * s1 ** 2 + (n2 - 1) * s2 ** 2) / dof)
    if sp <= 0:
        return None
    j = 1.0 - 3.0 / (4.0 * dof - 1.0)
    g = (m2 - m1) / sp * j
    se = math.sqrt((n1 + n2) / (n1 * n2) + g ** 2 / (2.0 * (n1 + n2)))
    return {"g": round(g, 3), "lo": round(g - 1.96 * se, 3), "hi": round(g + 1.96 * se, 3)}


def cohen_dz(diffs: list[float]) -> Optional[dict[str, float]]:
    """Standardised change of paired data (mean difference / SD of the differences) with an approximate 95 % CI."""
    n = len(diffs)
    if n < 2:
        return None
    m, sd = _mean_sd(diffs)
    if sd <= 0:
        return None
    dz = m / sd
    se = math.sqrt(1.0 / n + dz ** 2 / (2.0 * n))
    return {"dz": round(dz, 3), "lo": round(dz - 1.96 * se, 3), "hi": round(dz + 1.96 * se, 3)}


def eta_squared(groups: list[list[float]]) -> Optional[float]:
    """Share of the variance explained by the group (between-group sum of squares / total)."""
    allv = [x for g in groups for x in g]
    if len(allv) < 3 or len(groups) < 2:
        return None
    gm = sum(allv) / len(allv)
    ss_t = sum((x - gm) ** 2 for x in allv)
    if ss_t <= 0:
        return None
    ss_b = sum(len(g) * ((sum(g) / len(g)) - gm) ** 2 for g in groups if g)
    return round(ss_b / ss_t, 3)


def _holm(rows: list[dict[str, Any]]) -> None:
    """Holm step-down correction of the post-hoc pairwise p-values (in place).

    ``p_value`` stays the raw p, ``p_adj`` is the Holm-adjusted one, and ``sig`` follows ``p_adj``: with three or more
    groups several pairs are tested at once, and uncorrected stars would overstate the differences.
    """
    m = len(rows)
    if m == 0:
        return
    order = sorted(range(m), key=lambda i: rows[i]["p_value"])
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (m - rank) * rows[i]["p_value"]))
        rows[i]["p_adj"] = round(running, 6)
        rows[i]["adjust"] = "Holm"
        rows[i]["sig"] = rex._sig_stars(running)


def _why_test(sc_stats: Any, samples: list[list[float]], stat_mode: str, use_param: bool) -> str:
    """One line saying why the parametric or the rank-based test was used (shown next to the p value)."""
    if stat_mode == "parametric":
        return "parametric test chosen manually"
    if stat_mode == "nonparametric":
        return "rank-based test chosen manually"
    small = min(len(v) for v in samples) < 3
    if small:
        return "n < 3 in a group: normality cannot be judged, parametric test used" if use_param else "rank-based test"
    pvals = []
    for v in samples:
        try:
            pvals.append(float(sc_stats.shapiro(v).pvalue))
        except (ValueError, RuntimeError):
            pass
    if not pvals:
        return ""
    worst = min(pvals)
    shown = "<0.001" if worst < 0.001 else f"{worst:.3f}"
    return (f"Shapiro-Wilk p = {shown}: normal, parametric test" if use_param
            else f"Shapiro-Wilk p = {shown}: not normal, rank-based test")


MIN_GROUP_N = 3  # smallest group that takes part in a test (set in the Statistics page)


def _between_test(
    sc_stats: Any,
    groups: list[str],
    vals_by_group: dict[str, list[float]],
    stat_mode: str,
    min_n: int = MIN_GROUP_N,
) -> Optional[dict[str, Any]]:
    if sc_stats is None or len(groups) < 2:
        return None
    # groups below the minimum size are left out of the test, and the result says which and why
    excluded = {g: len(vals_by_group.get(g) or []) for g in groups
                if 0 < len(vals_by_group.get(g) or []) < max(2, min_n)}
    active_groups = [g for g in groups if len(vals_by_group.get(g) or []) >= max(2, min_n)]
    if len(active_groups) < 2:
        if not excluded:
            return None
        return {"skipped": True, "p_value": None, "excluded": excluded, "min_n": max(2, min_n),
                "reason": "kevés adat: n=" + ", ".join(str(n) for n in excluded.values())}
    active_vals = [vals_by_group[g] for g in active_groups]
    if stat_mode == "parametric":
        use_param = True
    elif stat_mode == "nonparametric":
        use_param = False
    else:
        use_param = all(rex._is_normal_group(sc_stats, vs) for vs in active_vals)

    try:
        if len(active_groups) == 2:
            method, stat_v, p_v = _two_group_test(sc_stats, active_vals[0], active_vals[1], use_param)
            pairwise = [
                {
                    "g1": active_groups[0],
                    "g2": active_groups[1],
                    "p_value": round(p_v, 6),
                    "sig": rex._sig_stars(p_v),
                    "method": method,
                    "effect": hedges_g(vals_by_group[active_groups[0]], vals_by_group[active_groups[1]]),
                }
            ]
        else:
            if use_param:
                res = sc_stats.f_oneway(*active_vals)
                method, stat_v, p_v = "One-way ANOVA", float(res.statistic), float(res.pvalue)
            else:
                res = sc_stats.kruskal(*active_vals)
                method, stat_v, p_v = "Kruskal-Wallis", float(res.statistic), float(res.pvalue)
            pairwise = []
            for i in range(len(active_groups)):
                for j in range(i + 1, len(active_groups)):
                    g1, g2 = active_groups[i], active_groups[j]
                    try:
                        pm, _, pp = _two_group_test(sc_stats, vals_by_group[g1], vals_by_group[g2], use_param)
                        if math.isfinite(pp):
                            pairwise.append({
                                "g1": g1, "g2": g2, "p_value": round(pp, 6),
                                "sig": rex._sig_stars(pp), "method": pm,
                                "effect": hedges_g(vals_by_group[g1], vals_by_group[g2]),
                            })
                    except (ValueError, RuntimeError):
                        pass
            _holm(pairwise)
        if not (math.isfinite(p_v) and math.isfinite(stat_v)):
            return None
        return {
            "groups": active_groups,
            "method": method,
            "stat": round(stat_v, 4),
            "p_value": round(p_v, 6),
            "q_FDR": round(p_v, 6),
            "sig": rex._sig_stars(p_v),
            "pairwise": pairwise,
            "effect": pairwise[0]["effect"] if len(active_groups) == 2 and pairwise else None,
            "eta_sq": eta_squared(active_vals) if len(active_groups) > 2 else None,
            "parametric": bool(use_param),
            "why": _why_test(sc_stats, active_vals, stat_mode, use_param),
            "excluded": excluded,
            "min_n": max(2, min_n),
        }
    except (ValueError, RuntimeError):
        return None


def apply_fdr(bucket: list[dict[str, Any]]) -> None:
    """Benjamini-Hochberg over one family of tests; stars follow q, not the raw p."""
    if not bucket:
        return
    rex._apply_fdr_and_stars(bucket)
    for item in bucket:
        if "q_FDR" in item:
            item["sig_p"] = rex._sig_stars(float(item["p_value"]))
            item["sig_fdr"] = item.get("Significance", "")
            item["sig"] = item["sig_fdr"]


def _excluded_note(test: dict[str, Any], group: str = "") -> str:
    """Why a test is missing or lacks groups: groups below the minimum size stay out of it."""
    if test.get("skipped"):
        return str(test.get("reason", ""))
    ex = test.get("excluded") or {}
    if not ex:
        return ""
    return "kevés adat, a próbából kimaradt: " + ", ".join(f"{g} (n={n})" for g, n in ex.items())


def group_change_pct(deltas: list[float], baselines: list[float]) -> Optional[float]:
    """Group change in percent: 100 * mean(delta) / |mean(baseline)|.

    Both lists must come from the same paired animals, so the sign always
    matches the mean difference. Returns None when there is no usable baseline
    (empty, or mean baseline zero, e.g. counts that are mostly 0).
    """
    if not deltas or len(deltas) != len(baselines):
        return None
    mb = sum(baselines) / len(baselines)
    if abs(mb) < 1e-9:
        return None
    return round(100.0 * (sum(deltas) / len(deltas)) / abs(mb), 2)


def _paired_test(
    sc_stats: Any,
    pairs: list[tuple[float, float]],
    stat_mode: str,
) -> Optional[dict[str, Any]]:
    if sc_stats is None or len(pairs) < 2:
        return None
    x0 = [a for a, _ in pairs]
    x1 = [b for _, b in pairs]
    diffs = [b - a for a, b in pairs]
    n = len(pairs)
    if all(abs(d) < 1e-12 for d in diffs):
        return {"method": "Paired t-test", "stat": 0.0, "p_value": 1.0, "q_FDR": 1.0, "sig": "ns", "n": n}

    const_nonzero = max(abs(d - diffs[0]) for d in diffs) < 1e-12
    if stat_mode == "parametric":
        use_param = True
    elif stat_mode == "nonparametric":
        use_param = n < 3
    else:
        use_param = n < 3 or rex._is_normal_group(sc_stats, diffs)

    try:
        if use_param:
            if const_nonzero:
                return {
                    "method": "Paired t-test",
                    "stat": 999.0 if diffs[0] > 0 else -999.0,
                    "p_value": 0.0,
                    "q_FDR": 0.0,
                    "sig": "***",
                    "n": n,
                }
            res = sc_stats.ttest_rel(x1, x0)
            method, stat_v, p_v = "Paired t-test", float(res.statistic), float(res.pvalue)
        else:
            res = sc_stats.wilcoxon(diffs)
            method, stat_v, p_v = "Wilcoxon signed-rank", float(res.statistic), float(res.pvalue)
        if not (math.isfinite(p_v) and math.isfinite(stat_v)):
            return None
        return {
            "method": method,
            "stat": round(stat_v, 4),
            "p_value": round(p_v, 6),
            "q_FDR": round(p_v, 6),
            "sig": rex._sig_stars(p_v),
            "n": n,
            "effect": cohen_dz(diffs),
            "parametric": bool(use_param),
            "why": _why_test(sc_stats, [diffs], stat_mode, use_param),
        }
    except (ValueError, RuntimeError):
        return None


def _align_journal(
    p: Project,
    sessions: list[dict[str, str]],
) -> tuple[list[tuple[str, str, str, str]], dict[str, dict[str, dict[str, float]]]]:
    """Map journal quantities (naplo.csv) onto session names per animal."""
    qs = jr.load_quantities(p)
    entries = jr.read_entries(p)
    if not qs or not entries or not sessions:
        return [], {}

    raw: dict[str, dict[str, list[tuple[str, float]]]] = {}
    for r in entries:
        qkey = (r.get("Mennyiseg") or "").strip()
        aid = (r.get("Egyed_ID") or "").strip()
        d = (r.get("Datum") or "").strip()
        v = jr._num(r.get("Ertek"))
        if qkey and aid and d and v is not None:
            raw.setdefault(qkey, {}).setdefault(aid, []).append((d, v))

    sess_dates: list[Optional[dt.date]] = []
    for s in sessions:
        try:
            sess_dates.append(dt.date.fromisoformat(s["date"]) if s.get("date") else None)
        except ValueError:
            sess_dates.append(None)
    all_dated = all(d is not None for d in sess_dates)

    defs: list[tuple[str, str, str, str]] = []
    values_by_measure: dict[str, dict[str, dict[str, float]]] = {}
    for q in qs:
        qkey = q["key"]
        by_animal = raw.get(qkey)
        if not by_animal:
            continue
        mid = f"naplo_{qkey}"
        unit = str(q.get("unit") or "")
        name = str(q.get("name") or qkey)
        defs.append((mid, f"Napló: {name}", f"Journal: {name}", unit))
        m_vals: dict[str, dict[str, float]] = {}
        for aid, pts in by_animal.items():
            pts_sorted = sorted(pts, key=lambda item: item[0])
            a_map: dict[str, float] = {}
            if all_dated:
                parsed = []
                for ds, val in pts_sorted:
                    try:
                        parsed.append((dt.date.fromisoformat(ds), val))
                    except ValueError:
                        continue
                for s, sd in zip(sessions, sess_dates, strict=True):
                    if sd is None or not parsed:
                        continue
                    best_d, best_v = min(parsed, key=lambda item: abs((item[0] - sd).days))
                    if abs((best_d - sd).days) <= 7:
                        a_map[s["name"]] = best_v
            else:
                for idx, s in enumerate(sessions):
                    if idx < len(pts_sorted):
                        a_map[s["name"]] = pts_sorted[idx][1]
            if a_map:
                m_vals[aid] = a_map
        if m_vals:
            values_by_measure[mid] = m_vals
    return defs, values_by_measure


def explore(
    p: Project,
    use_review: bool = True,
    group_col: str = "Csoport",
    stat_test: str = "auto",
    baseline: str = "",
    compare: str = "",
    min_group_n: int = MIN_GROUP_N,
) -> dict[str, Any]:
    """Compute instant across-group & within-group change summary across all available data."""
    sessions_info = [{"key": s.key, "name": s.name, "date": s.date} for s in p.sessions]
    cols_meta = st_mod.animal_columns(p)
    cat_cols = [c["name"] for c in cols_meta if not c["numeric"] and c["n_values"] >= 1]
    all_cols = [c["name"] for c in cols_meta]
    eff_group_col = group_col if group_col in all_cols else ("Csoport" if "Csoport" in all_cols else (cat_cols[0] if cat_cols else ""))

    data = rex.load({"project": str(p.folder), "sessions": sessions_info, "use_review": bool(use_review)})
    animals = data["animals"]
    if eff_group_col:
        grp_map = {a["Egyed_ID"].strip(): ((a.get(eff_group_col) or "").strip() or "Egyéb") for a in animals}
    else:
        grp_map = {a["Egyed_ID"].strip(): "Mind" for a in animals}

    if not sessions_info:
        return {
            "ready": False,
            "sessions": [],
            "baseline": "",
            "compare": "",
            "group_col": eff_group_col,
            "group_columns": cols_meta,
            "groups": [],
            "stat_test": stat_test,
            "has_scipy": False,
            "measures": [],
            "overview_rows": [],
        }

    sess_names = [s["name"] for s in sessions_info]
    eff_base = baseline if baseline in sess_names else sess_names[0]
    eff_comp = compare if compare in sess_names else (sess_names[-1] if len(sess_names) >= 2 else sess_names[0])

    means = rex.animal_means(data)
    ladder_lookup: dict[tuple[str, str], dict[str, Any]] = {
        (r["Egyed_ID"], r["Meresi_alkalom"]): r for r in means
    }
    hot_lookup: dict[tuple[str, str], dict[str, Any]] = {
        (r["Egyed_ID"], r["Meresi_alkalom"]): r for r in data["hot"]
    }

    j_defs, j_vals = _align_journal(p, sessions_info)

    # Catalog all potential measures with HU/EN labels
    specs: list[tuple[str, str, str, str, str, str]] = []
    for col, en_lbl, unit in rex.LADDER_MEASURES:
        specs.append((col, LADDER_LABELS_HU.get(col, en_lbl), en_lbl, unit, "letra", "ladder"))
    for col, en_lbl, unit, _ in kinematics.LADDER_POSE_METRICS:
        specs.append((col, LADDER_LABELS_HU.get(col, en_lbl), en_lbl, unit, "pose", "ladder"))
    hp_col, hp_en, hp_u = rex.HOTPAD_MEASURE
    specs.append((hp_col, HOTPAD_LABELS_HU.get(hp_col, hp_en), hp_en, hp_u, "hotpad", "hotpad"))
    for col, en_lbl, unit, _ in kinematics.HOTPAD_POSE_METRICS:
        specs.append((col, HOTPAD_LABELS_HU.get(col, en_lbl), en_lbl, unit, "pose", "hotpad"))
    for mid, hu_lbl, en_lbl, unit in j_defs:
        specs.append((mid, hu_lbl, en_lbl, unit, "naplo", "journal"))

    try:
        from scipy import stats as sc_stats  # noqa: PLC0415
        has_scipy = True
    except ImportError:
        sc_stats = None
        has_scipy = False

    groups_present = sorted(set(grp_map.values())) or ["Mind"]
    measures_out: list[dict[str, Any]] = []
    fdr_between_comp: list[dict[str, Any]] = []
    fdr_change: list[dict[str, Any]] = []
    fdr_delta_between: list[dict[str, Any]] = []

    for mid, hu_lbl, en_lbl, unit, cat, src_kind in specs:
        animal_series: dict[str, dict[str, float]] = {}
        for a in animals:
            aid = a["Egyed_ID"].strip()
            s_vals: dict[str, float] = {}
            if src_kind == "journal":
                for sn, val in (j_vals.get(mid, {}).get(aid) or {}).items():
                    cv = _clean_num(val)
                    if cv is not None:
                        s_vals[sn] = cv
            else:
                lkp = hot_lookup if src_kind == "hotpad" else ladder_lookup
                for sn in sess_names:
                    row = lkp.get((aid, sn))
                    if row is not None:
                        cv = _clean_num(row.get(mid))
                        if cv is not None:
                            s_vals[sn] = cv
            if s_vals:
                animal_series[aid] = s_vals

        if not animal_series:
            continue

        anim_rows: list[dict[str, Any]] = []
        for aid, s_vals in sorted(animal_series.items()):
            v0 = s_vals.get(eff_base)
            v1 = s_vals.get(eff_comp)
            delta = (v1 - v0) if (v0 is not None and v1 is not None and eff_base != eff_comp) else None
            pct = (100.0 * delta / abs(v0)) if (delta is not None and abs(v0) > 1e-12) else None
            anim_rows.append({
                "id": aid,
                "group": grp_map.get(aid, "Mind"),
                "values": {sn: round(s_vals[sn], 4) if sn in s_vals else None for sn in sess_names},
                "delta": round(delta, 4) if delta is not None else None,
                "pct": round(pct, 2) if pct is not None else None,
            })

        summary: dict[str, dict[str, dict[str, Optional[float]]]] = {}
        delta_summary: dict[str, dict[str, Any]] = {}
        between_tests: dict[str, Any] = {}
        change_tests: dict[str, Any] = {}

        for g in groups_present:
            g_anims = [ar for ar in anim_rows if ar["group"] == g]
            summary[g] = {}
            for sn in sess_names:
                vs = [ar["values"][sn] for ar in g_anims if ar["values"][sn] is not None]
                summary[g][sn] = _box_summary(vs)
            deltas = [ar["delta"] for ar in g_anims if ar["delta"] is not None]
            pcts = [ar["pct"] for ar in g_anims if ar["pct"] is not None]
            dbox = _box_summary(deltas)
            p_st = rex._desc_stats(pcts) if pcts else {"mean": math.nan, "sem": math.nan}
            paired_base = [
                ar["values"][eff_base] for ar in g_anims if ar["delta"] is not None
            ]
            delta_summary[g] = {
                **dbox,
                "pct_mean": group_change_pct(deltas, paired_base),
                # Mean of the per-animal percentages: a different statistic, kept
                # separately (animals with a zero baseline drop out of it).
                "pct_individual_mean": round(p_st["mean"], 2) if math.isfinite(p_st["mean"]) else None,
                "pct_individual_sem": round(p_st["sem"], 2) if math.isfinite(p_st["sem"]) else None,
                "pct_individual_n": len(pcts),
            }

        for sn in sess_names:
            v_by_g = {
                g: [ar["values"][sn] for ar in anim_rows if ar["group"] == g and ar["values"][sn] is not None]
                for g in groups_present
            }
            bt = _between_test(sc_stats, groups_present, v_by_g, stat_test, min_group_n)
            if bt is not None:
                between_tests[sn] = bt
                if sn == eff_comp and bt.get("p_value") is not None:
                    fdr_between_comp.append(bt)

        if eff_base != eff_comp:
            for g in groups_present:
                pairs = [
                    (ar["values"][eff_base], ar["values"][eff_comp])
                    for ar in anim_rows
                    if ar["group"] == g
                    and ar["values"][eff_base] is not None
                    and ar["values"][eff_comp] is not None
                ]
                ct = _paired_test(sc_stats, pairs, stat_test) if len(pairs) >= max(2, min_group_n) else None
                if ct is None and 0 < len(pairs) < max(2, min_group_n):
                    change_tests[g] = {"skipped": True, "p_value": None, "n": len(pairs), "reason": f"kevés adat: n={len(pairs)}"}
                if ct is not None:
                    ds = delta_summary[g]
                    ct["mean_delta"] = ds["mean"]
                    ct["pct_delta"] = ds["pct_mean"]
                    change_tests[g] = ct
                    fdr_change.append(ct)

            d_by_g = {
                g: [ar["delta"] for ar in anim_rows if ar["group"] == g and ar["delta"] is not None]
                for g in groups_present
            }
            dbt = _between_test(sc_stats, groups_present, d_by_g, stat_test, min_group_n)
            if dbt is not None and dbt.get("p_value") is not None:
                fdr_delta_between.append(dbt)
        else:
            dbt = None

        measures_out.append({
            "id": mid,
            "label": hu_lbl,
            "label_en": en_lbl,
            "unit": unit,
            "category": cat,
            "animals": anim_rows,
            "summary": summary,
            "delta_summary": delta_summary,
            "between_tests": between_tests,
            "change_tests": change_tests,
            "delta_between_test": dbt,
        })

    for bucket in (fdr_between_comp, fdr_change, fdr_delta_between):
        apply_fdr(bucket)

    overview_rows: list[dict[str, Any]] = []
    for m in measures_out:
        b_comp = m["between_tests"].get(eff_comp) or {}
        d_btw = m.get("delta_between_test") or {}
        for g in groups_present:
            s_base = (m["summary"].get(g) or {}).get(eff_base) or {}
            s_comp = (m["summary"].get(g) or {}).get(eff_comp) or {}
            if not (s_base.get("n") or s_comp.get("n")):
                continue
            ds = m["delta_summary"].get(g) or {}
            ct = m["change_tests"].get(g) or {}
            overview_rows.append({
                "measure_id": m["id"],
                "label": m["label"],
                "label_en": m["label_en"],
                "unit": m["unit"],
                "category": m["category"],
                "group": g,
                "baseline_n": s_base.get("n", 0),
                "baseline_mean": s_base.get("mean"),
                "baseline_sem": s_base.get("sem"),
                "compare_n": s_comp.get("n", 0),
                "compare_mean": s_comp.get("mean"),
                "compare_sem": s_comp.get("sem"),
                "delta_mean": ds.get("mean"),
                "delta_sem": ds.get("sem"),
                "delta_pct": ds.get("pct_mean"),
                "change_p": ct.get("p_value"),
                "change_q": ct.get("q_FDR"),
                "change_sig": ct.get("sig", ""),
                "change_method": ct.get("method", ""),
                "change_reason": ct.get("reason", ""),
                "between_p": b_comp.get("p_value"),
                "between_q": b_comp.get("q_FDR"),
                "between_sig": b_comp.get("sig", ""),
                "between_method": b_comp.get("method", ""),
                "between_reason": _excluded_note(b_comp, g),
                "delta_between_p": d_btw.get("p_value"),
                "delta_between_q": d_btw.get("q_FDR"),
                "delta_between_sig": d_btw.get("sig", ""),
                "delta_between_method": d_btw.get("method", ""),
                "delta_between_reason": _excluded_note(d_btw, g),
            })

    return {
        "ready": bool(measures_out),
        "sessions": sessions_info,
        "baseline": eff_base,
        "compare": eff_comp,
        "group_col": eff_group_col,
        "group_columns": cols_meta,
        "groups": groups_present,
        "stat_test": stat_test,
        "has_scipy": has_scipy,
        "min_group_n": max(2, min_group_n),
        "baseline_missing": bool(measures_out) and eff_base != eff_comp and not any(
            ar["values"].get(eff_base) is not None for m in measures_out for ar in m["animals"]),
        "measures": measures_out,
        "overview_rows": overview_rows,
    }


def explore_csv(data: dict[str, Any]) -> str:
    """Serialize ``explore()`` summary rows to a semicolon CSV (English headers)."""
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow([
        "Category", "Measure", "Unit", "Group",
        "Baseline_Session", "Baseline_Mean", "Baseline_SEM",
        "Compare_Session", "Compare_Mean", "Compare_SEM",
        "Delta_Mean", "Delta_SEM", "Delta_Pct",
        "Change_p", "Change_q_FDR", "Change_Sig", "Change_Method",
        "Between_Compare_p", "Between_Compare_Sig", "Between_Compare_Method",
        "Between_Delta_p", "Between_Delta_Sig", "Between_Delta_Method",
    ])
    b_name = data.get("baseline", "")
    c_name = data.get("compare", "")
    for r in data.get("overview_rows") or []:
        w.writerow([
            r.get("category", ""),
            r.get("label_en") or r.get("label", ""),
            r.get("unit", ""),
            r.get("group", ""),
            b_name,
            "" if r.get("baseline_mean") is None else r["baseline_mean"],
            "" if r.get("baseline_sem") is None else r["baseline_sem"],
            c_name,
            "" if r.get("compare_mean") is None else r["compare_mean"],
            "" if r.get("compare_sem") is None else r["compare_sem"],
            "" if r.get("delta_mean") is None else r["delta_mean"],
            "" if r.get("delta_sem") is None else r["delta_sem"],
            "" if r.get("delta_pct") is None else r["delta_pct"],
            "" if r.get("change_p") is None else r["change_p"],
            "" if r.get("change_q") is None else r["change_q"],
            r.get("change_sig", ""),
            r.get("change_method", ""),
            "" if r.get("between_p") is None else r["between_p"],
            r.get("between_sig", ""),
            r.get("between_method", ""),
            "" if r.get("delta_between_p") is None else r["delta_between_p"],
            r.get("delta_between_sig", ""),
            r.get("delta_between_method", ""),
        ])
    return buf.getvalue()
