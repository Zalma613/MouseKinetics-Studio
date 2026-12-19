#!/usr/bin/env python3
"""Ladder analysis with the studio's marker calibration (run with the engine's Python, like batch_analyze.py).

The engine itself (``scripts/batch_analyze.py``) is left untouched. This script does what it does, with three
differences for every video that has a calibration (``--calib``, written by the studio):

- the start and goal lines come from the ladder model through the video's homography instead of being guessed,
  so the scale (px/cm) is measured, not assumed (the engine otherwise assumes 60 cm between its detected gates);
- every fault gets the rung it happened at and its position along the ladder in mm
  (``egyed_<id>_letra_hibak.csv``, the same file the moving-camera mode writes);
- the body's path is written in pixels and in mm (``egyed_<id>_palya.csv``), with the calibration used
  (``egyed_<id>_kalibracio.json``).

Videos without a calibration in the file are analysed as before (automatic gates). The engine needs one gate
distance for the whole run, so the studio runs calibrated and uncalibrated videos in separate passes.

This file must stay independent of the studio package: it is run by the engine's Python, which may be another one.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time

import cv2
import numpy as np


def _load_engine(engine_dir: str):
    for p in (engine_dir, os.path.join(engine_dir, "scripts")):
        if p not in sys.path:
            sys.path.insert(0, p)
    import batch_analyze as ba  # noqa: PLC0415

    return ba


def project(H, pts) -> np.ndarray:
    a = np.asarray(pts, np.float64).reshape(-1, 1, 2)
    return cv2.perspectiveTransform(a, np.asarray(H, np.float64)).reshape(-1, 2)


def straighten(cal: dict, pts) -> np.ndarray:
    """Picture pixels -> lens-straightened pixels when the calibration has a lens profile (as calib/lens.py)."""
    a = np.asarray(pts, np.float64).reshape(-1, 2)
    lens = cal.get("lens")
    if not lens or not len(a):
        return a
    K = np.asarray(lens["K"], np.float64)
    return cv2.undistortPoints(a.reshape(-1, 1, 2), K, np.asarray(lens["dist"], np.float64), P=K).reshape(-1, 2)


def bend(cal: dict, pts) -> np.ndarray:
    """Straightened pixels -> picture pixels (the inverse of ``straighten``)."""
    a = np.asarray(pts, np.float64).reshape(-1, 2)
    lens = cal.get("lens")
    if not lens or not len(a):
        return a
    K = np.asarray(lens["K"], np.float64)
    norm = np.column_stack([(a[:, 0] - K[0, 2]) / K[0, 0], (a[:, 1] - K[1, 2]) / K[1, 1], np.ones(len(a))])
    out, _ = cv2.projectPoints(norm, np.zeros(3), np.zeros(3), K, np.asarray(lens["dist"], np.float64))
    return out.reshape(-1, 2)


def nearest_rung(rungs: list[dict], x_mm: float) -> tuple[int | str, float | str]:
    if not rungs:
        return "", ""
    r = min(rungs, key=lambda r: abs(float(r["x_mm"]) - x_mm))
    return int(r["id"]), round(x_mm - float(r["x_mm"]), 1)


def gates_px(cal: dict) -> tuple[int, int]:
    pts = bend(cal, project(cal["H_mm_to_img"], [[cal["start_gate_mm"], 0.0], [cal["end_gate_mm"], 0.0]]))
    xs = sorted(float(p[0]) for p in pts)
    return int(round(xs[0])), int(round(xs[1]))


def custom_calibration(mt, app, path: str, cal: dict) -> dict:
    """The engine's own per-video calibration (ROI, thresholds), with the gates from the markers."""
    cap = cv2.VideoCapture(path)
    try:
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        v = app.auto_engine.auto_calibrate_from_video(cap, num_bg_samples=28)
    finally:
        cap.release()
    lg, rg = gates_px(cal)
    rx, rw = int(v["rx"]), int(v["rw"])
    # the engine keeps the gates 10 px inside its region of interest: widen the region to the measured lines
    x0 = max(0, min(rx, lg - 20))
    x1 = min(w or rx + rw, max(rx + rw, rg + 20))
    return {"rx": x0, "ry": int(v["ry"]), "rw": x1 - x0, "rh": int(v["rh"]), "left_gate_x": lg, "right_gate_x": rg,
            "dark_t": v["calib_dark_thresh"], "diff_t": v["calib_diff_thresh"], "ladder_t": v["calib_ladder_thresh"],
            "fault_pct": v["calib_fault_Ratio"], "fault_curve_3pt": v.get("fault_curve_3pt")}


