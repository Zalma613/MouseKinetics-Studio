"""Pre-statistics data quality audit for MouseKinetics Studio."""

from __future__ import annotations

import csv
import json
import statistics
from pathlib import Path
from typing import Any, Optional

from ...core.animals import included
from ...core.project import CALIB_DIR, Project
from ..journal import journal as jr
from ..review import review, validation
from ..review.steps import STANCE_FILE_SUFFIX as STEP_FILE_SUFFIX

MAX_ITEMS = 12
MAX_RMS_MM = 2.5

_TEST_LABELS = {
    "letra": "Létra",
    "hotpad": "Hotpad",
}


def _pack(
    check_id: str,
    severity: str,
    title: str,
    summary: str,
    items: list[str] | None = None,
    goto: str = "",
) -> dict[str, Any]:
    all_items = items or []
    return {
        "id": check_id,
        "severity": severity,
        "title": title,
        "summary": summary,
        "items": all_items[:MAX_ITEMS],
        "more": max(0, len(all_items) - MAX_ITEMS),
        "goto": goto,
    }


def _sess_name(p: Project, key_or_name: str) -> str:
    s = p.session(key_or_name)
    return s.name if s is not None else key_or_name


def _test_name(test: str) -> str:
    return _TEST_LABELS.get(test, test)


def _check_groups(p: Project) -> dict[str, Any]:
    _, raw_rows = p.animals()
    rows = included(raw_rows)
    if not rows:
        return _pack(
            "groups",
            "error",
            "Csoportbeosztás",
            "Nincs bevont állat az állattáblában.",
            goto="projekt",
        )
    no_group = [r["Egyed_ID"].strip() for r in rows if not (r.get("Csoport") or "").strip()]
    if no_group:
        return _pack(
            "groups",
            "warn",
            "Csoportbeosztás",
            f"{len(no_group)} állatnál hiányzik a csoport megadása.",
            items=no_group,
            goto="projekt",
        )
    groups = {(r.get("Csoport") or "").strip() for r in rows if (r.get("Csoport") or "").strip()}
    if len(groups) < 2:
        return _pack(
            "groups",
            "warn",
            "Csoportbeosztás",
            f"Csak {len(groups)} csoport van megadva — összehasonlításhoz legalább 2 csoport kell.",
            goto="projekt",
        )
    return _pack(
        "groups",
        "ok",
        "Csoportbeosztás",
        f"Minden bevont állat be van sorolva ({len(groups)} csoport, {len(rows)} állat).",
    )


def _check_completeness(p: Project, matrix: dict[str, Any]) -> dict[str, Any]:
    sessions = {s["key"]: s["name"] for s in matrix.get("sessions", [])}
    tests = matrix.get("tests", [])
    total_active = 0
    analyzed_or_rev = 0
    recorded_only: list[str] = []
    missing: list[str] = []

    for row in matrix.get("animals", []):
        aid = row.get("id", "")
        cells = row.get("cells", {})
        for test in tests:
            t_cells = cells.get(test, {})
            for skey, sname in sessions.items():
                st = (t_cells.get(skey) or {}).get("state", "missing")
                if st == "inactive":
                    continue
                total_active += 1
                if st in ("analyzed", "reviewed", "source"):
                    analyzed_or_rev += 1
                elif st == "recorded":
                    recorded_only.append(f"{aid} · {_test_name(test)} · {sname} (nem elemzett)")
                else:
                    missing.append(f"{aid} · {_test_name(test)} · {sname} (hiányzik)")

    if total_active > 0 and analyzed_or_rev == 0:
        return _pack(
            "completeness",
            "error",
            "Mérés-mátrix teljessége",
            "Még nincs elemzett felvétel a projektben.",
            items=(recorded_only + missing),
            goto="elemzes",
        )
    if recorded_only or missing:
        parts = []
        if missing:
            parts.append(f"{len(missing)} hiányzó mérés")
        if recorded_only:
            parts.append(f"{len(recorded_only)} elemzetlen videó")
        return _pack(
            "completeness",
            "warn",
            "Mérés-mátrix teljessége",
            ", ".join(parts) + ".",
            items=(recorded_only + missing),
            goto="elemzes" if recorded_only else "felvetel",
        )
    return _pack(
        "completeness",
        "ok",
        "Mérés-mátrix teljessége",
        f"Minden aktív mérés ({total_active} db) elemezve van.",
    )


