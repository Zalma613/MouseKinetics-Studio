"""Export of a project's results for Excel, OriginPro and publications, run as its own process.

    python run_export.py <job.json>

Writes into ``<project>/export/``:

- ``<id>_osszesito.xlsx``: one workbook — animals, ladder runs, ladder animal means per session, hot plate,
  pose kinematics, review summary, journal, statistics and the project log, as real numbers, with filters and
  frozen headers;
- ``origin/<measure>.csv``: one table per measure, animals in rows and sessions in columns, with OriginPro's
  Long Name / Units / Comments header lines (comma separated, decimal point);
- ``abrak/<measure>.svg|pdf|png``: figures for publication — group mean ± SEM over the sessions, every animal as a
  faint line, a fixed width in mm (single or double column), PNG at 300 dpi.

With the review switched on, ladder counts are those of the Átnézés step (rejected slips off, added ones on).
"""

from __future__ import annotations

import csv
import json
import math
import re
import sys
import warnings
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve()
PKG_ROOT = HERE.parents[3]
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from mousekinetics.modules.review import kinematics, pose, review  # noqa: E402
from mousekinetics.modules.stats.run_stats import read_rows, review_adjust, trial_of  # noqa: E402

LADDER_MEASURES = [
    ("Teljes_Athaladasi_Ido_mp", "Total crossing time", "s"),
    ("Netto_Mozgasi_Ido_mp", "Net movement time", "s"),
    ("Megallasok_OsszIdeje_mp", "Total pause time", "s"),
    ("Mancs_Labhiba_Db", "Foot faults per run", "count"),
    ("Orr_Lenezes_Db", "Nose dips per run", "count"),
    ("Atlagsebesseg_cm_mp", "Mean speed", "cm/s"),
]
HOTPAD_MEASURE = ("Allat_Ideje_mp", "Hot plate: latency", "s")


def log(msg: str) -> None:
    try:
        print(msg, flush=True)
    except UnicodeEncodeError:
        enc = sys.stdout.encoding or "utf-8"
        print(msg.encode(enc, errors="replace").decode(enc), flush=True)


def num(v: Any) -> Any:
    """'12,5' / '12.5' -> 12.5; anything else unchanged."""
    if isinstance(v, (int, float)) or v is None:
        return v
    s = str(v).strip()
    if re.fullmatch(r"[-+]?\d+([.,]\d+)?([eE][-+]?\d+)?", s):
        x = float(s.replace(",", "."))
        return int(x) if x.is_integer() and "." not in s and "," not in s else x
    return s


def _subject_pose_kinematics(folder: Path) -> tuple[dict[str, Any] | None, dict[int, dict[str, Any]], str, str, str]:
    if not (folder / pose.POSE_FILE).is_file():
        return None, {}, "", "", ""
    pdata = pose.read_pose(folder)
    if not pdata or not pdata.get("frames"):
        return None, {}, "", "", ""
    mode = pdata.get("mode") or "static"
    cal = None if mode == "hotpad" else pose.calibration(folder)
    ev = review.load_events(folder)
    kin = kinematics.summarize_subject(folder, pdata, cal, ev)
    return kin.get("overall"), kin.get("by_run") or {}, mode, str(pdata.get("engine") or ""), str(kin.get("skala_forras") or "")


def load(job: dict[str, Any]) -> dict[str, Any]:
    root = Path(job["project"])
    sessions = job["sessions"]  # [{"key", "name"}]
    names = {s["key"]: s["name"] for s in sessions}
    _, animals = read_rows(root / "allatok.csv")
    animals = [a for a in animals if (a.get("Egyed_ID") or "").strip()
               and str(a.get("Bevon", "igen")).strip().lower() not in ("nem", "0", "false", "n", "no")]
    group = {a["Egyed_ID"].strip(): (a.get("Csoport") or "").strip() for a in animals}
    runs: list[dict[str, Any]] = []
    hot: list[dict[str, Any]] = []
    rev_rows: list[dict[str, Any]] = []
    pose_rows: list[dict[str, Any]] = []
    for key in names:
        src = root / "eredmenyek" / "letra" / key
        by_animal: dict[str, list[Path]] = {}
        if src.is_dir():
            for f in sorted(src.glob("Egyed_*_eredmenyek")):
                stem = f.name[len("Egyed_"):-len("_eredmenyek")]
                by_animal.setdefault(re.sub(r"_p\d+$", "", stem), []).append(f)
        for animal, folders in by_animal.items():
            if animal not in group:
                continue
            offset = 0
            for folder in sorted(folders, key=lambda f: trial_of(f.name[len("Egyed_"):-len("_eredmenyek")])):
                meas = sorted(p for p in folder.glob("*_meresi_adatok.csv") if not p.name.startswith("._"))
                if not meas:
                    continue
                adj, _, reviewed = review_adjust(folder) if job.get("use_review", True) else ({}, set(), False)
                overall_kin, by_run_kin, pmode, peng, scale = _subject_pose_kinematics(folder)
                if overall_kin:
                    pose_rows.append({"Egyed_ID": animal, "Csoport": group[animal], "Meresi_alkalom": names[key],
                                      "Teszt": "letra", "Mod": pmode, "Motor": peng, "Skala_forras": scale,
                                      **{k: v for k, v in overall_kin.items() if v is not None}})
                _, rows = read_rows(meas[0])
                last = offset
                for r in rows:
                    run = int(num(r.get("Futas_Sorszam")) or 0)
                    for col, delta in adj.get(run, {}).items():
                        if col in r:
                            r[col] = max(0.0, float(num(r[col]) or 0) + delta)
                    out = {"Egyed_ID": animal, "Csoport": group[animal], "Meresi_alkalom": names[key], "Futas": run + offset,
                           "Atnezve": "igen" if reviewed else "nem", "Skala_forras": scale or "pixel"}
                    out.update({k: num(v) for k, v in r.items() if k not in ("Egyed_ID", "Futas_Sorszam")})
                    r_kin = by_run_kin.get(run) or overall_kin
                    if r_kin:
                        for mk, mv in r_kin.items():
                            if mv is not None:
                                out[mk] = mv
                    runs.append(out)
                    last = max(last, run + offset)
                offset = last
        hp_dir = root / "eredmenyek" / "hotpad" / key
        hp = hp_dir / "Hotpad_Osszesito.csv"
        if hp.is_file():
            _, rows = read_rows(hp)
            seen = set()
            for r in sorted(rows, key=lambda r: trial_of(str(r.get("Egyed_ID", "")))):
                raw_id = str(r.get("Egyed_ID", "")).strip()
                animal = re.sub(r"_p\d+$", "", raw_id)
                if animal not in group or animal in seen:
                    continue
                seen.add(animal)
                out = {"Egyed_ID": animal, "Csoport": group[animal], "Meresi_alkalom": names[key]}
                out.update({k: num(v) for k, v in r.items() if k != "Egyed_ID"})
                hp_subj = hp_dir / f"Egyed_{raw_id}_hotpad"
                overall_kin, _, pmode, peng, scale = _subject_pose_kinematics(hp_subj)
                if overall_kin:
                    for mk, mv in overall_kin.items():
                        if mv is not None:
                            out[mk] = mv
                    pose_rows.append({"Egyed_ID": animal, "Csoport": group[animal], "Meresi_alkalom": names[key],
                                      "Teszt": "hotpad", "Mod": pmode, "Motor": peng, "Skala_forras": scale or "pixel",
                                      **{k: v for k, v in overall_kin.items() if v is not None}})
                hot.append(out)
        rv = root / "eredmenyek" / "letra" / key / "atnezes_osszesito.csv"
        if rv.is_file():
            _, rows = read_rows(rv)
            for r in rows:
                rev_rows.append({"Meresi_alkalom": names[key], **{k: num(v) for k, v in r.items()}})
    return {"animals": animals, "group": group, "runs": runs, "hot": hot, "review": rev_rows,
            "pose": pose_rows, "names": names}