def H_at(cal: dict, t, key: str = "H_img_to_mm"):
    """The homography for video time ``t``: that of the camera-motion piece holding it (``segments``), else the one.
    (The same rule as ``calibrate.homography_at``; this script cannot import the studio.)"""
    segs = cal.get("segments") or []
    if t is None or not segs:
        return cal[key]
    best = segs[0]
    for s in segs:
        if float(s["t0"]) <= float(t):
            best = s
    return best[key]


def write_positions(res: dict, cal: dict, rungs: list[dict], writer_fn) -> None:
    """Faults with rung and mm, and the path in px and mm, into the animal's result folder. With camera-motion pieces
    every point is converted with the homography of the moment it was seen."""
    runs = []
    for r in res.get("runs", []):
        dips = []
        k = 0
        for d in r.get("dips", []):  # excluded candidates stay in the file as KIZART rows, they are not numbered
            if d.get("valid", True):
                k += 1
            x_mm, y_mm = project(H_at(cal, d.get("sec")), straighten(cal, [[float(d["x"]), float(d["y"])]]))[0]
            rid, dist = nearest_rung(rungs, float(x_mm))
            dips.append({**d, "fault_num": k if d.get("valid", True) else "", "x_mm": f"{x_mm:.1f}", "y_mm": round(float(y_mm), 1), "rung_id": rid,
                         "dist_to_rung_mm": dist})
        runs.append({**r, "dips": dips, "timing_source": "kalibrált kapuk"})
    out = res["output_dir"]
    sid = res["safe_id"]
    writer_fn(runs, os.path.join(out, f"egyed_{sid}_letra_hibak.csv"), res["animal_id"], res["video_name"])
    with open(os.path.join(out, f"egyed_{sid}_palya.csv"), "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["Futas", "Video_Ido_mp", "x_px", "y_px", "x_mm", "y_mm"])
        for r in res.get("runs", []):
            tr = r.get("trajectory") or []
            if not tr:
                continue
            flat = straighten(cal, [[p[0], p[1]] for p in tr])
            mm = [project(H_at(cal, p[2]), [q])[0] for p, q in zip(tr, flat, strict=True)] if cal.get("segments") else \
                project(cal["H_img_to_mm"], flat)
            for (x, y, t), (xm, ym) in zip(tr, mm, strict=True):
                w.writerow([r["run_num"], f"{float(t):.3f}", int(x), int(y), f"{xm:.1f}", f"{ym:.1f}"])
    with open(os.path.join(out, f"egyed_{sid}_kalibracio.json"), "w", encoding="utf-8") as fh:
        json.dump({**cal, "rungs": rungs}, fh, ensure_ascii=False, indent=2)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", required=True, help="the analysis engine's folder")
    ap.add_argument("--videos", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--calib", required=True, help="JSON: video file name -> calibration")
    ap.add_argument("--only", nargs="*", default=None)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--stride", type=int, default=0, help="0 = from the frame rate")
    ap.add_argument("--runs", default="3")
    args = ap.parse_args()

    ba = _load_engine(os.path.abspath(args.engine))
    mt = ba.mt
    from moving_camera_engine import write_moving_fault_timestamps_csv  # noqa: PLC0415

    with open(args.calib, encoding="utf-8") as fh:
        cals: dict = json.load(fh)
    rungs = cals.pop("_rungs", [])
    out_dir = os.path.abspath(os.path.expanduser(args.out))
    os.makedirs(out_dir, exist_ok=True)
    files = sorted((os.path.join(args.videos, f) for f in os.listdir(args.videos) if f.lower().endswith(ba.VIDEO_EXTS)),
                   key=ba.subject_key)
    if args.only:
        files = [p for p in files if os.path.basename(p) in set(args.only)]
    files = [p for p in files if os.path.basename(p) in cals]
    if not files:
        sys.exit("Nincs kalibrált videó ebben a futásban.")
    gate_cm = {round((c["end_gate_mm"] - c["start_gate_mm"]) / 10.0, 3) for c in (cals[os.path.basename(p)] for p in files)}
    if len(gate_cm) != 1:
        sys.exit("A videók kalibrációi különböző kapu-távolságot adnak; külön futásban kell elemezni őket.")
    gate_cm_v = gate_cm.pop()
    for p in files:
        import shutil  # noqa: PLC0415

        shutil.rmtree(os.path.join(out_dir, f"Egyed_{os.path.splitext(os.path.basename(p))[0]}_eredmenyek"), ignore_errors=True)

    root = ba.tk.Tk()
    root.withdraw()
    app = mt.PerVideoIDTrackerApp(root)
    app.output_base_dir = out_dir
    app.var_enable_review.set(False)
    app.var_auto_calib.set(True)
    app.var_moving_camera.set(False)
    app.var_yolo_fusion.set(True)
    app.var_use_kalman.set(True)
    app.var_enable_zones.set(True)
    app.var_enable_kinematics.set(True)
    app.var_lock_lr_direction.set(True)
    app.var_bidirectional.set(False)
    app.var_protocol_runs.set(args.runs)

    def log(msg):
        print(msg, flush=True)

    app.log = app.auto_engine.log = app.hybrid_locator.log = app.dlc_addon.log = log
    app._append_video_list(files)
    first = None
    for v in app.video_data:
        cal = cals[os.path.basename(v["path"])]
        cc = custom_calibration(mt, app, v["path"], cal)
        v["custom_calib"] = cc
        first = first or cc
        px_cm = (cc["right_gate_x"] - cc["left_gate_x"]) / gate_cm_v
        print(f"  Sorban: {v['name']:18s} -> ID: {v['id']} | kalibráció: {cal.get('source', '')}, "
              f"kapuk {cc['left_gate_x']}->{cc['right_gate_x']} px, {px_cm:.2f} px/cm", flush=True)

    app.calib_dark_thresh, app.calib_diff_thresh = first["dark_t"], first["diff_t"]
    app.calib_ladder_thresh, app.calib_fault_Ratio = first["ladder_t"], first["fault_pct"]
    roi_cfg = mt.ROIConfig(
        rx=first["rx"], ry=first["ry"], rw=first["rw"], rh=first["rh"],
        left_gate_x=first["left_gate_x"], right_gate_x=first["right_gate_x"],
        dark_t=first["dark_t"], diff_t=first["diff_t"], ladder_t=first["ladder_t"], fault_pct=first["fault_pct"],
        z_active=True, kin_active=True, dip_cooldown_sec=0.50, dip_min_dist_px=30,
        gate_dist_cm=gate_cm_v, px_per_cm=(first["right_gate_x"] - first["left_gate_x"]) / gate_cm_v,
        frame_stride=args.stride, use_gpu=app.gpu_available, use_kalman=True,
        bidirectional=False, protocol_runs=args.runs, lock_lr=True,
    )
    app._run_flags = {
        "use_gpu": app.gpu_available, "auto_calib": True, "moving_camera": False, "use_yolo_fusion": True,
        "dlc_superanimal": False, "dlc_export_train": False, "enable_review": False, "lock_lr_active": True,
        "use_comma": False,
    }
    t0 = time.time()
    app.is_running = True
    app.execute_parallel_processing(list(app.video_data), roi_cfg, max_workers=args.workers)
    app.pending_results.sort(key=lambda r: ba.subject_key(r["video_name"]))
    results = list(app.pending_results)
    ba.write_calibration_report(results, out_dir)
    ba.quality_filter(results, out_dir)
    app._export_worker()  # clears pending_results; ``results`` keeps them
    app.hybrid_locator.stop()
    root.destroy()
    for res in results:
        cal = cals.get(res["video_name"])
        if cal is None:
            continue
        try:
            write_positions(res, cal, rungs, write_moving_fault_timestamps_csv)
            print(f"📏 {res['video_name']}: hibák fokra és mm-re számolva", flush=True)
        except (OSError, KeyError, ValueError) as exc:
            print(f"⚠️ {res['video_name']}: a mm-es pozíciók nem írhatók ki: {exc}", flush=True)
    ba.rebuild_master_csv(out_dir)
    print(f"✅ Kész {time.time() - t0:.0f} s alatt. Kimenet: {out_dir}", flush=True)


if __name__ == "__main__":
    main()