def _check_review(p: Project, subs: list[dict[str, Any]]) -> dict[str, Any]:
    if not subs:
        return _pack(
            "review",
            "warn",
            "Átnézés állapota",
            "Még nincs átnézhető eredmény.",
            goto="elemzes",
        )
    open_subs = [s for s in subs if s.get("open", 0) > 0]
    zero_runs = [s for s in subs if s.get("runs", 0) == 0]
    if open_subs or zero_runs:
        items: list[str] = []
        for s in open_subs:
            items.append(f"{s['animal']} · {_sess_name(p, s['session'])} ({s['open']} nyitott)")
        for s in zero_runs:
            items.append(f"{s['animal']} · {_sess_name(p, s['session'])} (0 futás)")
        open_total = sum(int(s.get("open", 0)) for s in open_subs)
        parts = []
        if open_subs:
            parts.append(f"{open_total} ellenőrizetlen esemény ({len(open_subs)} állat)")
        if zero_runs:
            parts.append(f"{len(zero_runs)} felvételnél 0 futás")
        return _pack(
            "review",
            "warn",
            "Átnézés állapota",
            ", ".join(parts) + ".",
            items=items,
            goto="atnezes",
        )
    return _pack(
        "review",
        "ok",
        "Átnézés állapota",
        f"Minden esemény ellenőrizve van ({len(subs)} felvétel).",
    )


def _check_calibration(p: Project) -> dict[str, Any]:
    cal_dir = p.folder / CALIB_DIR
    files = sorted(cal_dir.glob("*.json")) if cal_dir.is_dir() else []
    if not files:
        return _pack(
            "calibration",
            "ok",
            "Kalibráció és kamerastabilitás",
            "Nincs mentett kalibráció (opcionális).",
        )
    issues: list[str] = []
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            issues.append(f"{f.stem}: olvashatatlan kalibrációs fájl")
            continue
        drift = data.get("drift")
        if isinstance(drift, dict) and drift.get("moved") is True:
            shift = drift.get("max_shift_mm")
            extra = f" ({shift} mm)" if isinstance(shift, (int, float)) else ""
            issues.append(f"{f.stem}: a kamera elmozdult{extra}")
        fit = data.get("fit")
        if isinstance(fit, dict):
            if fit.get("ok") is False:
                issues.append(f"{f.stem}: sikertelen illesztés")
            else:
                rms = fit.get("rms_mm")
                if isinstance(rms, (int, float)) and rms > MAX_RMS_MM:
                    issues.append(f"{f.stem}: nagy illesztési hiba (RMS {rms:.2f} mm)")
    if issues:
        return _pack(
            "calibration",
            "warn",
            "Kalibráció és kamerastabilitás",
            f"{len(issues)} kalibrációs figyelmeztetés ({len(files)} fájlból).",
            items=issues,
            goto="kalibracio",
        )
    return _pack(
        "calibration",
        "ok",
        "Kalibráció és kamerastabilitás",
        f"{len(files)} mentett kalibráció rendben.",
    )


def _check_fallbacks(subs: list[dict[str, Any]], approved_scale: bool = False) -> dict[str, Any]:
    """Videos the analysis could not calibrate or time properly: it carried on with a stand-in and marked it."""
    title = "Az elemzés tartalék értékei"
    sessions: dict[Path, tuple[str, str]] = {}
    hotpad: list[str] = []
    for s in subs:
        folder = Path(s["folder"])
        sessions[folder.parent] = (s["test"], s["session"])
        if s.get("kind") == "hotpad":
            for f in folder.glob("*_hotpad_osszesito.csv"):
                try:
                    with f.open(encoding="utf-8-sig", newline="") as fh:
                        rows = list(csv.DictReader(fh, delimiter=";"))
                except (OSError, ValueError, csv.Error):
                    continue
                for r in rows:
                    if "30 fps feltételezve" in (r.get("Figyelmeztetes") or ""):
                        hotpad.append(f"{s['session']} · {s['animal']}: ismeretlen képkockasebesség, 30 fps feltételezve")
    items: list[str] = list(hotpad)
    checked = 0
    for sess_dir, (_, sess) in sorted(sessions.items()):
        rep = sess_dir / "_kalibracio" / "kalibracio.csv"
        if not rep.is_file():
            continue
        checked += 1
        try:
            with rep.open(encoding="utf-8-sig", newline="") as fh:
                rows = list(csv.DictReader(fh, delimiter=";"))
        except (OSError, ValueError, csv.Error):
            continue
        for r in rows:
            if (r.get("Visszaeses") or "").strip().lower() != "igen":
                continue
            why = []
            if (r.get("Kalibracio_forras") or "").endswith("fallback"):
                why.append("az automatikus kalibráció nem sikerült, az első videóé van használva")
            if r.get("Skala_forras") == "tartalek_40":
                why.append("a skála nem mérhető, fix 40 px/cm (a cm és cm/s értékek megbízhatatlanok)")
            if str(r.get("FPS_forras") or "").startswith("default"):
                why.append("ismeretlen képkockasebesség, alapérték (az idők pontatlanok)")
            items.append(f"{sess} · {r.get('Video', '')}: " + "; ".join(why))
    if items:
        scale = any("fix 40 px/cm" in i for i in items)
        tail = ""
        if scale:
            tail = (" A tartalék skálájú videók cm és cm/s értékei jóváhagyás miatt bent maradnak a statisztikában."
                    if approved_scale else " A tartalék skálájú videók cm és cm/s értékei kimaradnak a statisztikából (jóváhagyni a Statisztika beállításaiban lehet).")
        return _pack("fallbacks", "warn", title, f"{len(items)} videó tartalék értékkel készült: a sebesség- és időmutatóik gyanúsak." + tail,
                     items=items, goto="elemzes")
    return _pack("fallbacks", "ok", title, f"{checked} kalibrációs jelentésben nincs tartalék érték." if checked else "Nincs tartalék érték jelölve.")


