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

import numpy as np

# Time base. The thresholds below were set on 60 fps recordings. Tracks are compared on a 60 Hz time grid and
# durations are given in seconds, so a 30, 60 or 120 fps recording of the same movement gives the same numbers.
REF_HZ = 60.0
MIN_DIP_S = 0.03  # a paw below the threshold for at least this long (2 frames at 60 fps) is a suspect dip
STANCE_STEP_MM = 2.2  # paw moves at most this much in 1/REF_HZ s = it stands on a rung
TRACK_GAP_S = 0.15  # a longer gap in a paw track starts a new segment

# Confidence ``pose_track`` writes for a point bridged linearly across a short gap: estimated, not measured.
# Such points are drawn on the curve, but cannot start a suspect dip, set the maximum depth or mark a stance.
INTERP_CONF = 0.24

LADDER_POSE_METRICS: list[tuple[str, str, str, str]] = [
    ("Gerinc_Szog_fok", "Spine arch angle", "°", "none"),
    ("Orr_Lehajlas_pct", "Nose-down posture", "%", "none"),
    ("Max_Mancs_Melyseg_mm", "Maximum paw depth", "mm", "log1p"),
    ("Lepeshossz_mm", "Mean stride length", "mm", "none"),
    ("Lepesfrekvencia_Hz", "Step cadence", "Hz", "none"),
    ("Poz_Sebesseg_cm_mp", "Pose-based mean speed", "cm/s", "none"),
    ("Lepesek_Db", "Steps counted", "", "none"),
    ("Hibas_Lepes_Db", "Faulty steps", "", "none"),
    ("Lepeshez_Nem_Rendelt_Hiba_Db", "Faults that fit no step (counted as faulty steps)", "", "none"),
    ("Hibaarany_pct", "Fault rate (faulty steps)", "%", "none"),
    ("Lepes_Pont_Atlag", "Mean step score (Metz-Whishaw style, 6 = correct)", "", "none"),
    ("Lepes_Pont_Helyes_pct", "Correctly placed steps", "%", "none"),
    ("Lepes_Fok_Szabaly_pct", "Steps counted by the rung rule (the rest by the mm limit)", "%", "none"),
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
    t: Optional[float] = None,
) -> Optional[tuple[float, float]]:
    """Projects a pixel point (x, y) into physical ladder mm coordinates (x_mm, y_mm), or None. ``t`` (video time)
    picks the homography of the camera-motion piece when the calibration has several."""
    if not cal:
        return None
    H = cal.get("H_img_to_mm")
    segs = cal.get("segments") or []
    if H is not None and segs and t is not None:
        for s in segs:
            if float(s["t0"]) <= t:
                H = s["H_img_to_mm"]
    if H is not None and cal.get("lens"):
        from ..calib import lens as lens_mod  # noqa: PLC0415

        x, y = (float(v) for v in lens_mod.undistort_px([[x, y]], cal["lens"])[0])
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


def _pt(f: list[Any], k: int, measured_only: bool = False) -> Optional[tuple[float, float]]:
    base = 1 + 3 * k
    if base + 1 >= len(f):
        return None
    x, y = f[base], f[base + 1]
    if x is None or y is None:
        return None
    if measured_only and _estimated(f, k):
        return None
    return (float(x), float(y))


def _estimated(f: list[Any], k: int) -> bool:
    """True for a point that was interpolated across a gap (not seen in that frame); hand-set points (-1) count as seen."""
    base = 1 + 3 * k
    if base + 2 >= len(f) or f[base + 2] is None:
        return False
    return abs(float(f[base + 2]) - INTERP_CONF) < 0.005