def animal_means(data: dict[str, Any]) -> list[dict[str, Any]]:
    pose_cols = [(c, lbl, u) for c, lbl, u, _ in kinematics.LADDER_POSE_METRICS]
    all_cols = LADDER_MEASURES + pose_cols
    acc: dict[tuple[str, str], dict[str, list[float]]] = {}
    for r in data["runs"]:
        k = (r["Egyed_ID"], r["Meresi_alkalom"])
        d = acc.setdefault(k, {})
        for col, _, _ in all_cols:
            v = r.get(col)
            if isinstance(v, (int, float)) and not math.isnan(v):
                d.setdefault(col, []).append(float(v))
    out = []
    order = list(data["names"].values())
    for (a, s), d in sorted(acc.items(), key=lambda x: (x[0][0], order.index(x[0][1]))):
        row: dict[str, Any] = {"Egyed_ID": a, "Csoport": data["group"].get(a, ""), "Meresi_alkalom": s,
                               "Futasok_szama": max((len(d.get(c, [])) for c, _, _ in LADDER_MEASURES), default=0)}
        for col, _, _ in all_cols:
            vals = d.get(col, [])
            if vals:
                row[col] = round(sum(vals) / len(vals), 4)
            elif col in [c for c, _, _ in LADDER_MEASURES]:
                row[col] = None
        out.append(row)
    return out