UNDECIDED_MARK = "reakció nem detektálva"  # source text of a hot plate trial that needs a manual endpoint


def _check_undecided_hotpad(subs: list[dict[str, Any]], allowed: bool = False) -> dict[str, Any]:
    """Hot plate trials where no reaction was found and nobody chose an endpoint: the value is only the removal time.

    Without a decision the statistics leave them out; that is an error until each is decided (or the plan says explicitly
    that they stay in as events, then it is a warning)."""
    title = "Döntésre váró hotpad-próbák"
    items: list[str] = []
    checked = 0
    for s in subs:
        if s.get("kind") != "hotpad":
            continue
        for f in Path(s["folder"]).glob("*_hotpad_osszesito.csv"):
            try:
                with f.open(encoding="utf-8-sig", newline="") as fh:
                    rows = list(csv.DictReader(fh, delimiter=";"))
            except (OSError, ValueError, csv.Error):
                continue
            checked += 1
            if any(UNDECIDED_MARK in (r.get("Allat_Ideje_Forras") or "") for r in rows):
                items.append(f"{s['session']} · {s['animal']}: nincs észlelt reakció, kézi végpontot kell választani")
    if items:
        if allowed:
            return _pack("undecided_hotpad", "warn", title,
                         f"{len(items)} hotpad-próbában nincs döntés; kifejezett beállítás miatt eseményként (a levétel idejénél) bent maradnak.",
                         items=items, goto="atnezes")
        return _pack("undecided_hotpad", "error", title,
                     f"{len(items)} hotpad-próba kézi döntésre vár (nincs észlelt reakció). Döntés nélkül a statisztika kihagyja őket.",
                     items=items, goto="atnezes")
    return _pack("undecided_hotpad", "ok", title, f"{checked} hotpad-próba között nincs döntésre váró." if checked else "Nincs hotpad-próba.")


UNASSIGNED_SHARE_WARN = 0.30


def _check_unassigned_faults(subs: list[dict[str, Any]]) -> dict[str, Any]:
    """Faults that fit no step (``Nulla_Ok = nem_rendelt`` rows of ``egyed_*_lepesek.csv``; a body drop does not count): a high share means the step detection
    does not suit that recording, so its fault rate is unreliable."""
    title = "Lépéshez nem rendelhető hibák"
    items: list[str] = []
    checked = 0
    for s in subs:
        n = orphan = 0
        for f in Path(s["folder"]).glob(f"egyed_*{STEP_FILE_SUFFIX}"):
            try:
                with f.open(encoding="utf-8-sig", newline="") as fh:
                    for r in csv.DictReader(fh, delimiter=";"):
                        if (r.get("Hiba") or "").strip() != "igen":
                            continue
                        n += 1
                        why = r.get("Nulla_Ok")
                        # older files have no reason column: every 0 point counted as unassigned, as before
                        orphan += 1 if ((why or "").strip() == "nem_rendelt" if why is not None else (r.get("Pont") or "").strip() == "0") else 0
            except (OSError, ValueError, csv.Error):
                continue
        if n == 0:
            continue
        checked += 1
        if orphan / n > UNASSIGNED_SHARE_WARN:
            items.append(f"{s['session']} · {s['animal']}: {orphan} / {n} hiba nem rendelhető lépéshez ({100 * orphan / n:.0f}%)")
    if items:
        return _pack("unassigned_faults", "warn", title,
                     f"{len(items)} felvételen a hibák több mint {int(UNASSIGNED_SHARE_WARN * 100)}%-a nem esik lépésbe: "
                     "a lépésdetektálás küszöbei nem illenek ezekre a felvételekre.", items=items, goto="elemzes")
    return _pack("unassigned_faults", "ok", title,
                 f"{checked} felvételen a lépéshez nem rendelhető hibák aránya rendben." if checked else "Nincs lépésadat.")


