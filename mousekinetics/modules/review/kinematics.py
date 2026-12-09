"""Paw-depth analysis, suspect slip detection, and biomechanical kinematics from pose tracks.

Works uniformly across:
- static-camera ladder (9 points, optional homography ``H_img_to_mm`` in ``*_kalibracio.json``)
- moving-camera ladder (9 points, optional per-frame ``frame_mm`` in ``testhelyzet_mm.json``)
- hotpad top-view (8 points, pixel-based posture & turning kinematics)
"""

from __future__ import annotations

import csv
import math
import os
from pathlib import Path
from typing import Any, Optional

LADDER_POSE_METRICS: list[tuple[str, str, str, str]] = [
    ("Gerinc_Szog_fok", "Spine arch angle", "°", "none"),
    ("Orr_Lehajlas_pct", "Nose-down posture", "%", "none"),
    ("Max_Mancs_Melyseg_mm", "Maximum paw depth", "mm", "log1p"),
    ("Lepeshossz_mm", "Mean stride length", "mm", "none"),
    ("Lepesfrekvencia_Hz", "Step cadence", "Hz", "none"),
    ("Poz_Sebesseg_cm_mp", "Pose-based mean speed", "cm/s", "none"),
]

HOTPAD_POSE_METRICS: list[tuple[str, str, str, str]] = [
    ("Hotpad_TestHossz_px", "Hot plate: mean body length", "px", "none"),
    ("Hotpad_Osszehuzodas_pct", "Hot plate: body contraction", "%", "none"),
    ("Hotpad_Fordulasi_Seb_fok_mp", "Hot plate: turning rate", "°/s", "log1p"),
    ("Hotpad_Gerinc_Gorbulet_fok", "Hot plate: spine curvature", "°", "none"),
]


def project_point(
    x: float,
    y: float,
    frame_rel_idx: int,
    cal: Optional[dict[str, Any]],
    frame_w: int = 0,
) -> Optional[tuple[float, float]]:
    """Projects a pixel point (x, y) into physical ladder mm coordinates (x_mm, y_mm), or None."""
    if not cal:
        return None
    H = cal.get("H_img_to_mm")
    if H is not None:
        w = float(H[2][0]) * x + float(H[2][1]) * y + float(H[2][2])
        if abs(w) < 1e-9:
            return None
        return (
            (float(H[0][0]) * x + float(H[0][1]) * y + float(H[0][2])) / w,
            (float(H[1][0]) * x + float(H[1][1]) * y + float(H[1][2])) / w,
        )
    fmm = cal.get("frame_mm")
    if fmm is not None and 0 <= frame_rel_idx < len(fmm):
        entry = fmm[frame_rel_idx]
        if entry and len(entry) >= 4:
            x_center_mm, x_scale, rail_y_px, px_per_mm = (float(v) for v in entry[:4])
            w_eff = float(cal.get("width") or frame_w or 1440)
            xm = (x - 0.5 * w_eff) * x_scale + x_center_mm
            ym = (y - rail_y_px) / max(0.1, px_per_mm)
            return (xm, ym)
    return None


def nearest_rung(rungs: list[dict[str, Any]], x_mm: float) -> tuple[Optional[int], Optional[float]]:
    if not rungs:
        return None, None
    best = min(rungs, key=lambda r: abs(float(r["x_mm"]) - x_mm))
    return int(best["id"]), round(x_mm - float(best["x_mm"]), 1)


def _baseline_rung_y_px(folder: Path, frames: list[list[Any]]) -> float:
    rep = folder.parent / "_kalibracio" / "kalibracio.csv"
    stem = folder.name[len("Egyed_"):-len("_eredmenyek")] if folder.name.startswith("Egyed_") else folder.name
    try:
        with rep.open(encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh, delimiter=";"):
                if os.path.splitext(r.get("Video", ""))[0] == stem:
                    ry = float(r.get("ROI_y") or 0)
                    rh = float(r.get("ROI_h") or 0)
                    fp = float(r.get("Hibavonal_pct") or 72)
                    if rh > 0:
                        return ry + rh * (max(10.0, fp - 4.0) / 100.0)
    except (OSError, ValueError):
        pass
    paw_ys: list[float] = []
    for f in frames:
        for k in (3, 6):
            y = f[2 + 3 * k]
            if y is not None:
                paw_ys.append(float(y))
    if not paw_ys:
        return 0.0
    paw_ys.sort()
    return paw_ys[max(0, int(0.35 * (len(paw_ys) - 1)))]


def _pt(f: list[Any], k: int) -> Optional[tuple[float, float]]:
    base = 1 + 3 * k
    if base + 1 >= len(f):
        return None
    x, y = f[base], f[base + 1]
    if x is None or y is None:
        return None
    return (float(x), float(y))