def journal_wide(root: Path, group: dict[str, str]) -> tuple[list[str], list[dict[str, Any]]]:
    try:
        qs = json.loads((root / "naplo_mennyisegek.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        qs = []
    f = root / "naplo.csv"
    if not f.is_file():
        return [], []
    _, rows = read_rows(f)
    cells: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        cells.setdefault((r["Datum"], r["Egyed_ID"]), {})[r["Mennyiseg"]] = num(r["Ertek"])
    cols = ["Datum", "Egyed_ID", "Csoport"] + [f"{q['name']} ({q['unit']})" if q.get("unit") else q["name"] for q in qs]
    out = []
    for (d, a), v in sorted(cells.items()):
        row: dict[str, Any] = {"Datum": d, "Egyed_ID": a, "Csoport": group.get(a, "")}
        for q, c in zip(qs, cols[3:], strict=True):
            row[c] = v.get(q["key"])
        out.append(row)
    return cols, out


# ------------------------------------------------------------------ Excel
def write_excel(path: Path, sheets: list[tuple[str, list[str], list[dict[str, Any]]]]) -> None:
    from openpyxl import Workbook  # noqa: PLC0415
    from openpyxl.styles import Font, PatternFill  # noqa: PLC0415
    from openpyxl.utils import get_column_letter  # noqa: PLC0415

    wb = Workbook()
    wb.remove(wb.active)
    head_font = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="E8ECEF")
    for title, cols, rows in sheets:
        if not cols:
            continue
        ws = wb.create_sheet(title[:31])
        ws.append(cols)
        for c in ws[1]:
            c.font, c.fill = head_font, head_fill
        for r in rows:
            ws.append([r.get(c) for c in cols])
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for i, c in enumerate(cols, start=1):
            width = max([len(str(c))] + [min(60, len(str(r.get(c, "")))) for r in rows[:300]])
            ws.column_dimensions[get_column_letter(i)].width = min(48, max(8, width + 2))
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def columns_of(rows: list[dict[str, Any]], first: list[str]) -> list[str]:
    cols = list(first)
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    return cols


# ------------------------------------------------------------------ OriginPro & stats helpers
def _fmt_num(v: float) -> str:
    return "" if not math.isfinite(v) else f"{v:.6g}"


def _quantile(sv: list[float], q: float) -> float:
    n = len(sv)
    if n == 0:
        return math.nan
    pos = q * (n - 1)
    lo = int(math.floor(pos))
    hi = min(n - 1, lo + 1)
    frac = pos - lo
    return sv[lo] * (1.0 - frac) + sv[hi] * frac


def _desc_stats(vals: list[float]) -> dict[str, float]:
    n = len(vals)
    if n == 0:
        return {"n": 0, "mean": math.nan, "sd": math.nan, "sem": math.nan,
                "median": math.nan, "q1": math.nan, "q3": math.nan, "iqr": math.nan}
    mean = sum(vals) / n
    sd = math.sqrt(sum((v - mean) ** 2 for v in vals) / (n - 1)) if n > 1 else math.nan
    sem = sd / math.sqrt(n) if n > 1 and math.isfinite(sd) else math.nan
    sv = sorted(vals)
    med = _quantile(sv, 0.5)
    q1 = _quantile(sv, 0.25)
    q3 = _quantile(sv, 0.75)
    return {"n": float(n), "mean": mean, "sd": sd, "sem": sem,
            "median": med, "q1": q1, "q3": q3, "iqr": q3 - q1}


def _summary_pair(st: dict[str, float], summary: str) -> tuple[float, float, str, str]:
    if summary == "mean_sd":
        return st["mean"], st["sd"], "Mean", "SD"
    if summary == "median_iqr":
        return st["median"], st["iqr"], "Median", "IQR"
    return st["mean"], st["sem"], "Mean", "SEM"


def _sig_stars(p: float) -> str:
    if not math.isfinite(p):
        return ""
    if p < 0.001:
        return "***"
    if p < 0.01:
        return "**"
    if p < 0.05:
        return "*"
    return "ns"


def _apply_fdr_and_stars(rows: list[dict[str, Any]]) -> None:
    valid_idx = [i for i, r in enumerate(rows)
                 if isinstance(r.get("p_value"), (int, float)) and math.isfinite(float(r["p_value"]))]
    m = len(valid_idx)
    if m == 0:
        return
    ordered = sorted(valid_idx, key=lambda i: float(rows[i]["p_value"]))
    q_vals = [1.0] * m
    prev_q = 1.0
    for rank_idx in range(m - 1, -1, -1):
        i = ordered[rank_idx]
        p = float(rows[i]["p_value"])
        q = min(prev_q, min(1.0, p * m / float(rank_idx + 1)))
        q_vals[rank_idx] = q
        prev_q = q
    for rank_idx, i in enumerate(ordered):
        q = q_vals[rank_idx]
        rows[i]["q_FDR"] = round(q, 6)
        rows[i]["Sig_p"] = _sig_stars(float(rows[i]["p_value"]))
        rows[i]["Significance"] = _sig_stars(q)


def _is_normal_group(sc_stats: Any, vals: list[float]) -> bool:
    if len(vals) < 3 or len(set(vals)) < 2:
        return False
    try:
        res = sc_stats.shapiro(vals)
        return math.isfinite(float(res.pvalue)) and float(res.pvalue) >= 0.05
    except (ValueError, RuntimeError):
        return False


def _compute_measure_stats(
    name: str,
    long_name: str,
    unit: str,
    values: dict[str, dict[str, float]],
    group: dict[str, str],
    sessions: list[str],
    stat_mode: str,
) -> list[dict[str, Any]]:
    if stat_mode == "none":
        return []
    try:
        from scipy import stats as sc_stats  # noqa: PLC0415
    except ImportError:
        return []

    rows: list[dict[str, Any]] = []
    groups = sorted({group.get(a, "") or "All" for a in values})

    # 1. Between-group comparisons per session
    if len(groups) >= 2:
        for sess in sessions:
            active_groups: list[str] = []
            active_vals: list[list[float]] = []
            for g in groups:
                vs = [values[a][sess] for a in values
                      if (group.get(a, "") or "All") == g and values[a].get(sess) is not None]
                if len(vs) >= 2:
                    active_groups.append(g)
                    active_vals.append(vs)
            if len(active_groups) < 2:
                continue
            if stat_mode == "parametric":
                use_param = True
            elif stat_mode == "nonparametric":
                use_param = False
            else:
                use_param = all(_is_normal_group(sc_stats, vs) for vs in active_vals)
            try:
                if len(active_groups) == 2:
                    v1, v2 = active_vals[0], active_vals[1]
                    if use_param:
                        if len(set(v1)) < 2 and len(set(v2)) < 2 and v1[0] == v2[0]:
                            method, stat_v, p_v = "Welch t-test", 0.0, 1.0
                        else:
                            res = sc_stats.ttest_ind(v1, v2, equal_var=False)
                            method, stat_v, p_v = "Welch t-test", float(res.statistic), float(res.pvalue)
                    else:
                        res = sc_stats.mannwhitneyu(v1, v2, alternative="two-sided")
                        method, stat_v, p_v = "Mann-Whitney U", float(res.statistic), float(res.pvalue)
                elif use_param:
                    res = sc_stats.f_oneway(*active_vals)
                    method, stat_v, p_v = "One-way ANOVA", float(res.statistic), float(res.pvalue)
                else:
                    res = sc_stats.kruskal(*active_vals)
                    method, stat_v, p_v = "Kruskal-Wallis", float(res.statistic), float(res.pvalue)
                if math.isfinite(p_v) and math.isfinite(stat_v):
                    rows.append({
                        "Measure": name,
                        "Label": long_name,
                        "Unit": unit,
                        "Scope": "between_groups",
                        "Session": sess,
                        "Group": " vs ".join(active_groups),
                        "Comparison": f"Between groups @ {sess}",
                        "Method": method,
                        "N": sum(len(v) for v in active_vals),
                        "Statistic": round(stat_v, 4),
                        "p_value": round(p_v, 6),
                    })
            except (ValueError, RuntimeError):
                pass

    # 2. Within-group paired change: first vs last session
    if len(sessions) >= 2:
        s0, s1 = sessions[0], sessions[-1]
        for g in groups:
            pairs = [
                (values[a][s0], values[a][s1])
                for a in values
                if (group.get(a, "") or "All") == g
                and values[a].get(s0) is not None and values[a].get(s1) is not None
            ]
            if len(pairs) < 3:
                continue
            x0 = [p[0] for p in pairs]
            x1 = [p[1] for p in pairs]
            diffs = [b - a for a, b in pairs]
            if all(abs(d) < 1e-12 for d in diffs):
                rows.append({
                    "Measure": name, "Label": long_name, "Unit": unit, "Scope": "within_group",
                    "Session": f"{s0}->{s1}", "Group": g, "Comparison": f"{g}: {s0} vs {s1}",
                    "Method": "No change", "N": len(pairs), "Statistic": 0.0, "p_value": 1.0,
                })
                continue
            if stat_mode == "parametric":
                use_param = True
            elif stat_mode == "nonparametric":
                use_param = False
            else:
                use_param = _is_normal_group(sc_stats, diffs)
            try:
                if use_param:
                    res = sc_stats.ttest_rel(x0, x1)
                    method, stat_v, p_v = "Paired t-test", float(res.statistic), float(res.pvalue)
                else:
                    res = sc_stats.wilcoxon(x0, x1)
                    method, stat_v, p_v = "Wilcoxon signed-rank", float(res.statistic), float(res.pvalue)
                if math.isfinite(p_v) and math.isfinite(stat_v):
                    rows.append({
                        "Measure": name, "Label": long_name, "Unit": unit, "Scope": "within_group",
                        "Session": f"{s0}->{s1}", "Group": g, "Comparison": f"{g}: {s0} vs {s1}",
                        "Method": method, "N": len(pairs), "Statistic": round(stat_v, 4), "p_value": round(p_v, 6),
                    })
            except (ValueError, RuntimeError):
                pass
    return rows


def write_origin(folder: Path, name: str, long_name: str, unit: str, values: dict[str, dict[str, float]],
                 group: dict[str, str], sessions: list[str], filename: str = "") -> Path:
    """Animals in rows, sessions in columns; header lines Long Name / Units / Comments as Origin reads them."""
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / (filename or f"{name}.csv")
    with p.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["Egyed_ID", "Csoport"] + sessions)
        w.writerow(["", ""] + [unit] * len(sessions))
        w.writerow(["", ""] + [long_name] * len(sessions))
        for a in sorted(values, key=lambda a: (group.get(a, ""), a)):
            w.writerow([a, group.get(a, "")] + ["" if values[a].get(s) is None else f"{values[a][s]:.6g}" for s in sessions])
    return p