def _tukey_high(
    pairs: list[tuple[dict[str, Any], float]],
    min_gap: float,
    min_val: float,
) -> list[tuple[dict[str, Any], float, float]]:
    if len(pairs) < 4:
        return []
    vals = [v for _, v in pairs]
    q1, med, q3 = statistics.quantiles(vals, n=4, method="inclusive")
    iqr = q3 - q1
    fence = (q3 + 1.5 * iqr) if iqr > 0 else max(med * 2.5, med + min_gap)
    out: list[tuple[dict[str, Any], float, float]] = []
    for sub, v in pairs:
        if v > fence and v >= min_val and (v - med) >= min_gap:
            out.append((sub, v, med))
    return out


def _check_outliers(p: Project, subs: list[dict[str, Any]]) -> dict[str, Any]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for s in subs:
        groups.setdefault((s["test"], s["session"]), []).append(s)

    checked_groups = 0
    flagged: list[str] = []
    for (_, _), grp in sorted(groups.items()):
        if len(grp) < 4:
            continue
        checked_groups += 1
        fault_pairs: list[tuple[dict[str, Any], float]] = []
        dur_pairs: list[tuple[dict[str, Any], float]] = []
        for s in grp:
            reviewed_any = (s.get("confirmed", 0) + s.get("rejected", 0) + s.get("added", 0)) > 0
            faults = float((s.get("confirmed", 0) + s.get("added", 0)) if reviewed_any else s.get("found", 0))
            fault_pairs.append((s, faults))
            try:
                ev = review.load_events(Path(s["folder"]))
                durs = [
                    float(r["end"] - r["start"])
                    for r in ev.get("runs", [])
                    if r.get("start") is not None and r.get("end") is not None and (r["end"] - r["start"]) > 0
                ]
                if durs:
                    dur_pairs.append((s, sum(durs) / len(durs)))
            except OSError:
                pass
        for s, val, med in _tukey_high(fault_pairs, min_gap=2.0, min_val=3.0):
            flagged.append(f"{s['animal']} · {_sess_name(p, s['session'])}: {val:g} hiba (medián: {med:g})")
        for s, val, med in _tukey_high(dur_pairs, min_gap=5.0, min_val=8.0):
            flagged.append(f"{s['animal']} · {_sess_name(p, s['session'])}: {val:.1f} s futásidő (medián: {med:.1f} s)")

    if flagged:
        return _pack(
            "outliers",
            "warn",
            "Kiugró értékek (Outlier-ek)",
            f"{len(flagged)} kiugró értéket találtam a hibaszámokban vagy futásidőkben.",
            items=flagged,
            goto="atnezes",
        )
    if checked_groups == 0:
        return _pack(
            "outliers",
            "ok",
            "Kiugró értékek (Outlier-ek)",
            "Kevés minta (n < 4 / alkalom) a kiugró értékek szűréséhez.",
        )
    return _pack(
        "outliers",
        "ok",
        "Kiugró értékek (Outlier-ek)",
        "Nem találtam kirívó kiugró értéket.",
    )


