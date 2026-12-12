"""Paw-depth threshold suggested from the review's own decisions.

The body-position (pose) analysis marks a suspect paw dip when a paw goes deeper than a threshold below the rung line
(5 mm, or 12 px without calibration). Every reviewed ladder event is a labelled example: a confirmed or hand-added
foot fault is a real one, a rejected event is not. For each of them the deepest measured paw depth within
±``WINDOW_S`` of the event is taken from the pose data; the suggested threshold is the one that separates the two
groups best (largest sensitivity + specificity − 1, Youden's J). The person decides whether to use it; the choice is
kept in ``atnezes_kuszob.json`` of the project and read by ``kinematics.depth_thresholds``.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any, Optional

from ...core.fsutil import atomic_write_text
from ...core.project import Project
from ..analysis.inventory import RESULTS_DIR
from . import kinematics, pose, review

WINDOW_S = 0.3
MIN_EACH = 5  # at least this many real and this many rejected events per unit
PAW_CODES = {"PAW", "FOREPAW", "HINDPAW", "SLIP", "DEEP", "KÉZI"}


def _subjects(p: Project) -> list[Path]:
    base = p.folder / RESULTS_DIR
    out = []
    if base.is_dir():
        for test_dir in sorted(x for x in base.iterdir() if x.is_dir()):
            for sess_dir in sorted(x for x in test_dir.iterdir() if x.is_dir()):
                out += sorted(x for x in sess_dir.iterdir() if x.is_dir() and x.name.startswith("Egyed_"))
    return out


def _peak(track: list[tuple[float, Optional[float]]], t: float) -> Optional[float]:
    vals = [d for tt, d in track if d is not None and abs(tt - t) <= WINDOW_S]
    return max(vals) if vals else None


def collect(p: Project) -> dict[str, dict[str, list[float]]]:
    """{unit: {"pos": [peak depths of real faults], "neg": [peak depths of rejected events]}}."""
    data: dict[str, dict[str, list[float]]] = {}
    for f in _subjects(p):
        ev = review.load_events(f)
        if ev["kind"] == "hotpad":
            continue
        dec = review.load_decisions(f)
        if not dec["decisions"] and not dec["added"]:
            continue
        pdata = pose.read_pose(f)
        if not pdata or not pdata.get("frames"):
            continue
        unit, track = kinematics.depth_track(f, pdata, pose.calibration(f))
        bucket = data.setdefault(unit, {"pos": [], "neg": []})
        types = dec.get("types") or {}
        for e in ev["events"]:
            d = dec["decisions"].get(e["id"])
            code = str(types.get(e["id"]) or e.get("code") or "").upper()
            if d not in ("ok", "no") or code not in PAW_CODES:
                continue
            pk = _peak(track, float(e["t"]))
            if pk is not None:
                bucket["pos" if d == "ok" else "neg"].append(pk)
        for a in dec["added"]:
            if str(a.get("code") or "").upper() in PAW_CODES:
                pk = _peak(track, float(a["t"]))
                if pk is not None:
                    bucket["pos"].append(pk)
    return data


def rates(pos: list[float], neg: list[float], thr: float) -> tuple[float, float]:
    """(sensitivity, specificity) of 'depth >= thr' as the rule for a real fault."""
    sens = sum(1 for v in pos if v >= thr) / len(pos) if pos else 0.0
    spec = sum(1 for v in neg if v < thr) / len(neg) if neg else 0.0
    return sens, spec


def best_threshold(pos: list[float], neg: list[float]) -> Optional[float]:
    """The cut between two neighbouring observed depths with the largest Youden J (ties: the lower cut)."""
    vals = sorted(set(pos) | set(neg))
    if not pos or not neg or len(vals) < 2:
        return None
    cands = [(a + b) / 2.0 for a, b in zip(vals, vals[1:], strict=False)]
    best, best_j = None, -2.0
    for c in cands:
        se, sp = rates(pos, neg, c)
        j = se + sp - 1.0
        if j > best_j + 1e-12:
            best, best_j = c, j
    return best


def current(p: Project) -> dict[str, Any]:
    try:
        return json.loads((p.folder / kinematics.THRESHOLD_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def suggest(p: Project) -> dict[str, Any]:
    cur = current(p)
    out: dict[str, Any] = {"units": {}, "current": cur, "min_each": MIN_EACH}
    for unit, d in collect(p).items():
        pos, neg = d["pos"], d["neg"]
        in_use = float(cur.get(f"depth_{unit}") or kinematics.DEFAULT_DEPTH[unit][0])
        row: dict[str, Any] = {"real": len(pos), "rejected": len(neg), "in_use": in_use,
                               "default": kinematics.DEFAULT_DEPTH[unit][0]}
        se, sp = rates(pos, neg, in_use)
        row["in_use_rates"] = {"sensitivity": round(se, 3), "specificity": round(sp, 3)}
        if len(pos) >= MIN_EACH and len(neg) >= MIN_EACH:
            thr = best_threshold(pos, neg)
            if thr is not None:
                thr = round(thr, 1)
                se, sp = rates(pos, neg, thr)
                row["suggested"] = thr
                row["suggested_rates"] = {"sensitivity": round(se, 3), "specificity": round(sp, 3)}
        out["units"][unit] = row
    return out


def apply(p: Project, depth_mm: Optional[float], depth_px: Optional[float], who: str = "") -> dict[str, Any]:
    """Set (a positive number) or clear (None) the project's thresholds."""
    data = current(p)
    for key, v in (("depth_mm", depth_mm), ("depth_px", depth_px)):
        if v is None:
            data.pop(key, None)
        elif not 0 < float(v) < 200:
            raise ValueError("a küszöb 0 és 200 közötti szám legyen")
        else:
            data[key] = round(float(v), 2)
    data["updated"] = dt.datetime.now().isoformat(timespec="seconds")
    if who:
        data["who"] = who[:80]
    f = p.folder / kinematics.THRESHOLD_FILE
    if not any(k in data for k in ("depth_mm", "depth_px")):
        f.unlink(missing_ok=True)
        return {}
    atomic_write_text(f, json.dumps(data, ensure_ascii=False, indent=2))
    return data
