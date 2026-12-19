"""Statistics of a project with the bundled MouseAnalyzer statistics module, run as its own process.

    python run_stats.py <job.json>

The job names the project folder, the sessions, the comparisons and whether the review counts. The studio's
results are first copied into the shape the module expects (``statisztika/_bemenet``):

- one result folder per animal and session; several trials of an animal are joined, their runs numbered on;
- with the review: slips rejected in the Átnézés step are taken off the counts, events added there are counted
  as paw slips, and rejected events are left out of the event table;
- animal IDs the module would not recognise (it expects e.g. ``12`` or ``B7``) get a temporary number, and all
  tables are written back with the studio's IDs (``azonositok.csv`` lists the pairs).

Then ``stats_engine.run_round`` writes the tables, figures and the PDF report into ``statisztika/``.
"""

from __future__ import annotations

import csv
import json
import re
import shutil
import sys
import warnings
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve()
PKG_ROOT = HERE.parents[3]  # folder that contains the mousekinetics package
ENGINE = HERE.parents[2] / "engine"
for p in (str(PKG_ROOT), str(ENGINE)):
    if p not in sys.path:
        sys.path.insert(0, p)

PAW = {"PAW", "FOREPAW", "HINDPAW"}
OUTPUTS = ("letra_futasok.csv", "letra_allat_atlagok.csv", "hotpad_allatok.csv", "statisztika.csv", "azonositas_dontesek.csv",
           "validacios_pontozolap.csv", "validacios_kulcs_NE_NYISD_MEG_pontozas_elott.csv", "azonositok.csv")


def log(msg: str) -> None:
    try:
        print(msg, flush=True)
    except UnicodeEncodeError:
        enc = sys.stdout.encoding or "utf-8"
        print(msg.encode(enc, errors="replace").decode(enc), flush=True)


def read_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        r = csv.DictReader(fh, delimiter=";")
        return list(r.fieldnames or []), list(r)