def _check_journal(p: Project) -> dict[str, Any]:
    entries = jr.read_entries(p)
    if not entries:
        return _pack(
            "journal",
            "ok",
            "Napló adatok ellenőrzése",
            "Nincs naplóadat (opcionális).",
        )
    qs = {q["key"]: q for q in jr.load_quantities(p)}
    entries_sorted = sorted(entries, key=lambda r: (r.get("Datum", ""), r.get("Egyed_ID", ""), r.get("Mennyiseg", "")))
    prev_vals: dict[tuple[str, str], float] = {}
    flagged: list[str] = []
    for r in entries_sorted:
        qkey = r.get("Mennyiseg", "")
        aid = r.get("Egyed_ID", "")
        datum = r.get("Datum", "")
        val = jr._num(r.get("Ertek"))
        if qkey not in qs or val is None:
            continue
        q = qs[qkey]
        fl = jr.flags(q, val, prev_vals.get((aid, qkey)))
        prev_vals[(aid, qkey)] = val
        if fl:
            unit = f" {q['unit']}" if q.get("unit") else ""
            flagged.append(f"{aid} · {datum} · {q['name']}: {val:g}{unit} ({', '.join(fl)})")

    if flagged:
        return _pack(
            "journal",
            "warn",
            "Napló adatok ellenőrzése",
            f"{len(flagged)} jelzett érték a naplóban (tartományon kívüli vagy nagy ugrás).",
            items=flagged,
            goto="naplo",
        )
    return _pack(
        "journal",
        "ok",
        "Napló adatok ellenőrzése",
        "A napló értékei a megadott határokon belül vannak.",
    )


MIN_SENSITIVITY = 0.80
MAX_SESSION_GAP = 0.15


def _check_validation(p: Project) -> dict[str, Any]:
    """Has the ladder detector been checked against manual scoring, session by session?"""
    title = "Létra-detektor validálása"
    rep = validation.compute(p)
    if not rep["by_session"] and not (rep.get("sample") or {}).get("by_session"):
        return _pack("validation", "ok", title, "Nincs létra-eredmény.")
    smp = rep.get("sample")
    if smp and smp["scored_recordings"]:
        rep = {**rep, **{k: smp[k] for k in ("scored_recordings", "by_session")}}  # the blind random sample counts, not the rest
    if not rep["scored_recordings"]:
        return _pack("validation", "warn", title,
                     "Nincs kézzel pontozott felvétel: az automatikus hibaszám még nincs validálva. "
                     "Pontozz alkalmanként a felvételek legalább 10%-át (az Átnézés vak módjában).",
                     goto="atnezes")
    items: list[str] = []
    sens: dict[str, float] = {}
    for r in rep["by_session"]:
        m = r["blind"] if r["blind"]["recordings"] else r["all"]
        name = r["session"]
        if not r["enough"]:
            share = 0 if r["scored_share"] is None else round(100 * r["scored_share"])
            items.append(f"{name}: csak {share}% van kézzel pontozva (cél: 10%)")
        if m["sensitivity"] is not None:
            sens[name] = m["sensitivity"]
            ci = m.get("sensitivity_ci")
            # warn only when even the upper end of the 95 % interval is below the limit (small samples are uncertain)
            if m["sensitivity"] < MIN_SENSITIVITY and (not ci or ci[1] < MIN_SENSITIVITY):
                items.append(f"{name}: a detektor az események {round(100 * m['sensitivity'])}%-át találta meg")
    if len(sens) >= 2 and max(sens.values()) - min(sens.values()) > MAX_SESSION_GAP:
        items.append("A pontosság alkalmanként nagyon eltér, az alkalmak hibaszámai nem hasonlíthatók össze")
    if items:
        return _pack("validation", "warn", title, f"{len(items)} figyelmeztetés a validációs riportban.", items=items, goto="atnezes")
    return _pack("validation", "ok", title, f"{rep['scored_recordings']} kézzel pontozott felvétel, alkalmanként elegendő egyezés.")


def _settings(p: Project) -> dict[str, Any]:
    from . import stats  # noqa: PLC0415

    return stats.load_settings(p)


def run_quality_check(p: Project, matrix: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Run all pre-statistics checks on the open project and summarize severities."""
    subs = review.subjects(p)
    checks = [
        _check_groups(p),
        _check_completeness(p, matrix or {}),
        _check_review(p, subs),
        _check_calibration(p),
        _check_fallbacks(subs, approved_scale=bool(_settings(p).get("approve_fallback_scale"))),
        _check_unassigned_faults(subs),
        _check_undecided_hotpad(subs, allowed=bool(_settings(p).get("include_undecided_hotpad"))),
        _check_outliers(p, subs),
        _check_journal(p),
        _check_validation(p),
    ]
    counts = {"error": 0, "warn": 0, "ok": 0}
    for c in checks:
        sev = c["severity"]
        counts[sev] = counts.get(sev, 0) + 1
    return {
        "ok": counts["error"] == 0 and counts["warn"] == 0,
        "ready": counts["error"] == 0,
        "counts": counts,
        "checks": checks,
    }