def write_origin_line_err(
    folder: Path,
    name: str,
    long_name: str,
    unit: str,
    values: dict[str, dict[str, float]],
    group: dict[str, str],
    sessions: list[str],
    summary: str,
    between_by_sess: dict[str, dict[str, Any]],
    filename: str = "",
) -> Path:
    """Session (X) + per-group Mean/Median (Y), SEM/SD/IQR (yEr+-), N, and optional p/q/sig."""
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / (filename or f"{name}.csv")
    groups = sorted({group.get(a, "") or "All" for a in values})
    _, _, c_lbl, e_lbl = _summary_pair(_desc_stats([1.0]), summary)

    hdr_ln = ["Session"]
    hdr_un = [""]
    hdr_cm = ["X"]
    for g in groups:
        hdr_ln += [f"{g}_{c_lbl}", f"{g}_{e_lbl}", f"{g}_N"]
        hdr_un += [unit, unit, "n"]
        hdr_cm += [f"{long_name} | {g} ({c_lbl})", f"{g} ({e_lbl})", f"{g} N"]
    has_stats = bool(between_by_sess)
    if has_stats:
        hdr_ln += ["p_between", "q_FDR", "Significance"]
        hdr_un += ["", "", ""]
        hdr_cm += ["Between-group p", "BH FDR q", "Sig (q<0.05)"]

    with p.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(hdr_ln)
        w.writerow(hdr_un)
        w.writerow(hdr_cm)
        for sess in sessions:
            row: list[Any] = [sess]
            for g in groups:
                vs = [values[a][sess] for a in values if (group.get(a, "") or "All") == g and values[a].get(sess) is not None]
                c_v, e_v, _, _ = _summary_pair(_desc_stats(vs), summary)
                row += [_fmt_num(c_v), _fmt_num(e_v), len(vs)]
            if has_stats:
                sr = between_by_sess.get(sess) or {}
                row += [sr.get("p_value", ""), sr.get("q_FDR", ""), sr.get("Significance", "")]
            w.writerow(row)
    return p


