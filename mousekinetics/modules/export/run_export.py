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


def _subject_pose_kinematics(folder: Path) -> tuple[dict[str, Any] | None, dict[int, dict[str, Any]], str, str]:
    if not (folder / pose.POSE_FILE).is_file():
        return None, {}, "", ""
    pdata = pose.read_pose(folder)
    if not pdata or not pdata.get("frames"):
        return None, {}, "", ""
    mode = pdata.get("mode") or "static"
    cal = None if mode == "hotpad" else pose.calibration(folder)
    ev = review.load_events(folder)
    kin = kinematics.summarize_subject(folder, pdata, cal, ev)
    return kin.get("overall"), kin.get("by_run") or {}, mode, str(pdata.get("engine") or "")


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
                overall_kin, by_run_kin, pmode, peng = _subject_pose_kinematics(folder)
                if overall_kin:
                    pose_rows.append({"Egyed_ID": animal, "Csoport": group[animal], "Meresi_alkalom": names[key],
                                      "Teszt": "letra", "Mod": pmode, "Motor": peng,
                                      **{k: v for k, v in overall_kin.items() if v is not None}})
                _, rows = read_rows(meas[0])
                last = offset
                for r in rows:
                    run = int(num(r.get("Futas_Sorszam")) or 0)
                    for col, delta in adj.get(run, {}).items():
                        if col in r:
                            r[col] = max(0.0, float(num(r[col]) or 0) + delta)
                    out = {"Egyed_ID": animal, "Csoport": group[animal], "Meresi_alkalom": names[key], "Futas": run + offset,
                           "Atnezve": "igen" if reviewed else "nem"}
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
                overall_kin, _, pmode, peng = _subject_pose_kinematics(hp_subj)
                if overall_kin:
                    for mk, mv in overall_kin.items():
                        if mv is not None:
                            out[mk] = mv
                    pose_rows.append({"Egyed_ID": animal, "Csoport": group[animal], "Meresi_alkalom": names[key],
                                      "Teszt": "hotpad", "Mod": pmode, "Motor": peng,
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


# ------------------------------------------------------------------ OriginPro
def write_origin(folder: Path, name: str, long_name: str, unit: str, values: dict[str, dict[str, float]],
                 group: dict[str, str], sessions: list[str]) -> Path:
    """Animals in rows, sessions in columns; header lines Long Name / Units / Comments as Origin reads them."""
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / f"{name}.csv"
    with p.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["Egyed_ID", "Csoport"] + sessions)
        w.writerow(["", ""] + [unit] * len(sessions))
        w.writerow(["", ""] + [long_name] * len(sessions))
        for a in sorted(values, key=lambda a: (group.get(a, ""), a)):
            w.writerow([a, group.get(a, "")] + ["" if values[a].get(s) is None else f"{values[a][s]:.6g}" for s in sessions])
    return p


# ------------------------------------------------------------------ figures
def figure(folder: Path, name: str, long_name: str, unit: str, values: dict[str, dict[str, float]], group: dict[str, str],
           sessions: list[str], width_mm: float, font_pt: float, formats: list[str]) -> list[Path]:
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
    for gi, g in enumerate(groups):
        col = palette[gi % len(palette)]
        ids = [a for a in values if group.get(a, "") == g]
        for a in ids:
            pts = [(i, values[a].get(s)) for i, s in enumerate(sessions) if values[a].get(s) is not None]
            if len(pts) > 1:
                ax.plot([p[0] for p in pts], [p[1] for p in pts], color=col, alpha=0.18, lw=0.6)
        mean, sem = [], []
        for s in sessions:
            v = [values[a][s] for a in ids if values[a].get(s) is not None]
            mean.append(sum(v) / len(v) if v else float("nan"))
            sd = (sum((y - mean[-1]) ** 2 for y in v) / (len(v) - 1)) ** 0.5 if len(v) > 1 else float("nan")
            sem.append(sd / len(v) ** 0.5 if len(v) > 1 else float("nan"))
        n = len(ids)
        ax.errorbar([i + (gi - (len(groups) - 1) / 2) * 0.06 for i in x], mean, yerr=sem, color=col, lw=1.6, marker="o",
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
        for name, label, unit, vals in measures:
            p = write_origin(out / "origin", name, label, unit, vals, data["group"], sessions)
            files.append(p.relative_to(out).as_posix())
        log(f"  OriginPro: {len(measures)} táblázat")

    if "figures" in job["formats"]:
        fmts = [f for f in job.get("figure_formats", ["svg", "pdf", "png"]) if f in ("svg", "pdf", "png")]
        for name, label, unit, vals in measures:
            for p in figure(out / "abrak", name, label, unit, vals, data["group"], sessions,
                            float(job.get("width_mm", 85)), float(job.get("font_pt", 8)), fmts):
                files.append(p.relative_to(out).as_posix())
        log(f"  Ábrák: {len(measures)} mutató × {len(fmts)} formátum")

    (out / "export.json").write_text(json.dumps({"files": files, "formats": job["formats"], "sessions": sessions,
                                                  "use_review": job.get("use_review", True)}, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    log(f"Kész: {len(files)} fájl → {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