def _frame_dt(pose_data: dict[str, Any], frames: list[list[Any]]) -> float:
    fps = float(pose_data.get("fps") or 0.0)
    if fps > 0:
        return 1.0 / fps
    dts = sorted(float(b[0]) - float(a[0]) for a, b in zip(frames, frames[1:], strict=False) if float(b[0]) > float(a[0]))
    return dts[len(dts) // 2] if dts else 1.0 / REF_HZ


def _resample(track: list[tuple[float, float]], hz: float = REF_HZ, max_gap: float = TRACK_GAP_S,
              unwrap: bool = False) -> list[list[tuple[float, float]]]:
    """``[(t, v)]`` -> segments sampled every ``1/hz`` s (linear interpolation); a gap > ``max_gap`` starts a new one.

    ``unwrap``: ``v`` is an angle in radians, unwrapped before the interpolation.
    """
    if not track:
        return []
    segs: list[list[tuple[float, float]]] = [[track[0]]]
    for a, b in zip(track, track[1:], strict=False):
        if b[0] - a[0] > max_gap or b[0] <= a[0]:
            if b[0] > a[0]:
                segs.append([b])
            continue
        segs[-1].append(b)
    out = []
    for seg in segs:
        ts = np.array([p[0] for p in seg], dtype=np.float64)
        vs = np.array([p[1] for p in seg], dtype=np.float64)
        if unwrap:
            vs = np.unwrap(vs)
        if len(seg) < 2:
            out.append([(float(ts[0]), float(vs[0]))])
            continue
        grid = ts[0] + np.arange(int(math.floor((ts[-1] - ts[0]) * hz + 1e-9)) + 1) / hz
        out.append([(float(t), float(v)) for t, v in zip(grid, np.interp(grid, ts, vs), strict=True)])
    return out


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


DEFAULT_DEPTH = {"mm": (5.0, 9.0), "px": (12.0, 22.0)}  # (suspect dip, deep dip) below the rung line
THRESHOLD_FILE = "atnezes_kuszob.json"  # project-level threshold chosen from the review's decisions


def project_root_of(folder: Path) -> Optional[Path]:
    """``<project>/eredmenyek/<test>/<session>/Egyed_…`` -> ``<project>``."""
    try:
        root = folder.parents[3]
    except IndexError:
        return None
    return root if (root / "mousekinetics_project.json").is_file() else None


def depth_thresholds(folder: Path, unit: str) -> tuple[float, float]:
    """(suspect, deep) paw-depth thresholds: the project's own if one was set, else the defaults."""
    base, deep = DEFAULT_DEPTH[unit]
    root = project_root_of(folder)
    if root is not None:
        try:
            import json  # noqa: PLC0415

            v = json.loads((root / THRESHOLD_FILE).read_text(encoding="utf-8")).get(f"depth_{unit}")
            if isinstance(v, (int, float)) and v > 0:
                return float(v), float(v) * deep / base  # the deep threshold keeps its ratio
        except (OSError, ValueError, AttributeError):
            pass
    return base, deep


def depth_track(folder: Path, pose_data: dict[str, Any], cal: Optional[dict[str, Any]]) -> tuple[str, list[tuple[float, Optional[float]]]]:
    """(unit, [(t, deepest measured paw depth in that frame or None)]): the paw depth below the rung line, frame by frame,
    from measured (not interpolated) fore and hind paw points only."""
    frames = pose_data.get("frames") or []
    has_mm = bool(cal and (cal.get("H_img_to_mm") or cal.get("frame_mm")))
    unit = "mm" if has_mm else "px"
    base_y = 0.0 if has_mm else _baseline_rung_y_px(folder, frames)
    fw = int(pose_data.get("width") or 0)
    out: list[tuple[float, Optional[float]]] = []
    for idx, f in enumerate(frames):
        best: Optional[float] = None
        for k in (3, 6):
            pt = _pt(f, k, measured_only=True)
            if pt is None:
                continue
            if has_mm:
                pr = project_point(pt[0], pt[1], idx, cal, fw, float(f[0]))
                d = pr[1] if pr is not None else None
            else:
                d = pt[1] - base_y
            if d is not None and (best is None or d > best):
                best = d
        out.append((float(f[0]), best))
    return unit, out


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
    thresh, deep_thresh = depth_thresholds(folder, unit)
    base_y = 0.0 if has_mm else _baseline_rung_y_px(folder, frames)
    fw = int(pose_data.get("width") or 0)
    rungs = (cal or {}).get("rungs") or []

    depths: list[tuple[float, Optional[float], Optional[float], Optional[float], Optional[float]]] = []
    # (t, fore_d, hind_d, fore_x_mm, hind_x_mm)
    measured: list[tuple[bool, bool]] = []  # (fore seen, hind seen) in that frame, not interpolated
    for idx, f in enumerate(frames):
        t = float(f[0])
        fd = hd = fxm = hxm = None
        fp = _pt(f, 3)
        hp = _pt(f, 6)
        if fp is not None:
            if has_mm:
                pr = project_point(fp[0], fp[1], idx, cal, fw, t)
                if pr is not None:
                    fxm, fd = pr[0], pr[1]
            else:
                fd = fp[1] - base_y
        if hp is not None:
            if has_mm:
                pr = project_point(hp[0], hp[1], idx, cal, fw, t)
                if pr is not None:
                    hxm, hd = pr[0], pr[1]
            else:
                hd = hp[1] - base_y
        depths.append((t, fd, hd, fxm, hxm))
        measured.append((not _estimated(f, 3), not _estimated(f, 6)))

    # Peak episodes per limb (FOREPAW = depth col 1 / x col 3, HINDPAW = 2 / 4). An episode counts when its measured
    # (not interpolated) frames below the threshold last at least MIN_DIP_S, or one of them is deeper than deep_thresh.
    frame_dt = _frame_dt(pose_data, frames)
    runs = (events_data or {}).get("runs") or []
    events = (events_data or {}).get("events") or []
    suspects: list[dict[str, Any]] = []
    for code, label, d_col, x_col, m_col in (
        ("FOREPAW", "Mellső mancs", 1, 3, 0),
        ("HINDPAW", "Hátsó mancs", 2, 4, 1),
    ):
        def close(ep: list[tuple[int, float, float, Optional[float]]]) -> None:
            seen = [x for x in ep if measured[x[0]][m_col]]  # noqa: B023 - used right away, inside the loop
            if not seen:
                return
            if len(seen) * frame_dt < MIN_DIP_S - 1e-9 and max(x[2] for x in seen) < deep_thresh:
                return
            peak = max(seen, key=lambda x: x[2])
            t_pk, d_pk, xm_pk = peak[1], peak[2], peak[3]
            if any(s["code"] == code and abs(s["t"] - t_pk) < 0.45 for s in suspects):  # noqa: B023
                return
            matched = any(abs(float(e["t"]) - t_pk) <= 0.65 for e in events)
            rid, _ = nearest_rung(rungs, xm_pk) if xm_pk is not None else (None, None)
            suspects.append({
                "t": round(t_pk, 3),
                "frame": int(pose_data.get("first_frame", 0)) + peak[0],
                "code": code,  # noqa: B023
                "label": label,  # noqa: B023
                "depth": round(d_pk, 1),
                "unit": unit,
                "run": _run_of_time(t_pk, runs),
                "x_mm": round(xm_pk, 1) if xm_pk is not None else None,
                "rung": rid,
                "matched": matched,
            })

        ep: list[tuple[int, float, float, Optional[float]]] = []
        for idx, row in enumerate(depths):
            d_val = row[d_col]
            if d_val is not None and d_val >= thresh:
                ep.append((idx, row[0], float(d_val), row[x_col]))
            else:
                if ep:
                    close(ep)
                ep = []
        if ep:
            close(ep)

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


def step_metrics(
    frames: list[list[Any]],
    indices: list[int],
    cal: Optional[dict[str, Any]],
    fw: int,
    faults: list[tuple[float, str]],
    run: int = 0,
    rows: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Optional[float]]:
    """Steps, faulty steps and the fault rate (``steps.py``) of the frames ``indices``; ``rows`` collects one dict per step."""
    from . import steps as st  # noqa: PLC0415

    by_limb: dict[str, list[dict[str, Any]]] = {}
    rung_xs = [(int(r["id"]), float(r["x_mm"])) for r in (cal or {}).get("rungs") or [] if r.get("id") is not None and r.get("x_mm") is not None]
    for code, _label in st.LIMBS:
        k = 3 if code == "FOREPAW" else 6
        xs: list[tuple[float, float]] = []
        ds: list[tuple[float, float]] = []
        for i in indices:
            f = frames[i]
            pt = _pt(f, k, measured_only=True)
            if pt is None:
                continue
            pr = project_point(pt[0], pt[1], i, cal, fw, float(f[0]))
            if pr is not None:
                xs.append((float(f[0]), pr[0]))
                ds.append((float(f[0]), pr[1]))
        steps_l: list[dict[str, Any]] = []
        if len(xs) >= 4:
            direction = 1.0 if xs[-1][1] >= xs[0][1] else -1.0
            seg_x = _resample(xs)
            seg_d = _resample(ds)
            for sx, sd in zip(seg_x, seg_d, strict=True):
                samples = [(t, x, d) for (t, x), (_, d) in zip(sx, sd, strict=True)]
                steps_l += st.build_steps(st.detect_stances(samples, rungs=rung_xs or None), direction)
        by_limb[code] = steps_l
    if indices:
        t_lo, t_hi = float(frames[indices[0]][0]), float(frames[indices[-1]][0])
        orphans: list[tuple[float, str]] = []
        st.mark_faults(by_limb, [(t, c) for t, c in faults if t_lo - 0.1 <= t <= t_hi + 0.1], unassigned_out=orphans)
        st.add_unassigned_steps(by_limb, orphans)
    st.score_steps(by_limb)
    if rows is not None:
        for code, steps_l in by_limb.items():
            for s_ in steps_l:
                rows.append({"run": run, "limb": code, **s_})
    return st.summarize(by_limb)


def _ladder_run_metrics(
    frames: list[list[Any]],
    indices: list[int],
    cal: Optional[dict[str, Any]],
    fw: int,
    base_y: float,
    has_mm: bool,
    faults: Optional[list[tuple[float, str]]] = None,
    step_rows: Optional[list[dict[str, Any]]] = None,
    run: int = 0,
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
                pr = project_point(sp[0], sp[1], i, cal, fw, t)
                if pr is not None:
                    spine_mm_track.append((t, pr[0]))
            for k in (3, 6):
                pt = _pt(f, k, measured_only=True)
                if pt:
                    pr = project_point(pt[0], pt[1], i, cal, fw, t)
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
        # Stance anchors: the paw moves at most STANCE_STEP_MM per 1/REF_HZ s (on the 60 Hz grid, whatever the fps)
        stances: list[float] = []
        for seg in _resample(tr):
            cur_cluster: list[float] = []
            for j in range(1, len(seg)):
                if abs(seg[j][1] - seg[j - 1][1]) <= STANCE_STEP_MM:
                    cur_cluster.append(seg[j][1])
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
            # path length on the 60 Hz grid: frame-to-frame jitter would otherwise add up more at a higher fps
            segs = _resample(spine_mm_track, max_gap=math.inf)
            pts = [v for seg in segs for _, v in seg]
            dist_mm = sum(abs(pts[j] - pts[j - 1]) for j in range(1, len(pts)))
            speed_cm_s = round((dist_mm / 10.0) / dt_s, 2)

    strides.sort()
    stride_med = round(strides[len(strides) // 2], 1) if strides else None
    cadence = round((total_steps / 2.0) / step_dur, 2) if total_steps > 0 and step_dur >= 0.5 else None

    step_cols: dict[str, Optional[float]] = {}
    if has_mm and indices:
        step_cols = step_metrics(frames, indices, cal, fw, faults or [], run, step_rows)

    return {
        **step_cols,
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
    for seg in _resample(orientations, max_gap=0.25, unwrap=True):  # 60 Hz grid: same noise level at any fps
        for j in range(1, len(seg)):
            turn_rates.append(math.degrees(abs(seg[j][1] - seg[j - 1][1])) * REF_HZ)
    turn_rates.sort()

    return {
        "Hotpad_TestHossz_px": round(med_len, 1),
        "Hotpad_Osszehuzodas_pct": round(100.0 * contracted / len(lengths), 1),
        "Hotpad_Fordulasi_Seb_fok_mp": round(turn_rates[len(turn_rates) // 2], 1) if turn_rates else None,
        "Hotpad_Gerinc_Gorbulet_fok": round(sum(curvatures) / len(curvatures), 1) if curvatures else None,
    }


SCALE_SOURCES = ("calibration", "ladder_model", "pixel")


def scale_source(cal: Optional[dict[str, Any]]) -> str:
    """Where the mm scale of a recording comes from (``skala_forras``): the marker/saved calibration, the ladder model's
    own estimate (moving camera), or nothing, so everything stays in pixels."""
    if cal and cal.get("H_img_to_mm"):
        return "calibration"
    if cal and cal.get("frame_mm"):
        return "ladder_model"
    return "pixel"


def kept_faults(folder: Path, events_data: Optional[dict[str, Any]]) -> list[tuple[float, str]]:
    """``[(t, limb code)]`` of the faults the review has not rejected, plus the ones it added."""
    from . import review  # noqa: PLC0415

    dec = review.load_decisions(folder)
    out: list[tuple[float, str]] = []
    for e in (events_data or {}).get("events") or []:
        if e.get("code") in ("PAW", "FOREPAW", "HINDPAW") and dec["decisions"].get(e["id"]) != "no":
            out.append((float(e["t"]), str(e["code"])))
    for e in (events_data or {}).get("filtered") or []:  # excluded by the quality filter, restored by the reviewer
        if e.get("code") in ("PAW", "FOREPAW", "HINDPAW") and dec["decisions"].get(e["id"]) == "ok":
            out.append((float(e["t"]), str(e["code"])))
    for x in dec.get("added") or []:
        if x.get("t") is not None:
            out.append((float(x["t"]), str(x.get("code") or "PAW")))
    return out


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
        return {"mode": "hotpad", "unit": "px", "skala_forras": "pixel", "series": [], "suspects": [], "overall": overall, "by_run": {}}

    has_mm = bool(cal and (cal.get("H_img_to_mm") or cal.get("frame_mm")))
    fw = int(pose_data.get("width") or 0)
    base_y = 0.0 if has_mm else _baseline_rung_y_px(folder, frames)
    runs = (events_data or {}).get("runs") or []

    all_idxs = list(range(len(frames)))
    by_run: dict[int, dict[str, Optional[float]]] = {}
    run_idx_union: list[int] = []
    faults = kept_faults(folder, events_data) if has_mm else []
    step_rows: list[dict[str, Any]] = []
    for r in runs:
        rn = int(r["run"])
        r_idxs = [i for i, f in enumerate(frames) if float(r["start"]) - 0.1 <= float(f[0]) <= float(r["end"]) + 0.1]
        if r_idxs:
            by_run[rn] = _ladder_run_metrics(frames, r_idxs, cal, fw, base_y, has_mm, faults, step_rows, rn)
            run_idx_union.extend(r_idxs)

    overall_idxs = sorted(set(run_idx_union)) if run_idx_union else all_idxs
    overall = _ladder_run_metrics(frames, overall_idxs, cal, fw, base_y, has_mm, faults)
    depth_info = analyze_ladder_pose(folder, pose_data, cal, events_data)
    return {
        "mode": mode,
        "unit": depth_info["unit"],
        "skala_forras": scale_source(cal),
        "threshold": depth_info["threshold"],
        "series": depth_info["series"],
        "suspects": depth_info["suspects"],
        "overall": overall,
        "by_run": by_run,
        "step_rows": step_rows,
    }