def write_origin_bar_err(
    folder: Path,
    name: str,
    long_name: str,
    unit: str,
    values: dict[str, dict[str, float]],
    group: dict[str, str],
    sessions: list[str],
    summary: str,
    filename: str = "",
) -> Path:
    """Group (X) + per-session Mean/Median (Y) and Error (yEr+-) for grouped bar charts."""
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / (filename or f"{name}.csv")
    groups = sorted({group.get(a, "") or "All" for a in values})
    _, _, c_lbl, e_lbl = _summary_pair(_desc_stats([1.0]), summary)

    hdr_ln = ["Group"]
    hdr_un = [""]
    hdr_cm = ["X"]
    for sess in sessions:
        hdr_ln += [f"{sess}_{c_lbl}", f"{sess}_{e_lbl}", f"{sess}_N"]
        hdr_un += [unit, unit, "n"]
        hdr_cm += [f"{long_name} | {sess} ({c_lbl})", f"{sess} ({e_lbl})", f"{sess} N"]

    with p.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(hdr_ln)
        w.writerow(hdr_un)
        w.writerow(hdr_cm)
        for g in groups:
            row: list[Any] = [g]
            for sess in sessions:
                vs = [values[a][sess] for a in values if (group.get(a, "") or "All") == g and values[a].get(sess) is not None]
                c_v, e_v, _, _ = _summary_pair(_desc_stats(vs), summary)
                row += [_fmt_num(c_v), _fmt_num(e_v), len(vs)]
            w.writerow(row)
    return p


def write_origin_box_jitter(
    folder: Path,
    name: str,
    long_name: str,
    unit: str,
    values: dict[str, dict[str, float]],
    group: dict[str, str],
    sessions: list[str],
    filename: str = "",
) -> Path:
    """Individual animal values stacked per (Group, Session) column for Box/Violin + points plots."""
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / (filename or f"{name}.csv")
    groups = sorted({group.get(a, "") or "All" for a in values})
    cols: list[tuple[str, list[float]]] = []
    for sess in sessions:
        for g in groups:
            vs = [values[a][sess] for a in sorted(values) if (group.get(a, "") or "All") == g and values[a].get(sess) is not None]
            cols.append((f"{g}_{sess}", vs))
    max_len = max((len(vs) for _, vs in cols), default=0)
    with p.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow([lbl for lbl, _ in cols])
        w.writerow([unit] * len(cols))
        w.writerow([f"{long_name} | {lbl}" for lbl, _ in cols])
        for r_idx in range(max_len):
            w.writerow([_fmt_num(vs[r_idx]) if r_idx < len(vs) else "" for _, vs in cols])
    return p


def write_origin_before_after(
    folder: Path,
    name: str,
    long_name: str,
    unit: str,
    values: dict[str, dict[str, float]],
    group: dict[str, str],
    sessions: list[str],
    filename: str = "",
) -> Path:
    """Paired Before-After animal table including Delta and Delta_% from first to last session."""
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / (filename or f"{name}.csv")
    s0, s1 = (sessions[0], sessions[-1]) if len(sessions) >= 2 else ("", "")
    extra_hdr = ["Delta", "Delta_%"] if s0 else []
    extra_unit = [unit, "%"] if s0 else []
    extra_comm = [f"{long_name} ({s1} - {s0})", f"{long_name} % change"] if s0 else []
    with p.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["Egyed_ID", "Csoport"] + sessions + extra_hdr)
        w.writerow(["", ""] + [unit] * len(sessions) + extra_unit)
        w.writerow(["", ""] + [long_name] * len(sessions) + extra_comm)
        for a in sorted(values, key=lambda a: (group.get(a, ""), a)):
            svals = ["" if values[a].get(s) is None else f"{values[a][s]:.6g}" for s in sessions]
            d_cols: list[str] = []
            if s0:
                v0, v1 = values[a].get(s0), values[a].get(s1)
                if v0 is not None and v1 is not None:
                    dv = v1 - v0
                    dp = (dv / v0 * 100.0) if abs(v0) > 1e-12 else math.nan
                    d_cols = [_fmt_num(dv), _fmt_num(dp)]
                else:
                    d_cols = ["", ""]
            w.writerow([a, group.get(a, "")] + svals + d_cols)
    return p


