"""Rung-level foot-fault heatmap & forepaw/hindpaw breakdown for calibrated and reviewed ladder sessions."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ...core.animals import included
from ...core.project import Project
from ..review import review

FORE_CODES = {"FOREPAW", "MELLSO"}
HIND_CODES = {"HINDPAW", "HATSO"}
GEN_PAW_CODES = {"PAW", "SLIP", "DEEP", "MANCS"}
NOSE_CODES = {"NOSE", "ORR"}


def _classify_code(code: str) -> str:
    c = (code or "").strip().upper()
    if c in FORE_CODES:
        return "forepaw"
    if c in HIND_CODES:
        return "hindpaw"
    if c in NOSE_CODES:
        return "nose"
    if c in GEN_PAW_CODES or not c:
        return "general_paw"
    return "other"


def _folder_max_rung(folder: Path) -> int:
    for pat, key in (("_kalibracio.json", "rungs"), ("_ladder_registration.json", "total_rungs")):
        for f in folder.glob(f"*{pat}"):
            if f.name.startswith("._"):
                continue
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                val = d.get(key)
                if isinstance(val, list):
                    return max((int(r.get("id") or 0) for r in val if isinstance(r, dict)), default=len(val))
                if isinstance(val, (int, float)) and int(val) > 0:
                    return int(val)
            except (OSError, ValueError, TypeError):
                pass
    return 0


def compute_rung_profile_from_paths(
    root: Path,
    sessions: list[tuple[str, str]],
    group_map: dict[str, str],
    use_review: bool = True,
) -> dict[str, Any]:
    """Computes rung error heatmap and forepaw/hindpaw breakdown across ladder sessions."""
    by_gs: dict[tuple[str, str], dict[str, Any]] = {}
    rung_totals: dict[int, dict[str, int]] = {}
    max_rung = 0
    total_runs = 0
    total_fore = 0
    total_hind = 0
    total_gen = 0
    total_nose = 0
    sess_order: list[str] = []

    for skey, sname in sessions:
        src = root / "eredmenyek" / "letra" / skey
        if not src.is_dir():
            continue
        for folder in sorted(x for x in src.iterdir() if x.is_dir() and x.name.startswith("Egyed_")):
            raw_stem = review.subject_stem(folder)
            animal = re.sub(r"_p\d+$", "", raw_stem)
            if group_map and animal not in group_map:
                continue
            grp = (group_map.get(animal) or "").strip() or "–"
            ev = review.load_events(folder)
            dec = review.load_decisions(folder) if use_review else {"decisions": {}, "added": [], "types": {}}
            n_runs = len(ev.get("runs") or [])
            if not n_runs and not (ev.get("events") or []) and not (dec.get("added") or []):
                continue

            if sname not in sess_order:
                sess_order.append(sname)

            max_rung = max(max_rung, _folder_max_rung(folder))
            gs_key = (grp, skey)
            bucket = by_gs.setdefault(gs_key, {
                "group": grp,
                "session": sname,
                "session_key": skey,
                "_animals": set(),
                "runs": 0,
                "forepaw": 0,
                "hindpaw": 0,
                "general_paw": 0,
                "nose": 0,
                "rungs": {},
            })
            bucket["_animals"].add(animal)
            bucket["runs"] += n_runs
            total_runs += n_runs

            types = dec.get("types") or {}
            decisions = dec.get("decisions") or {}

            def _record_event(code_str: str, rung_val: Any, target: dict[str, Any]) -> None:
                nonlocal max_rung, total_fore, total_hind, total_gen, total_nose
                cat = _classify_code(code_str)
                if cat == "forepaw":
                    target["forepaw"] += 1
                    total_fore += 1
                elif cat == "hindpaw":
                    target["hindpaw"] += 1
                    total_hind += 1
                elif cat == "general_paw":
                    target["general_paw"] += 1
                    total_gen += 1
                elif cat == "nose":
                    target["nose"] += 1
                    total_nose += 1

                if cat in ("forepaw", "hindpaw", "general_paw") and rung_val is not None:
                    try:
                        r_id = int(rung_val)
                    except (ValueError, TypeError):
                        r_id = 0
                    if r_id > 0:
                        max_rung = max(max_rung, r_id)
                        target["rungs"][r_id] = target["rungs"].get(r_id, 0) + 1
                        rt = rung_totals.setdefault(r_id, {"count": 0, "forepaw": 0, "hindpaw": 0, "general_paw": 0})
                        rt["count"] += 1
                        rt[cat] += 1

            for e in ev.get("events") or []:
                if use_review and decisions.get(e.get("id")) == "no":
                    continue
                ov_code = str(types.get(e.get("id")) or e.get("code") or "").upper()
                _record_event(ov_code, e.get("rung"), bucket)

            if use_review:
                for a in dec.get("added") or []:
                    a_code = str(types.get(a.get("id")) or a.get("code") or "PAW").upper()
                    _record_event(a_code, a.get("rung"), bucket)

    groups = sorted({v["group"] for v in by_gs.values()})
    rungs = list(range(1, max_rung + 1)) if max_rung > 0 else []
    has_rungs = bool(rungs and rung_totals)

    heatmap: list[dict[str, Any]] = []
    paw_breakdown: list[dict[str, Any]] = []
    max_count = 0
    max_per_run = 0.0

    ordered_keys = [(g, skey) for skey, _ in sessions for g in groups if (g, skey) in by_gs]
    for gs_key in ordered_keys:
        b = by_gs[gs_key]
        runs_n = b["runs"]
        denom = runs_n if runs_n > 0 else 1
        t_paw = b["forepaw"] + b["hindpaw"] + b["general_paw"]

        counts_str: dict[str, int] = {}
        per_run_str: dict[str, float] = {}
        for r_id in rungs:
            cnt = b["rungs"].get(r_id, 0)
            pr = round(cnt / denom, 3)
            counts_str[str(r_id)] = cnt
            per_run_str[str(r_id)] = pr
            max_count = max(max_count, cnt)
            max_per_run = max(max_per_run, pr)

        heatmap.append({
            "group": b["group"],
            "session": b["session"],
            "session_key": b["session_key"],
            "animals": len(b["_animals"]),
            "runs": runs_n,
            "total_faults": t_paw,
            "counts": counts_str,
            "per_run": per_run_str,
        })
        paw_breakdown.append({
            "group": b["group"],
            "session": b["session"],
            "session_key": b["session_key"],
            "animals": len(b["_animals"]),
            "runs": runs_n,
            "forepaw": b["forepaw"],
            "hindpaw": b["hindpaw"],
            "general_paw": b["general_paw"],
            "nose": b["nose"],
            "total_paw": t_paw,
            "fore_pct": round(100.0 * b["forepaw"] / t_paw, 1) if t_paw else 0.0,
            "hind_pct": round(100.0 * b["hindpaw"] / t_paw, 1) if t_paw else 0.0,
            "gen_pct": round(100.0 * b["general_paw"] / t_paw, 1) if t_paw else 0.0,
            "fore_per_run": round(b["forepaw"] / denom, 3),
            "hind_per_run": round(b["hindpaw"] / denom, 3),
            "total_paw_per_run": round(t_paw / denom, 3),
        })

    hotspots = [
        {
            "rung": r_id,
            "count": info["count"],
            "per_run": round(info["count"] / max(1, total_runs), 3),
            "forepaw": info["forepaw"],
            "hindpaw": info["hindpaw"],
            "general_paw": info["general_paw"],
        }
        for r_id, info in sorted(rung_totals.items(), key=lambda x: (-x[1]["count"], x[0]))[:6]
        if info["count"] > 0
    ]

    return {
        "ready": bool(paw_breakdown),
        "has_rungs": has_rungs,
        "rungs": rungs,
        "rung_totals": {str(k): v for k, v in rung_totals.items()},
        "groups": groups,
        "sessions": sess_order,
        "max_count": max_count,
        "max_per_run": round(max_per_run, 3),
        "heatmap": heatmap,
        "hotspots": hotspots,
        "paw_breakdown": paw_breakdown,
        "totals": {
            "runs": total_runs,
            "total_paw": total_fore + total_hind + total_gen,
            "forepaw": total_fore,
            "hindpaw": total_hind,
            "general_paw": total_gen,
            "nose": total_nose,
        },
    }


def compute_rung_profile(p: Project, use_review: bool = True) -> dict[str, Any]:
    """Project wrapper for rung error heatmap and forepaw/hindpaw breakdown."""
    _, raw_rows = p.animals()
    inc_rows = included(raw_rows)
    group_map = {r["Egyed_ID"].strip(): (r.get("Csoport") or "").strip() for r in inc_rows if (r.get("Egyed_ID") or "").strip()}
    sessions = [(s.key, s.name) for s in p.sessions]
    return compute_rung_profile_from_paths(p.folder, sessions, group_map, use_review=use_review)


def paw_breakdown_csv(profile: dict[str, Any]) -> str:
    """Returns OriginPro-ready 3-row header CSV of forepaw/hindpaw breakdown."""
    import csv  # noqa: PLC0415
    import io  # noqa: PLC0415

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Group", "Session", "Animals", "Runs", "Forepaw", "Hindpaw", "General_Paw", "Total_Paw", "Forepaw_pct", "Hindpaw_pct", "Fore_per_run", "Hind_per_run", "Paw_per_run", "Nose_dips"])
    w.writerow(["", "", "n", "n", "count", "count", "count", "count", "%", "%", "faults/run", "faults/run", "faults/run", "count"])
    w.writerow(["Group", "Session", "Animals", "Runs", "Forepaw faults", "Hindpaw faults", "Unspecified paw faults", "Total paw faults", "Forepaw %", "Hindpaw %", "Forepaw / run", "Hindpaw / run", "Total paw / run", "Nose dips"])
    for r in profile.get("paw_breakdown") or []:
        w.writerow([
            r["group"], r["session"], r["animals"], r["runs"],
            r["forepaw"], r["hindpaw"], r["general_paw"], r["total_paw"],
            r["fore_pct"], r["hind_pct"], r["fore_per_run"], r["hind_per_run"],
            r["total_paw_per_run"], r["nose"],
        ])
    return buf.getvalue()


def rung_profile_csv(profile: dict[str, Any]) -> str:
    """Returns OriginPro-ready 3-row header CSV for rung fault profile (falls back to paw breakdown if no rungs)."""
    if not profile.get("has_rungs"):
        return paw_breakdown_csv(profile)

    import csv  # noqa: PLC0415
    import io  # noqa: PLC0415

    hm = profile.get("heatmap") or []
    rtot = profile.get("rung_totals") or {}
    buf = io.StringIO()
    w = csv.writer(buf)
    hdr_ln = ["Rung_ID"]
    hdr_un = [""]
    hdr_cm = ["X"]
    for row in hm:
        tag = f"{row['group']}_{row['session']}"
        hdr_ln += [f"{tag}_per_run", f"{tag}_count"]
        hdr_un += ["faults/run", "count"]
        hdr_cm += [f"{row['group']} | {row['session']} (faults/run)", f"{row['group']} | {row['session']} (count)"]
    hdr_ln += ["Total_Forepaw", "Total_Hindpaw", "Total_General_Paw", "Total_All"]
    hdr_un += ["count", "count", "count", "count"]
    hdr_cm += ["All forepaw faults", "All hindpaw faults", "All unspecified paw faults", "Total paw faults"]
    w.writerow(hdr_ln)
    w.writerow(hdr_un)
    w.writerow(hdr_cm)
    for r_id in profile.get("rungs") or []:
        rk = str(r_id)
        out: list[Any] = [r_id]
        for row in hm:
            out += [row["per_run"].get(rk, 0.0), row["counts"].get(rk, 0)]
        tot = rtot.get(rk) or {}
        out += [tot.get("forepaw", 0), tot.get("hindpaw", 0), tot.get("general_paw", 0), tot.get("count", 0)]
        w.writerow(out)
    return buf.getvalue()
