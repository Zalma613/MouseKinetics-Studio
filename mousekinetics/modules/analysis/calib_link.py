"""Which marker calibration applies to a ladder video, for the analysis.

For every video, in this order:

1. its own markers: a few frames of the video itself are fitted (the camera may have been bumped between animals,
   and then only the video's own markers are right). The markers are also followed through the whole recording: if
   the camera moved during it, every still piece gets its own homography (``segments``, camera-motion compensation);
2. a calibration saved on the Kalibráció page for the same measuring session (by the ID card seen in the
   calibration video), then any saved one, newest first; only when the frame size is the same and the saved fit
   showed no camera movement.

The result holds both homographies, the gate positions of the ladder model and the scale, all in plain lists so that
the engine-side script can read it without the studio.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Optional

import numpy as np

from ...core.project import Project
from ..calib import calibrate as calib

MAX_RMS_MM = 1.5
PROBE_FRACTIONS = (0.03, 0.2, 0.5, 0.8)


def gates_mm(model: dict[str, Any]) -> tuple[float, float]:
    meta = model.get("metadata", {})
    rungs = [float(r["x_mm"]) for r in model.get("rungs", [])]
    start = float(meta.get("start_gate_x_mm", min(rungs) if rungs else 0.0))
    end = float(meta.get("end_gate_x_mm", meta.get("length_mm", max(rungs) if rungs else 530.0)))
    return start, end


def own_fit(path: Path, setup: calib.LadderSetup) -> Optional[calib.Fit]:
    """Best marker fit on a few frames of the video (None if the markers are not seen well enough)."""
    try:
        info = calib.video_info(path)
    except ValueError:
        return None
    dur = info["duration_s"] or 0.0
    best: Optional[calib.Fit] = None
    for f in PROBE_FRACTIONS:
        try:
            frames, _ = calib.read_frames(path, dur * f, count=7)
        except ValueError:
            continue
        fit = calib.fit_frames(frames, setup)
        if fit.ok and fit.rms_mm <= MAX_RMS_MM and (best is None or (len(fit.used_ids), -fit.rms_mm) > (len(best.used_ids), -best.rms_mm)):
            best = fit
    return best


def saved_calibrations(folder: Path) -> list[dict[str, Any]]:
    out = []
    if not folder.is_dir():
        return out
    for f in folder.glob("*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        fit = d.get("fit") or {}
        if not fit.get("ok") or not fit.get("H_img_to_mm") or (d.get("drift") or {}).get("moved"):
            continue
        d["_file"] = f.name
        out.append(d)
    out.sort(key=lambda d: d.get("created") or "", reverse=True)
    return out


def _entry(H_img_to_mm: Any, H_mm_to_img: Any, model: dict[str, Any], source: str, rms: float, px_per_mm: float,
           check: Optional[float] = None, lens: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    start, end = gates_mm(model)
    ok_check = check is not None and not math.isnan(float(check))
    return {"source": source, "rms_mm": None if rms is None or math.isnan(rms) else round(float(rms), 2),
            "check_rms_mm": round(float(check), 2) if ok_check else None,
            "px_per_mm": None if px_per_mm is None or math.isnan(px_per_mm) else round(float(px_per_mm), 3),
            "H_img_to_mm": np.asarray(H_img_to_mm, float).tolist(), "H_mm_to_img": np.asarray(H_mm_to_img, float).tolist(),
            "start_gate_mm": start, "end_gate_mm": end,
            # with a lens profile the homographies work on straightened pixels (see calib/lens.py)
            "lens": lens}


def resolve(p: Project, setup: calib.LadderSetup, session: str, videos: dict[str, Path],
            calib_dir: Path, log=lambda _m: None) -> dict[str, Any]:
    """``videos``: staged name -> path. Returns staged name -> calibration, plus ``_rungs`` (the ladder model's rungs)."""
    model = setup.model
    saved = saved_calibrations(calib_dir)
    same_session = [d for d in saved if ((d.get("id_card") or {}).get("time") or "").lower() == session.lower()]
    out: dict[str, Any] = {}
    for name, path in videos.items():
        fit = own_fit(path, setup)
        if fit is not None:
            out[name] = _entry(fit.H_img_to_mm, fit.H_mm_to_img, model, "a videó saját markerei", fit.rms_mm, fit.px_per_mm,
                               fit.check_rms_mm, fit.lens)
            log(f"📐 {name}: saját markerek ({len(fit.used_ids)} db, illesztési hiba {fit.rms_mm:.2f} mm)")
            segs = calib.fit_segments(path, setup)
            if segs:
                out[name]["segments"] = segs
                when = ", ".join(f"{s['t0']:.1f} s" for s in segs[1:]).replace(".", ",")
                log(f"📐 {name}: a kamera elmozdult ({when}); a felvétel {len(segs)} szakaszát külön átváltással számolom")
            continue
        try:
            info = calib.video_info(path)
        except ValueError:
            continue
        size = (info["width"], info["height"])
        for d in same_session + [d for d in saved if d not in same_session]:
            v = d.get("video") or {}
            if (v.get("width"), v.get("height")) != size:
                continue
            f = d["fit"]
            out[name] = _entry(f["H_img_to_mm"], f["H_mm_to_img"], model, f"mentett kalibráció: {d['_file']}",
                               f.get("rms_mm") or math.nan, f.get("px_per_mm") or math.nan, f.get("check_rms_mm"),
                               f.get("lens"))
            log(f"📐 {name}: a videóban nem látszanak jól a markerek; a mentett kalibrációt használom ({d['_file']})")
            break
        else:
            log(f"⚠️ {name}: nincs kalibráció (nem látszanak a markerek, és nincs mentett); becsült kapukkal megy")
    if out:
        out["_rungs"] = [{"id": int(r.get("id", i + 1)), "x_mm": float(r["x_mm"])} for i, r in enumerate(model.get("rungs", []))]
    return out