def write_origin_flat_csv(path: Path, cols: list[str], rows: list[dict[str, Any]], units: list[str] | None = None,
                          comments: list[str] | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        if units is not None:
            w.writerow(units)
        if comments is not None:
            w.writerow(comments)
        for r in rows:
            w.writerow(["" if r.get(c) is None else r.get(c) for c in cols])
    return path


def write_origin_script(folder: Path, entries: list[tuple[str, str, int]], has_stats: bool) -> Path:
    """Writes a LabTalk script (.ogs) automating CSV import, error-bar assignment, and plotting in OriginPro."""
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / "origin_grafikonok.ogs"
    lines = [
        "// MouseKinetics Studio - OriginPro LabTalk automation script",
        "// In OriginPro: File -> Open or run `run.section(origin_grafikonok.ogs, Main)` from Script Window.",
        "[Main]",
        "string dir$ = \"%@A\";",
        "if (dir.GetLength() < 2) { string dir$ = system.path.program$; }",
    ]
    for fname, pkind, n_groups in entries:
        lines.append(f"// --- {fname} ({pkind}) ---")
        lines.append(f'newbook name:="{Path(fname).stem[:24]}";')
        lines.append(f'impCSV fname:="{fname}" options.Hdr.LName:=1 options.Hdr.Units:=2 options.Hdr.Comm:=3;')
        if pkind in ("line_err", "bar_err"):
            lines.append("wks.col1.type = 4; // X column")
            for gi in range(max(1, n_groups)):
                err_col = 3 + gi * 3
                lines.append(f"wks.col{err_col}.type = 3; // yEr+-")
            plot_code = "202" if pkind == "line_err" else "203"
            y_specs = " ".join(f"(1,{2 + gi * 3},{3 + gi * 3})" for gi in range(max(1, n_groups)))
            lines.append(f"plotxy iy:={y_specs} plot:={plot_code};")
        elif pkind == "box_jitter":
            lines.append("plot_box iy:=[%H]1!(1:end) type:=box;")
        elif pkind == "before_after":
            lines.append("plotxy iy:=(3:4) plot:=202;")
    if has_stats:
        lines.append('newbook name:="MKS_Origin_Stats";')
        lines.append('impCSV fname:="_origin_statisztika.csv" options.Hdr.LName:=1 options.Hdr.Units:=2 options.Hdr.Comm:=3;')
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


# ------------------------------------------------------------------ figures
def figure(folder: Path, name: str, long_name: str, unit: str, values: dict[str, dict[str, float]], group: dict[str, str],
           sessions: list[str], width_mm: float, font_pt: float, formats: list[str],
           summary: str = "mean_sem", plot_kind: str = "line_err") -> list[Path]:
    import matplotlib  # noqa: PLC0415

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # noqa: PLC0415
    from matplotlib import font_manager  # noqa: PLC0415

    fonts = {f.name for f in font_manager.fontManager.ttflist}
    family = next((f for f in ("Arial", "Helvetica", "Liberation Sans", "DejaVu Sans") if f in fonts), "sans-serif")
    plt.rcParams.update({"font.family": family, "font.size": font_pt, "axes.titlesize": font_pt, "axes.labelsize": font_pt,
                         "xtick.labelsize": font_pt - 1, "ytick.labelsize": font_pt - 1, "legend.fontsize": font_pt - 1,
                         "axes.spines.top": False, "axes.spines.right": False, "svg.fonttype": "none", "pdf.fonttype": 42})
    groups = sorted({group.get(a, "") for a in values})
    palette = ["#1B6F8A", "#D1772C", "#5E8C31", "#A23B72", "#6C5B9E", "#8A6D3B"]
    w_in = width_mm / 25.4
    fig, ax = plt.subplots(figsize=(w_in, w_in * 0.72))
    x = list(range(len(sessions)))
    ng = max(1, len(groups))
    for gi, g in enumerate(groups):
        col = palette[gi % len(palette)]
        ids = [a for a in values if group.get(a, "") == g]
        centers, errs = [], []
        for si, s in enumerate(sessions):
            v = [values[a][s] for a in ids if values[a].get(s) is not None]
            c_v, e_v, _, _ = _summary_pair(_desc_stats(v), summary)
            centers.append(c_v)
            errs.append(e_v)
            if plot_kind == "box_jitter" and v:
                pos = si + (gi - (ng - 1) / 2.0) * (0.68 / ng)
                bp = ax.boxplot([v], positions=[pos], widths=0.5 / ng, patch_artist=True, showfliers=False)
                for box in bp["boxes"]:
                    box.set_facecolor(col)
                    box.set_alpha(0.35)
                ax.scatter([pos] * len(v), v, color=col, s=8, alpha=0.8, zorder=3)
        n = len(ids)
        if plot_kind == "bar_err":
            w_bar = 0.72 / ng
            offs = [i + (gi - (ng - 1) / 2.0) * w_bar for i in x]
            ax.bar(offs, [c if math.isfinite(c) else 0.0 for c in centers], width=w_bar * 0.9,
                   yerr=[e if math.isfinite(e) else 0.0 for e in errs], color=col, alpha=0.82,
                   capsize=2.5, label=f"{g or 'all'} (n={n})")
        elif plot_kind == "box_jitter":
            ax.plot([], [], color=col, lw=4, alpha=0.5, label=f"{g or 'all'} (n={n})")
        else:
            for a in ids:
                pts = [(i, values[a].get(s)) for i, s in enumerate(sessions) if values[a].get(s) is not None]
                if len(pts) > 1:
                    ax.plot([p[0] for p in pts], [p[1] for p in pts], color=col, alpha=0.18, lw=0.6)
            ax.errorbar([i + (gi - (ng - 1) / 2) * 0.06 for i in x], centers, yerr=errs, color=col, lw=1.6, marker="o",
                        ms=3.5, capsize=2.5, label=f"{g or 'all'} (n={n})")
    ax.set_xticks(x)
    ax.set_xticklabels(sessions)
    ax.set_ylabel(f"{long_name} ({unit})" if unit else long_name)
    ax.legend(frameon=False)
    ax.margins(x=0.08)
    fig.tight_layout()
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for fmt in formats:
        p = folder / f"{name}.{fmt}"
        fig.savefig(p, dpi=300 if fmt == "png" else None)
        out.append(p)
    plt.close(fig)
    return out


def main() -> int:
    warnings.simplefilter("ignore")
    job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    root = Path(job["project"])
    out = root / "export"
    out.mkdir(parents=True, exist_ok=True)
    log("Adatok összegyűjtése…")
    data = load(job)
    sessions = list(data["names"].values())
    means = animal_means(data)
    log(f"  {len(data['runs'])} létrafutás, {len(data['hot'])} hotpad-mérés, {len(data['animals'])} állat")
    files: list[str] = []
    code = re.sub(r"[^A-Za-z0-9_-]+", "_", job.get("code") or "projekt")

    # measures: animal x session values
    measures: list[tuple[str, str, str, dict[str, dict[str, float]]]] = []
    for col, label, unit in LADDER_MEASURES:
        vals: dict[str, dict[str, float]] = {}
        for r in means:
            if r.get(col) is not None:
                vals.setdefault(r["Egyed_ID"], {})[r["Meresi_alkalom"]] = r[col]
        if vals:
            measures.append((f"letra_{col}", label, unit, vals))
    for col, label, unit, _ in kinematics.LADDER_POSE_METRICS:
        vals = {}
        for r in means:
            if r.get(col) is not None:
                vals.setdefault(r["Egyed_ID"], {})[r["Meresi_alkalom"]] = r[col]
        if vals:
            measures.append((f"poz_{col}", label, unit, vals))
    hv: dict[str, dict[str, float]] = {}
    for r in data["hot"]:
        v = r.get(HOTPAD_MEASURE[0])
        if isinstance(v, (int, float)):
            hv.setdefault(r["Egyed_ID"], {})[r["Meresi_alkalom"]] = float(v)
    if hv:
        measures.append(("hotpad_" + HOTPAD_MEASURE[0], HOTPAD_MEASURE[1], HOTPAD_MEASURE[2], hv))
    for col, label, unit, _ in kinematics.HOTPAD_POSE_METRICS:
        vals = {}
        for r in data["hot"]:
            v = r.get(col)
            if isinstance(v, (int, float)):
                vals.setdefault(r["Egyed_ID"], {})[r["Meresi_alkalom"]] = float(v)
        if vals:
            measures.append((f"poz_{col}", label, unit, vals))

    origin_cfg = job.get("origin") if isinstance(job.get("origin"), dict) else None
    stat_rows: list[dict[str, Any]] = []
    desc_rows: list[dict[str, Any]] = []
    between_map: dict[str, dict[str, dict[str, Any]]] = {}

    if origin_cfg is not None:
        stat_mode = str(origin_cfg.get("stat_test") or "auto")
        groups_all = sorted({data["group"].get(a, "") or "All" for a in data["group"]}) or ["All"]
        for name, label, unit, vals in measures:
            for sess in sessions:
                for g in groups_all:
                    vs = [vals[a][sess] for a in vals if (data["group"].get(a, "") or "All") == g and vals[a].get(sess) is not None]
                    if vs:
                        ds = _desc_stats(vs)
                        desc_rows.append({
                            "Measure": name, "Label": label, "Unit": unit, "Session": sess, "Group": g,
                            "N": int(ds["n"]),
                            "Mean": round(ds["mean"], 4) if math.isfinite(ds["mean"]) else "",
                            "SD": round(ds["sd"], 4) if math.isfinite(ds["sd"]) else "",
                            "SEM": round(ds["sem"], 4) if math.isfinite(ds["sem"]) else "",
                            "Median": round(ds["median"], 4) if math.isfinite(ds["median"]) else "",
                            "Q1": round(ds["q1"], 4) if math.isfinite(ds["q1"]) else "",
                            "Q3": round(ds["q3"], 4) if math.isfinite(ds["q3"]) else "",
                            "IQR": round(ds["iqr"], 4) if math.isfinite(ds["iqr"]) else "",
                        })
            stat_rows.extend(_compute_measure_stats(name, label, unit, vals, data["group"], sessions, stat_mode))
        _apply_fdr_and_stars(stat_rows)
        for sr in stat_rows:
            if sr.get("Scope") == "between_groups":
                between_map.setdefault(sr["Measure"], {})[sr["Session"]] = sr

    if "excel" in job["formats"]:
        jcols, jrows = journal_wide(root, data["group"])
        sheets: list[tuple[str, list[str], list[dict[str, Any]]]] = []
        acols = list(data["animals"][0].keys()) if data["animals"] else []
        sheets.append(("Állatok", acols, data["animals"]))
        sheets.append(("Létra futások", columns_of(data["runs"], ["Egyed_ID", "Csoport", "Meresi_alkalom", "Futas"]), data["runs"]))
        sheets.append(("Létra állatátlagok", columns_of(means, ["Egyed_ID", "Csoport", "Meresi_alkalom"]), means))
        sheets.append(("Hotpad", columns_of(data["hot"], ["Egyed_ID", "Csoport", "Meresi_alkalom"]), data["hot"]))
        if data["pose"]:
            sheets.append(("Póz kinematika", columns_of(data["pose"], ["Egyed_ID", "Csoport", "Meresi_alkalom", "Teszt"]), data["pose"]))
        sheets.append(("Átnézés", columns_of(data["review"], ["Meresi_alkalom"]), data["review"]))
        sheets.append(("Napló", jcols, jrows))
        st = root / "statisztika" / "statisztika.csv"
        if st.is_file():
            cols, rows = read_rows(st)
            sheets.append(("Statisztika", cols, [{k: num(v) for k, v in r.items()} for r in rows]))
        if stat_rows:
            sheets.append(("Origin statisztika", ["Measure", "Label", "Unit", "Comparison", "Method", "N", "Statistic", "p_value", "q_FDR", "Significance"], stat_rows))
        lf = root / "jegyzokonyv.jsonl"
        if lf.is_file():
            ev = [json.loads(x) for x in lf.read_text(encoding="utf-8").splitlines() if x.strip()]
            rows = [{"Ido": e.get("time", ""), "Muvelet": e.get("action", ""), "Ki": e.get("who", ""), "Studio": e.get("studio", ""),
                     "Motor": e.get("engine", ""), "Reszletek": json.dumps(e.get("details", {}), ensure_ascii=False)[:2000]} for e in ev]
            sheets.append(("Jegyzőkönyv", ["Ido", "Muvelet", "Ki", "Studio", "Motor", "Reszletek"], rows))
        p = out / f"{code}_osszesito.xlsx"
        write_excel(p, sheets)
        files.append(p.relative_to(out).as_posix())
        log(f"  Excel: {p.name} ({sum(1 for s in sheets if s[1])} munkalap)")

    if "origin" in job["formats"]:
        orig_dir = out / "origin"
        if origin_cfg is None:
            for name, label, unit, vals in measures:
                p = write_origin(orig_dir, name, label, unit, vals, data["group"], sessions)
                files.append(p.relative_to(out).as_posix())
            log(f"  OriginPro: {len(measures)} táblázat")
        else:
            plots = origin_cfg.get("plots") or ["line_err"]
            summary = str(origin_cfg.get("summary") or "mean_sem")
            include_ind = bool(origin_cfg.get("include_individual", True))
            include_stats = bool(origin_cfg.get("include_stats_table", True))
            include_script = bool(origin_cfg.get("include_script", True))
            script_entries: list[tuple[str, str, int]] = []
            groups_n = max(1, len({data["group"].get(a, "") or "All" for a in data["group"]}))

            for name, label, unit, vals in measures:
                for pidx, pkind in enumerate(plots):
                    fname = f"{name}.csv" if pidx == 0 else f"{name}_{pkind}.csv"
                    if pkind == "line_err":
                        p = write_origin_line_err(orig_dir, name, label, unit, vals, data["group"], sessions,
                                                  summary, between_map.get(name, {}), filename=fname)
                    elif pkind == "bar_err":
                        p = write_origin_bar_err(orig_dir, name, label, unit, vals, data["group"], sessions,
                                                 summary, filename=fname)
                    elif pkind == "box_jitter":
                        p = write_origin_box_jitter(orig_dir, name, label, unit, vals, data["group"], sessions,
                                                    filename=fname)
                    elif pkind == "before_after":
                        p = write_origin_before_after(orig_dir, name, label, unit, vals, data["group"], sessions,
                                                      filename=fname)
                    else:
                        p = write_origin(orig_dir, name, label, unit, vals, data["group"], sessions, filename=fname)
                    files.append(p.relative_to(out).as_posix())
                    script_entries.append((p.name, pkind, groups_n))
                if include_ind and "raw_wide" not in plots:
                    pr = write_origin(orig_dir, name, label, unit, vals, data["group"], sessions, filename=f"{name}_raw.csv")
                    files.append(pr.relative_to(out).as_posix())

            has_stat_csv = False
            if include_stats and desc_rows:
                pd_csv = write_origin_flat_csv(
                    orig_dir / "_origin_leiro_statisztika.csv",
                    ["Measure", "Label", "Unit", "Session", "Group", "N", "Mean", "SD", "SEM", "Median", "Q1", "Q3", "IQR"],
                    desc_rows,
                    units=["", "", "", "", "", "n", "", "", "", "", "", "", ""],
                    comments=["Measure", "Long name", "Unit", "Session", "Group", "Count", "Mean", "SD", "SEM", "Median", "Q1", "Q3", "IQR"],
                )
                files.append(pd_csv.relative_to(out).as_posix())
            if include_stats and stat_rows:
                ps_csv = write_origin_flat_csv(
                    orig_dir / "_origin_statisztika.csv",
                    ["Measure", "Label", "Unit", "Comparison", "Method", "N", "Statistic", "p_value", "q_FDR", "Sig_p", "Significance"],
                    stat_rows,
                    units=["", "", "", "", "", "n", "", "", "", "", ""],
                    comments=["Measure", "Long name", "Unit", "Comparison", "Test", "N", "Stat", "Raw p", "BH FDR q", "p sig", "q sig"],
                )
                files.append(ps_csv.relative_to(out).as_posix())
                has_stat_csv = True
            if data["runs"]:
                from mousekinetics.modules.stats import rung_profile  # noqa: PLC0415

                rp = rung_profile.compute_rung_profile_from_paths(
                    root, [(s["key"], s["name"]) for s in job["sessions"]], data["group"],
                    use_review=bool(job.get("use_review", True)),
                )
                if rp.get("ready"):
                    p_paw = orig_dir / "_origin_mancs_bontas.csv"
                    p_paw.write_text(rung_profile.paw_breakdown_csv(rp), encoding="utf-8")
                    files.append(p_paw.relative_to(out).as_posix())
                    if rp.get("has_rungs"):
                        p_rp = orig_dir / "_origin_letrafok_profil.csv"
                        p_rp.write_text(rung_profile.rung_profile_csv(rp), encoding="utf-8")
                        files.append(p_rp.relative_to(out).as_posix())
            if include_script and script_entries:
                ogs = write_origin_script(orig_dir, script_entries, has_stat_csv)
                files.append(ogs.relative_to(out).as_posix())
            log(f"  OriginPro: {len(measures)} mutató ({', '.join(plots)}, {summary}, stats={origin_cfg.get('stat_test', 'auto')})")

    if "figures" in job["formats"]:
        fmts = [f for f in job.get("figure_formats", ["svg", "pdf", "png"]) if f in ("svg", "pdf", "png")]
        fig_summary = str((origin_cfg or {}).get("summary") or "mean_sem")
        fig_plot = next((p for p in ((origin_cfg or {}).get("plots") or ["line_err"]) if p in ("line_err", "bar_err", "box_jitter")), "line_err")
        for name, label, unit, vals in measures:
            for p in figure(out / "abrak", name, label, unit, vals, data["group"], sessions,
                            float(job.get("width_mm", 85)), float(job.get("font_pt", 8)), fmts,
                            summary=fig_summary, plot_kind=fig_plot):
                files.append(p.relative_to(out).as_posix())
        log(f"  Ábrák: {len(measures)} mutató × {len(fmts)} formátum")

    meta_out: dict[str, Any] = {"files": files, "formats": job["formats"], "sessions": sessions,
                               "use_review": job.get("use_review", True)}
    if origin_cfg is not None:
        meta_out["origin"] = origin_cfg
    (out / "export.json").write_text(json.dumps(meta_out, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"Kész: {len(files)} fájl → {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