def _angle_deg(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> Optional[float]:
    """Angle ABC in degrees (at vertex b)."""
    v1x, v1y = a[0] - b[0], a[1] - b[1]
    v2x, v2y = c[0] - b[0], c[1] - b[1]
    n1 = math.hypot(v1x, v1y)
    n2 = math.hypot(v2x, v2y)
    if n1 < 1e-6 or n2 < 1e-6:
        return None
    cos_v = max(-1.0, min(1.0, (v1x * v2x + v1y * v2y) / (n1 * n2)))
    return math.degrees(math.acos(cos_v))


def _run_of_time(t: float, runs: list[dict[str, Any]]) -> int:
    for r in runs:
        if float(r["start"]) - 0.35 <= t <= float(r["end"]) + 0.35:
            return int(r["run"])
    return 0


def analyze_ladder_pose(
    folder: Path,
    pose_data: dict[str, Any],
    cal: Optional[dict[str, Any]],
    events_data: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Computes paw-depth curve relative to rungs and detects suspect paw-dip episodes."""
    frames = pose_data.get("frames") or []
    if not frames:
        return {"unit": "px", "threshold": 12.0, "series": [], "suspects": []}
    has_mm = bool(cal and (cal.get("H_img_to_mm") or cal.get("frame_mm")))
    unit = "mm" if has_mm else "px"
    thresh = 5.0 if has_mm else 12.0
    deep_thresh = 9.0 if has_mm else 22.0
    base_y = 0.0 if has_mm else _baseline_rung_y_px(folder, frames)
    fw = int(pose_data.get("width") or 0)
    rungs = (cal or {}).get("rungs") or []

    depths: list[tuple[float, Optional[float], Optional[float], Optional[float], Optional[float]]] = []
    # (t, fore_d, hind_d, fore_x_mm, hind_x_mm)
    for idx, f in enumerate(frames):
        t = float(f[0])
        fd = hd = fxm = hxm = None
        fp = _pt(f, 3)
        hp = _pt(f, 6)
        if fp is not None:
            if has_mm:
                pr = project_point(fp[0], fp[1], idx, cal, fw)
                if pr is not None:
                    fxm, fd = pr[0], pr[1]
            else:
                fd = fp[1] - base_y
        if hp is not None:
            if has_mm:
                pr = project_point(hp[0], hp[1], idx, cal, fw)
                if pr is not None:
                    hxm, hd = pr[0], pr[1]
            else:
                hd = hp[1] - base_y
        depths.append((t, fd, hd, fxm, hxm))

    # Extract peak episodes per limb (FOREPAW=idx 1/3, HINDPAW=idx 2/4)
    runs = (events_data or {}).get("runs") or []
    events = (events_data or {}).get("events") or []
    suspects: list[dict[str, Any]] = []
    for code, label, d_col, x_col in (
        ("FOREPAW", "Mellső mancs", 1, 3),
        ("HINDPAW", "Hátsó mancs", 2, 4),
    ):
        ep: list[tuple[int, float, float, Optional[float]]] = []
        for idx, row in enumerate(depths):
            d_val = row[d_col]
            if d_val is not None and d_val >= thresh:
                ep.append((idx, row[0], float(d_val), row[x_col]))
            else:
                if ep and (len(ep) >= 2 or max(x[2] for x in ep) >= deep_thresh):
                    peak = max(ep, key=lambda x: x[2])
                    t_pk, d_pk, xm_pk = peak[1], peak[2], peak[3]
                    if not suspects or all(not (s["code"] == code and abs(s["t"] - t_pk) < 0.45) for s in suspects):
                        matched = any(abs(float(e["t"]) - t_pk) <= 0.65 for e in events)
                        rid, _ = nearest_rung(rungs, xm_pk) if xm_pk is not None else (None, None)
                        suspects.append({
                            "t": round(t_pk, 3),
                            "frame": int(pose_data.get("first_frame", 0)) + peak[0],
                            "code": code,
                            "label": label,
                            "depth": round(d_pk, 1),
                            "unit": unit,
                            "run": _run_of_time(t_pk, runs),
                            "x_mm": round(xm_pk, 1) if xm_pk is not None else None,
                            "rung": rid,
                            "matched": matched,
                        })
                ep = []
        if ep and (len(ep) >= 2 or max(x[2] for x in ep) >= deep_thresh):
            peak = max(ep, key=lambda x: x[2])
            t_pk, d_pk, xm_pk = peak[1], peak[2], peak[3]
            if not suspects or all(not (s["code"] == code and abs(s["t"] - t_pk) < 0.45) for s in suspects):
                matched = any(abs(float(e["t"]) - t_pk) <= 0.65 for e in events)
                rid, _ = nearest_rung(rungs, xm_pk) if xm_pk is not None else (None, None)
                suspects.append({
                    "t": round(t_pk, 3),
                    "frame": int(pose_data.get("first_frame", 0)) + peak[0],
                    "code": code,
                    "label": label,
                    "depth": round(d_pk, 1),
                    "unit": unit,
                    "run": _run_of_time(t_pk, runs),
                    "x_mm": round(xm_pk, 1) if xm_pk is not None else None,
                    "rung": rid,
                    "matched": matched,
                })

    suspects.sort(key=lambda s: s["t"])

    # Downsample curve cleanly while preserving threshold peaks
    n = len(depths)
    if n <= 1200:
        keep_idx = list(range(n))
    else:
        step = max(1, n // 1200)
        keep_set = set(range(0, n, step))
        for i, row in enumerate(depths):
            if (row[1] is not None and row[1] >= thresh) or (row[2] is not None and row[2] >= thresh):
                keep_set.add(i)
        keep_idx = sorted(keep_set)

    series = [
        [
            round(depths[i][0], 3),
            round(depths[i][1], 2) if depths[i][1] is not None else None,
            round(depths[i][2], 2) if depths[i][2] is not None else None,
        ]
        for i in keep_idx
    ]
    return {"unit": unit, "threshold": thresh, "series": series, "suspects": suspects}


def _ladder_run_metrics(
    frames: list[list[Any]],
    indices: list[int],
    cal: Optional[dict[str, Any]],
    fw: int,
    base_y: float,
    has_mm: bool,
) -> dict[str, Optional[float]]:
    spine_angles: list[float] = []
    nose_down = 0
    nose_total = 0
    max_depth: Optional[float] = None
    spine_mm_track: list[tuple[float, float]] = []
    paw_x_tracks: dict[int, list[tuple[float, float]]] = {3: [], 6: []}

    for i in indices:
        f = frames[i]
        t = float(f[0])
        sh = _pt(f, 2)
        sp = _pt(f, 4)
        hp = _pt(f, 5)
        nose = _pt(f, 0)
        if sh and sp and hp:
            ang = _angle_deg(sh, sp, hp)
            if ang is not None:
                spine_angles.append(ang)
        if nose and sh and hp:
            body_span = math.hypot(sh[0] - hp[0], sh[1] - hp[1])
            if body_span >= 8.0:
                nose_total += 1
                if nose[1] > sh[1] + 0.15 * body_span:
                    nose_down += 1

        if has_mm:
            if sp:
                pr = project_point(sp[0], sp[1], i, cal, fw)
                if pr is not None:
                    spine_mm_track.append((t, pr[0]))
            for k in (3, 6):
                pt = _pt(f, k)
                if pt:
                    pr = project_point(pt[0], pt[1], i, cal, fw)
                    if pr is not None:
                        paw_x_tracks[k].append((t, pr[0]))
                        max_depth = pr[1] if max_depth is None else max(max_depth, pr[1])

    strides: list[float] = []
    total_steps = 0
    step_dur = 0.0
    for k in (3, 6):
        tr = paw_x_tracks[k]
        if len(tr) < 4:
            continue
        dt_span = tr[-1][0] - tr[0][0]
        if dt_span > 0.2:
            step_dur = max(step_dur, dt_span)
        # Identify stance anchors (low frame-to-frame displacement < 2.2 mm)
        stances: list[float] = []
        cur_cluster: list[float] = []
        for j in range(1, len(tr)):
            dx = abs(tr[j][1] - tr[j - 1][1])
            dt = tr[j][0] - tr[j - 1][0]
            if dt <= 0.15 and dx <= 2.2:
                cur_cluster.append(tr[j][1])
            else:
                if len(cur_cluster) >= 2:
                    stances.append(sum(cur_cluster) / len(cur_cluster))
                cur_cluster = []
        if len(cur_cluster) >= 2:
            stances.append(sum(cur_cluster) / len(cur_cluster))
        for j in range(1, len(stances)):
            st = abs(stances[j] - stances[j - 1])
            if 12.0 <= st <= 110.0:
                strides.append(st)
                total_steps += 1

    speed_cm_s: Optional[float] = None
    if len(spine_mm_track) >= 2:
        dt_s = spine_mm_track[-1][0] - spine_mm_track[0][0]
        if dt_s >= 0.25:
            dist_mm = sum(abs(spine_mm_track[j][1] - spine_mm_track[j - 1][1]) for j in range(1, len(spine_mm_track)))
            speed_cm_s = round((dist_mm / 10.0) / dt_s, 2)

    strides.sort()
    stride_med = round(strides[len(strides) // 2], 1) if strides else None
    cadence = round((total_steps / 2.0) / step_dur, 2) if total_steps > 0 and step_dur >= 0.5 else None

    return {
        "Gerinc_Szog_fok": round(sum(spine_angles) / len(spine_angles), 1) if spine_angles else None,
        "Orr_Lehajlas_pct": round(100.0 * nose_down / nose_total, 1) if nose_total > 0 else None,
        "Max_Mancs_Melyseg_mm": round(max(0.0, max_depth), 1) if max_depth is not None else None,
        "Lepeshossz_mm": stride_med,
        "Lepesfrekvencia_Hz": cadence,
        "Poz_Sebesseg_cm_mp": speed_cm_s,
    }


def _hotpad_metrics(frames: list[list[Any]]) -> dict[str, Optional[float]]:
    lengths: list[float] = []
    curvatures: list[float] = []
    orientations: list[tuple[float, float]] = []  # (t, angle_rad)

    for f in frames:
        t = float(f[0])
        nose = _pt(f, 0)
        neck = _pt(f, 3)
        mid = _pt(f, 4)
        tail = _pt(f, 7)
        if nose and tail:
            lengths.append(math.hypot(nose[0] - tail[0], nose[1] - tail[1]))
        if neck and mid and tail:
            ang = _angle_deg(neck, mid, tail)
            if ang is not None:
                curvatures.append(max(0.0, 180.0 - ang))
        if neck and tail:
            dx, dy = neck[0] - tail[0], neck[1] - tail[1]
            if math.hypot(dx, dy) >= 8.0:
                orientations.append((t, math.atan2(dy, dx)))

    if not lengths:
        return {k: None for k, _, _, _ in HOTPAD_POSE_METRICS}

    s_len = sorted(lengths)
    med_len = s_len[len(s_len) // 2]
    contracted = sum(1 for v in lengths if v < 0.72 * med_len)

    turn_rates: list[float] = []
    for j in range(1, len(orientations)):
        dt = orientations[j][0] - orientations[j - 1][0]
        if 0.005 <= dt <= 0.25:
            da = abs(orientations[j][1] - orientations[j - 1][1])
            if da > math.pi:
                da = 2.0 * math.pi - da
            turn_rates.append(math.degrees(da) / dt)
    turn_rates.sort()

    return {
        "Hotpad_TestHossz_px": round(med_len, 1),
        "Hotpad_Osszehuzodas_pct": round(100.0 * contracted / len(lengths), 1),
        "Hotpad_Fordulasi_Seb_fok_mp": round(turn_rates[len(turn_rates) // 2], 1) if turn_rates else None,
        "Hotpad_Gerinc_Gorbulet_fok": round(sum(curvatures) / len(curvatures), 1) if curvatures else None,
    }


def summarize_subject(
    folder: Path,
    pose_data: dict[str, Any],
    cal: Optional[dict[str, Any]] = None,
    events_data: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Computes UI analysis (depth series + suspects) and biomechanical summary metrics."""
    frames = pose_data.get("frames") or []
    mode = pose_data.get("mode") or "static"
    if mode == "hotpad":
        overall = _hotpad_metrics(frames)
        return {"mode": "hotpad", "unit": "px", "series": [], "suspects": [], "overall": overall, "by_run": {}}

    has_mm = bool(cal and (cal.get("H_img_to_mm") or cal.get("frame_mm")))
    fw = int(pose_data.get("width") or 0)
    base_y = 0.0 if has_mm else _baseline_rung_y_px(folder, frames)
    runs = (events_data or {}).get("runs") or []

    all_idxs = list(range(len(frames)))
    by_run: dict[int, dict[str, Optional[float]]] = {}
    run_idx_union: list[int] = []
    for r in runs:
        rn = int(r["run"])
        r_idxs = [i for i, f in enumerate(frames) if float(r["start"]) - 0.1 <= float(f[0]) <= float(r["end"]) + 0.1]
        if r_idxs:
            by_run[rn] = _ladder_run_metrics(frames, r_idxs, cal, fw, base_y, has_mm)
            run_idx_union.extend(r_idxs)

    overall_idxs = sorted(set(run_idx_union)) if run_idx_union else all_idxs
    overall = _ladder_run_metrics(frames, overall_idxs, cal, fw, base_y, has_mm)
    depth_info = analyze_ladder_pose(folder, pose_data, cal, events_data)
    return {
        "mode": mode,
        "unit": depth_info["unit"],
        "threshold": depth_info["threshold"],
        "series": depth_info["series"],
        "suspects": depth_info["suspects"],
        "overall": overall,
        "by_run": by_run,
    }