def write_rows(path: Path, cols: list[str], rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def engine_ids(animals: list[str], parse_raw_id) -> dict[str, str]:
    """Studio ID -> ID the statistics module recognises (the same where possible)."""
    out: dict[str, str] = {}
    used: set[str] = set()
    for a in animals:
        base, tag = parse_raw_id(a)
        if base is not None and tag is None and base == a.strip().upper() and base not in used:
            out[a] = base
            used.add(base)
    n = 9001
    for a in animals:
        if a in out:
            continue
        while str(n) in used:
            n += 1
        out[a] = str(n)
        used.add(str(n))
    return out


def _num(v: object) -> float:
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return 0.0


def _fmt(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:.2f}"


def review_adjust(folder: Path) -> tuple[dict[int, dict[str, float]], set[str], bool]:
    """Per run: how the review changes the counts; ids of rejected events; whether the animal was reviewed."""
    from mousekinetics.modules.review import review  # noqa: PLC0415

    if not (folder / review.REVIEW_FILE).is_file():
        return {}, set(), False
    ev = review.load_events(folder)
    dec = review.load_decisions(folder)
    adj: dict[int, dict[str, float]] = {}
    rejected: set[str] = set()
    for e in ev["events"]:
        if dec["decisions"].get(e["id"]) != "no":
            continue
        rejected.add(e["id"])
        a = adj.setdefault(e["run"], {})
        a["Melynyulasok_Szama"] = a.get("Melynyulasok_Szama", 0) - 1
        if e["code"] in PAW:
            a["Mancs_Labhiba_Db"] = a.get("Mancs_Labhiba_Db", 0) - 1
        if e["code"] == "FOREPAW":
            a["Mellso_Labhiba_Db"] = a.get("Mellso_Labhiba_Db", 0) - 1
        if e["code"] == "HINDPAW":
            a["Hatso_Labhiba_Db"] = a.get("Hatso_Labhiba_Db", 0) - 1
        if e["code"] == "NOSE":
            a["Orr_Lenezes_Db"] = a.get("Orr_Lenezes_Db", 0) - 1
    for x in dec["added"]:
        a = adj.setdefault(int(x["run"]), {})
        a["Mancs_Labhiba_Db"] = a.get("Mancs_Labhiba_Db", 0) + 1
        a["Melynyulasok_Szama"] = a.get("Melynyulasok_Szama", 0) + 1
    for e in ev.get("filtered") or []:  # a candidate the quality filter excluded counts only when the reviewer restored it
        if dec["decisions"].get(e["id"]) != "ok":
            continue
        a = adj.setdefault(e["run"], {})
        a["Melynyulasok_Szama"] = a.get("Melynyulasok_Szama", 0) + 1
        if e["code"] in PAW:
            a["Mancs_Labhiba_Db"] = a.get("Mancs_Labhiba_Db", 0) + 1
        if e["code"] == "FOREPAW":
            a["Mellso_Labhiba_Db"] = a.get("Mellso_Labhiba_Db", 0) + 1
        if e["code"] == "HINDPAW":
            a["Hatso_Labhiba_Db"] = a.get("Hatso_Labhiba_Db", 0) + 1
        if e["code"] == "NOSE":
            a["Orr_Lenezes_Db"] = a.get("Orr_Lenezes_Db", 0) + 1
    return adj, rejected, True


def trial_of(name: str) -> int:
    m = re.search(r"_p(\d+)$", name)
    return int(m.group(1)) if m else 1


def stage(job: dict, ids: dict[str, str], stage_dir: Path) -> dict[str, object]:
    from mousekinetics.modules.review import kinematics, pose, review  # noqa: PLC0415
    from mousekinetics.modules.stats import fallback_scale  # noqa: PLC0415

    root = Path(job["project"])
    use_review = bool(job.get("use_review", True))
    info: dict[str, Any] = {"ladder_animals": 0, "hotpad_animals": 0, "reviewed": 0, "adjusted_runs": 0, "pose_cols": []}
    pose_seen: set[str] = set()
    pose_col_names = [c for c, _, _, _ in kinematics.LADDER_POSE_METRICS]
    scale_cols = [c for c, _, u, _ in kinematics.LADDER_POSE_METRICS if fallback_scale.is_length_or_speed_column(c, u)]
    approve_fallback = bool(job.get("approve_fallback_scale", False))
    info["fallback_scale_videos"] = 0
    info["fallback_scale_values_left_out"] = 0
    for key in job["sessions"]:
        # ladder: Egyed_<animal>[_p<n>]_eredmenyek -> one folder per animal
        src = root / "eredmenyek" / "letra" / key
        by_animal: dict[str, list[Path]] = {}
        if src.is_dir():
            for f in sorted(src.glob("Egyed_*_eredmenyek")):
                stem = review.subject_stem(f)
                animal = re.sub(r"_p\d+$", "", stem)
                by_animal.setdefault(animal, []).append(f)
        stand_in = fallback_scale.stems(src)
        for animal, folders in by_animal.items():
            if animal not in ids:
                continue
            eid = ids[animal]
            out = stage_dir / "letra" / key / f"Egyed_{eid}_eredmenyek"
            runs_out: list[dict[str, object]] = []
            ev_out: list[dict[str, object]] = []
            run_cols: list[str] = []
            ev_cols: list[str] = []
            offset = 0
            for folder in sorted(folders, key=lambda f: trial_of(review.subject_stem(f))):
                meas = sorted(p for p in folder.glob("*_meresi_adatok.csv") if not p.name.startswith("._"))
                if not meas:
                    continue
                adj, rejected, reviewed = review_adjust(folder) if use_review else ({}, set(), False)
                info["reviewed"] += int(reviewed)
                overall_kin: dict[str, Any] = {}
                by_run_kin: dict[int, dict[str, Any]] = {}
                if (folder / pose.POSE_FILE).is_file():
                    pdata = pose.read_pose(folder)
                    if pdata and pdata.get("frames"):
                        cal = pose.calibration(folder)
                        kin = kinematics.summarize_subject(folder, pdata, cal, review.load_events(folder))
                        overall_kin = kin.get("overall") or {}
                        by_run_kin = kin.get("by_run") or {}
                        if kin.get("step_rows"):  # one row per step, for the record (regenerated at every run)
                            from mousekinetics.modules.review import steps  # noqa: PLC0415

                            try:
                                steps.write_csv(folder / f"egyed_{review.subject_stem(folder)}{steps.STANCE_FILE_SUFFIX}", kin["step_rows"])
                            except OSError:
                                pass
                cols, rows = read_rows(meas[0])
                run_cols = run_cols or cols + ["Atnezve"]
                for pc in pose_col_names:
                    if pc not in run_cols:
                        run_cols.append(pc)
                last = offset
                blank = review.subject_stem(folder) in stand_in and not approve_fallback  # scale is the stand-in: no cm values
                if blank:
                    info["fallback_scale_videos"] += 1
                for r in rows:
                    run = int(_num(r.get("Futas_Sorszam")))
                    for col, delta in adj.get(run, {}).items():
                        if col in r:
                            r[col] = _fmt(max(0.0, _num(r[col]) + delta))
                    if adj.get(run):
                        info["adjusted_runs"] += 1
                    r["Atnezve"] = "igen" if reviewed else "nem"
                    r["Egyed_ID"] = eid
                    r["Futas_Sorszam"] = str(run + offset)
                    r_kin = by_run_kin.get(run) or overall_kin
                    for pc in pose_col_names:
                        val = r_kin.get(pc)
                        if val is not None:
                            r[pc] = _fmt(float(val))
                            pose_seen.add(pc)
                    if blank:
                        left = fallback_scale.blank_columns(r, [c for c in r if fallback_scale.is_length_or_speed_column(c)] + scale_cols)
                        info["fallback_scale_values_left_out"] += left
                    last = max(last, run + offset)
                    runs_out.append(r)
                hib = sorted(p for p in folder.glob("*_letra_hibak.csv") if not p.name.startswith("._"))
                if hib:
                    cols, rows = read_rows(hib[0])
                    ev_cols = ev_cols or cols
                    restored = {k for k, v in review.load_decisions(folder)["decisions"].items() if v == "ok"} if use_review else set()
                    for r in rows:
                        run = int(_num(r.get("Futas")))
                        if (r.get("Esemeny") or "").upper() == "KIZART":
                            rid = review.event_id(run, _num(r.get("Video_Ido_mp")), (r.get("Tipus_Kod") or "").upper())
                            if rid not in restored:
                                continue  # excluded by the quality filter and not restored: never counted
                            r["Esemeny"] = "HIBA"
                        if (r.get("Esemeny") or "").upper() == "HIBA":
                            rid = review.event_id(run, _num(r.get("Video_Ido_mp")), (r.get("Tipus_Kod") or "").upper())
                            if rid in rejected:
                                continue
                        r["Egyed_ID"] = eid
                        r["Futas"] = str(run + offset)
                        ev_out.append(r)
                offset = last
            if runs_out:
                write_rows(out / f"egyed_{eid}_meresi_adatok.csv", run_cols, runs_out)
                info["ladder_animals"] += 1
            if ev_out:
                write_rows(out / f"egyed_{eid}_letra_hibak.csv", ev_cols, ev_out)
        # hot plate: the session's summary table, first trial of every animal
        hp = root / "eredmenyek" / "hotpad" / key / "Hotpad_Osszesito.csv"
        rows_out: list[dict[str, object]] = []
        cols: list[str] = []
        seen: set[str] = set()
        if hp.is_file():
            cols, rows = read_rows(hp)
            for r in sorted(rows, key=lambda r: trial_of(str(r.get("Egyed_ID", "")))):
                animal = re.sub(r"_p\d+$", "", str(r.get("Egyed_ID", "")).strip())
                if animal not in ids or animal in seen:
                    continue
                seen.add(animal)
                if not str(r.get("Pontozasi_Plafon_mp") or "").strip():  # older table: the run's own record has the cap
                    cap = _recorded_cap(hp.parent, str(r.get("Egyed_ID", "")).strip())
                    if cap:
                        r["Pontozasi_Plafon_mp"] = _fmt(cap)
                        if "Pontozasi_Plafon_mp" not in cols:
                            cols = cols + ["Pontozasi_Plafon_mp"]
                r["Egyed_ID"] = ids[animal]
                rows_out.append(r)
        if rows_out:
            write_rows(stage_dir / "hotpad" / key / "hotpad.csv", cols, rows_out)
            info["hotpad_animals"] += len(rows_out)
    info["pose_cols"] = [c for c in pose_col_names if c in pose_seen]
    return info


def _recorded_cap(session_dir: Path, raw_id: str) -> float:
    """Score cap (s) the hot plate analysis of this animal was run with (``forras.json``), 0 if unknown."""
    for suf in ("_hotpad", "_eredmenyek"):
        try:
            v = json.loads((session_dir / f"Egyed_{raw_id}{suf}" / "forras.json").read_text(encoding="utf-8")).get("score_cap_sec")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(v, (int, float)) and v > 0:
            return float(v)
    return 0.0


def map_back(out_dir: Path, back: dict[str, str]) -> None:
    for name in OUTPUTS:
        p = out_dir / name
        if not p.is_file() or name == "azonositok.csv":
            continue
        cols, rows = read_rows(p)
        for r in rows:
            for c in ("Egyed_ID", "nyers_id", "Forras", "Video_Fajl"):
                if c in r and r[c] in back:
                    r[c] = back[r[c]]
        write_rows(p, cols, rows)


def main() -> int:
    warnings.simplefilter("ignore")
    job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    import stats_engine as se  # noqa: PLC0415

    root = Path(job["project"])
    out_dir = root / "statisztika"
    stage_dir = out_dir / "_bemenet"
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    for f in list((out_dir / "abrak").glob("*.png")) + list(out_dir.glob("jelentes_*.pdf")) + [out_dir / n for n in OUTPUTS]:
        if f.is_file():
            f.unlink()
    stage_dir.mkdir(parents=True, exist_ok=True)

    cols, animals = read_rows(root / "allatok.csv")
    animals = [a for a in animals if (a.get("Egyed_ID") or "").strip()
               and str(a.get("Bevon", "igen")).strip().lower() in ("igen", "1", "true", "i", "yes", "")]
    ids = engine_ids([a["Egyed_ID"].strip() for a in animals], se.parse_raw_id)
    back = {v: k for k, v in ids.items()}
    cov = job.get("covariate") or {}
    cov_cols: dict[str, str] = {}
    for key, vals in (cov.get("values") or {}).items():
        col = f"{cov['name']} ({key})"
        cov_cols[key] = col
        for a in animals:
            v = vals.get(a["Egyed_ID"].strip())
            a[col] = "" if v is None else str(v)
    for a in animals:
        a["Egyed_ID"] = ids[a["Egyed_ID"].strip()]
        a["Bevon"] = "igen"
    out_cols = (cols if "Bevon" in cols else cols + ["Bevon"]) + list(cov_cols.values())
    write_rows(stage_dir / "allatok.csv", out_cols, animals)
    if cov_cols:
        log(f"  kovariáns a naplóból: {cov['name']} ({len(cov_cols)} mérési alkalom)")
    if any(k.upper() != v for k, v in ids.items()):
        write_rows(out_dir / "azonositok.csv", ["Egyed_ID", "Statisztikai_ID"],
                   [{"Egyed_ID": k, "Statisztikai_ID": v} for k, v in ids.items()])

    log(f"Adatok előkészítése: {len(animals)} állat, {len(job['sessions'])} mérési alkalom…")
    info = stage(job, ids, stage_dir)
    log(f"  létra: {info['ladder_animals']} állat-alkalom, hotpad: {info['hotpad_animals']} állat-alkalom")
    if info.get("fallback_scale_videos"):
        log(f"  tartalék skálájú videó: {info['fallback_scale_videos']} (cm és cm/s értékeik kimaradtak: {info['fallback_scale_values_left_out']} érték)")
    if job.get("approve_fallback_scale"):
        log("  FIGYELEM: a tartalék skálájú videók cm és cm/s értékei bent maradtak (kifejezett jóváhagyás)")
    if job.get("include_undecided_hotpad"):
        log("  FIGYELEM: a döntés nélküli hotpad-próbák (reakció nem detektálva) eseményként bent maradnak (kifejezett beállítás)")
    if job.get("use_review", True):
        log(f"  átnézett eredménymappák: {info['reviewed']}, az átnézés miatt módosult futások: {info['adjusted_runs']}")
    sessions = job["sessions"]
    cfg = se.RoundConfig(
        name=job.get("name") or root.name, root=stage_dir, times=sessions,
        ladder_sources=[{"time": k, "glob": f"letra/{k}/Egyed_*_eredmenyek"} for k in sessions],
        hotpad_sources=[{"time": k, "csv": f"hotpad/{k}/hotpad.csv"} for k in sessions],
        animals_csv="allatok.csv", facet=job.get("facet") or None, color=job.get("color") or None,
        color_order=job.get("color_order") or [], comparisons=job.get("comparisons") or [], covariate_cols=cov_cols,
        primary=job.get("primary") or "", include_undecided_hotpad=bool(job.get("include_undecided_hotpad", False)),
    )
    from mousekinetics.modules.review import kinematics  # noqa: PLC0415

    eff_metrics = list(se.LADDER_METRICS)
    pose_cols_present = set(info.get("pose_cols") or [])
    for col, label, unit, trans in kinematics.LADDER_POSE_METRICS:
        if col in pose_cols_present:
            eff_metrics.append({"col": col, "label": f"{label} ({unit})", "transform": trans})

    log("Statisztika számítása (kevert modellek, Kaplan–Meier, FDR)…")
    summary = se.run_round(cfg, out_dir, metrics=eff_metrics)
    map_back(out_dir, back)
    summary.update(info)
    versions = {"stats_engine": getattr(se, "STATS_ENGINE_VERSION", "")}
    for mod in ("numpy", "pandas", "scipy", "statsmodels", "matplotlib"):
        try:
            versions[mod] = __import__(mod).__version__
        except Exception:  # noqa: BLE001 - optional package
            versions[mod] = ""
    summary["versions"] = versions
    try:  # the validation figures that belong to this engine version, saved with the statistics
        from mousekinetics.core.project import open_project  # noqa: PLC0415
        from mousekinetics.modules.review import validation  # noqa: PLC0415

        snap = validation.snapshot(open_project(root))
        sm = (snap["report"].get("sample") or {})
        if sm.get("scored_recordings"):
            summary["validation"] = {"engine": snap["engine"], "recordings": sm["scored_recordings"],
                                     "precision": sm["overall"]["all"]["precision"], "recall": sm["overall"]["all"]["sensitivity"],
                                     "f1": sm["overall"]["all"]["f1"]}
            log(f"  validáció: {sm['scored_recordings']} vak pontozott felvétel, F1 {sm['overall']['all']['f1']} (motor {snap['engine']})")
    except Exception as exc:  # noqa: BLE001 - the report is extra, never a reason to fail the statistics
        log(f"  validációs riport nem készült: {exc}")
    (out_dir / "osszefoglalo.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    log("Kész: " + ", ".join(f"{k}={v}" for k, v in summary.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
