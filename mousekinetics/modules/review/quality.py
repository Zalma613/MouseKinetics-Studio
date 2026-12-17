"""A data-quality score (0–100) with its reasons, to review the recordings with the poorest input first.

It is NOT the detector's reliability: nothing links it to the real error rate (that is what the validation report
measures). It only counts how good the input of the detection was, and shows no number when the body position has
not been computed, because without it most of what the score looks at is unknown.

The score starts at 100 and loses points for what makes the automatic events less reliable:

- ladder without a marker calibration (the gates and the scale are estimated): −15; with one, its error above 1 mm
  costs up to −20 (the held-out check error is used when it is known);
- body position (pose): the share of the run frames where the mouse was not found costs up to −40, and the share of
  paw points that were only interpolated across a gap costs up to −30;
- no body position computed yet: no score at all (``None``), the reasons say what is missing.

It only reads files the analysis and the review already wrote, and keeps the result until one of them changes.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from . import pose, review

LADDER_PAWS = (3, 6)  # fore and hind paw in the ladder pose schema
INTERP_CONF = 0.24  # pose_track's confidence for a bridged (estimated) point
_CACHE: dict[str, tuple[tuple, dict[str, Any]]] = {}


def _mtimes(folder: Path) -> tuple:
    out = []
    for f in sorted(folder.iterdir()) if folder.is_dir() else []:
        if f.is_file() and f.suffix in (".csv", ".json"):
            st = f.stat()
            out.append((f.name, st.st_mtime_ns, st.st_size))
    return tuple(out)


def _calibration_error(folder: Path) -> tuple[bool, Optional[float]]:
    """(calibrated, error in mm or None) for a ladder recording."""
    c = review._one(folder, "_kalibracio.json")
    if c:
        try:
            d = json.loads(c.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return True, None
        fit = d.get("fit") or {}
        for v in (d.get("check_rms_mm"), fit.get("check_rms_mm"), d.get("rms_mm"), fit.get("rms_mm")):
            if isinstance(v, (int, float)):
                return True, float(v)
        return True, None
    if review._one(folder, "_ladder_registration.json") or (folder / pose.MM_FILE).is_file():
        return True, None  # moving camera: the ladder is registered from its rails
    return False, None


def _in_runs(t: float, runs: list[dict[str, Any]]) -> bool:
    return any(float(r["start"]) <= t <= float(r["end"]) for r in runs)


def _num(v: float) -> str:
    return f"{v:.0f}"


def compute(folder: Path) -> dict[str, Any]:
    ev = review.load_events(folder)
    kind = ev["kind"]
    score = 100.0
    reasons: list[str] = []
    if kind != "hotpad":
        calibrated, err = _calibration_error(folder)
        if not calibrated:
            score -= 15
            reasons.append("nincs markeres kalibráció (becsült kapuk és lépték)")
        elif err is not None and err > 1.0:
            loss = min(20.0, (err - 1.0) * 10.0)
            score -= loss
            reasons.append(f"kalibrációs hiba {err:.1f} mm".replace(".", ","))
    pdata = pose.read_pose(folder)
    frames = (pdata or {}).get("frames") or []
    if not frames:
        reasons.append("még nincs testhelyzet-számítás")
    else:
        runs = ev.get("runs") or []
        sel = [f for f in frames if _in_runs(float(f[0]), runs)] if runs else frames
        sel = sel or frames
        n_pts = (len(sel[0]) - 1) // 3
        found = sum(1 for f in sel if any(f[1 + 3 * k] is not None for k in range(n_pts)))
        miss = 1.0 - found / len(sel)
        if miss > 0.02:
            score -= min(40.0, miss * 40.0 / 0.5)  # half of the frames missing = −40
            reasons.append(f"az egér a futás képkockáinak {_num(miss * 100)} %-án nem található")
        if kind != "hotpad":
            paws = [f[3 + 3 * k] for f in sel for k in LADDER_PAWS if 3 + 3 * k < len(f) and f[1 + 3 * k] is not None]
            if paws:
                interp = sum(1 for c in paws if c is not None and abs(float(c) - INTERP_CONF) < 0.005) / len(paws)
                if interp > 0.05:
                    score -= min(30.0, interp * 30.0 / 0.4)  # 40 % interpolated = −30
                    reasons.append(f"a mancspontok {_num(interp * 100)} %-a csak kitöltött (becsült)")
    score = max(0.0, min(100.0, score))
    if not frames:
        # without the body position most of the score would be a guess: show no number
        return {"score": None, "reasons": reasons, "pose": False}
    return {"score": int(round(score)), "reasons": reasons, "pose": True}


def subject_quality(folder: Path) -> dict[str, Any]:
    """``compute`` with a cache that is dropped when a file of the result folder changes."""
    key = str(folder)
    stamp = _mtimes(folder)
    hit = _CACHE.get(key)
    if hit and hit[0] == stamp:
        return hit[1]
    try:
        res = compute(folder)
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        res = {"score": None, "reasons": ["nem számolható"], "pose": False}
    _CACHE[key] = (stamp, res)
    return res
