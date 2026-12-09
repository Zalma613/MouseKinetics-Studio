"""Frame-by-frame body position for the review page, and its hand corrections.

``testhelyzet.csv`` (in the animal's result folder) holds what the pose engine found in every frame; corrections made
on the review page go into ``testhelyzet_javitas.json`` ({frame: {point: [x, y]}}) and are applied when it is read,
so the model's own output is never overwritten. Supports all three engine modes:
- static-camera ladder (9 points, ``MouseTracker`` + Stage-2 RoI Zoom)
- moving-camera ladder (9 points, ``moving_camera_engine`` + Stage-2 RoI Zoom)
- hotpad top-view (8 points, ``hotpad_engine`` + ``hotpad_pose_ai.pt``)

With a marker calibration of the video (``*_kalibracio.json``, written by the calibrated analysis) the page can also
show the movement on the ladder in millimetres.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import os
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any, Optional

from .review import _one, subject_kind

POSE_FILE = "testhelyzet.csv"
FIX_FILE = "testhelyzet_javitas.json"
SCRIPT = Path(__file__).resolve().with_name("pose_track.py")

POINTS = ["orr", "fej", "vall", "mellso_mancs", "gerinc", "csipo", "hatso_mancs", "farokto", "farokvég"]
POINT_LABELS = ["Orr", "Fej", "Váll", "Mellső mancs", "Gerinc közepe", "Csípő", "Hátsó mancs", "Faroktő", "Farok vége"]
BONES = [(0, 1), (1, 2), (2, 4), (4, 5), (5, 7), (7, 8), (2, 3), (5, 6)]

HOTPAD_POINTS = ["orr", "bal_ful", "jobb_ful", "nyak", "hat_kozep", "bal_csipo", "jobb_csipo", "farokto"]
HOTPAD_POINT_LABELS = ["Orr", "Bal fül", "Jobb fül", "Nyak", "Hát közepe", "Bal csípő", "Jobb csípő", "Faroktő"]
HOTPAD_BONES = [(0, 1), (0, 2), (1, 3), (2, 3), (0, 3), (3, 4), (4, 5), (4, 6), (4, 7), (5, 7), (6, 7)]


def schema_for(mode: str) -> tuple[list[str], list[str], list[tuple[int, int]]]:
    if mode == "hotpad":
        return HOTPAD_POINTS, HOTPAD_POINT_LABELS, HOTPAD_BONES
    return POINTS, POINT_LABELS, BONES


def model_path(engine_folder: Path, mode: str = "static") -> Optional[Path]:
    fname = "hotpad_pose_ai.pt" if mode == "hotpad" else "mouse_pose_ai.pt"
    for c in (engine_folder / "assets" / fname, engine_folder / fname):
        if c.is_file():
            return c
    return None


def engine_calib(folder: Path) -> dict[str, Any]:
    """The engine's per-video ROI and thresholds from ``_kalibracio/kalibracio.csv``."""
    rep = folder.parent / "_kalibracio" / "kalibracio.csv"
    stem = folder.name[len("Egyed_"):-len("_eredmenyek")] if folder.name.startswith("Egyed_") and folder.name.endswith("_eredmenyek") else folder.name
    try:
        with rep.open(encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh, delimiter=";"):
                if os.path.splitext(r.get("Video", ""))[0] == stem:
                    out: dict[str, Any] = {
                        "roi": ",".join(str(int(float(r[k]))) for k in ("ROI_x", "ROI_y", "ROI_w", "ROI_h")),
                    }
                    for csv_k, dst_k in (("Fenyesseg", "dark_t"), ("Diff", "diff_t"), ("Letra", "ladder_t"), ("Hibavonal_pct", "fault_pct")):
                        if r.get(csv_k):
                            out[dst_k] = int(float(r[csv_k]))
                    return out
    except (OSError, ValueError, KeyError):
        pass
    return {}


def engine_roi(folder: Path) -> str:
    """The ladder region the engine used for this video (from the session's ``_kalibracio/kalibracio.csv``)."""
    return str(engine_calib(folder).get("roi", ""))


def detect_mode(folder: Path, video: Optional[Path] = None) -> str:
    """Auto-detect pose mode: 'hotpad', 'moving', or 'static'."""
    if subject_kind(folder) == "hotpad":
        return "hotpad"
    if _one(folder, "_ladder_registration.json") is not None:
        return "moving"
    if not engine_roi(folder) and video is not None and video.suffix.lower() in (".mts", ".m2ts"):
        return "moving"
    return "static"


def load_fixes(folder: Path) -> dict[str, dict[str, list[float]]]:
    try:
        d = json.loads((folder / FIX_FILE).read_text(encoding="utf-8"))
        return d.get("fixes", {}) if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_fix(folder: Path, frame: int, point: str, xy: Optional[list[float]], who: str = "") -> dict[str, Any]:
    pts, _, _ = schema_for(detect_mode(folder))
    if point not in pts:
        raise ValueError(f"ismeretlen testpont: {point}")
    fixes = load_fixes(folder)
    key = str(int(frame))
    if xy is None:
        fixes.get(key, {}).pop(point, None)
        if key in fixes and not fixes[key]:
            del fixes[key]
    else:
        fixes.setdefault(key, {})[point] = [round(float(xy[0]), 1), round(float(xy[1]), 1)]
    data = {"fixes": fixes, "who": who[:80], "updated": dt.datetime.now().isoformat(timespec="seconds")}
    (folder / FIX_FILE).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return fixes


def read_pose(folder: Path) -> Optional[dict[str, Any]]:
    """Frames as ``[[t, x0, y0, c0, x1, ...], ...]`` (None for a missing point), with the corrections applied."""
    f = folder / POSE_FILE
    if not f.is_file():
        return None
    frames: list[Any] = []
    first = 0
    default_mode = detect_mode(folder)
    meta: dict[str, Any] = {"fps": 30.0, "width": 0, "height": 0, "mode": default_mode, "engine": ""}
    pts: list[str] = list(schema_for(default_mode)[0])
    with f.open(encoding="utf-8") as fh:
        rd = csv.reader(fh, delimiter=";")
        hdr = next(rd, None) or []
        if len(hdr) >= 2 + 3 * len(HOTPAD_POINTS) and len(hdr) < 2 + 3 * len(POINTS):
            pts = list(HOTPAD_POINTS)
            meta["mode"] = "hotpad"
        for row in rd:
            if not row:
                continue
            if row[0] == "#":
                for part in row[1:]:
                    k, _, v = part.partition("=")
                    if k == "fps":
                        meta["fps"] = float(v)
                    elif k == "meret":
                        meta["width"], meta["height"] = (int(x) for x in v.split("x"))
                    elif k == "mod" and v in ("static", "moving", "hotpad"):
                        meta["mode"] = v
                        pts = list(schema_for(v)[0])
                    elif k == "motor":
                        meta["engine"] = v
                    elif k == "pontok" and v:
                        pts = [p.strip() for p in v.split(",") if p.strip()]
                continue
            if not frames:
                first = int(row[0])
            vals: list[Any] = [float(row[1])]
            for k in range(len(pts)):
                base = 2 + 3 * k
                if base + 2 < len(row):
                    x, y, c = row[base: base + 3]
                    vals += [float(x), float(y), float(c)] if x else [None, None, None]
                else:
                    vals += [None, None, None]
            frames.append(vals)
    fixes = load_fixes(folder)
    for key, fpts in fixes.items():
        i = int(key) - first
        if 0 <= i < len(frames):
            for name, (x, y) in fpts.items():
                if name in pts:
                    k = pts.index(name)
                    frames[i][1 + 3 * k: 4 + 3 * k] = [x, y, -1.0]  # -1 = set by hand
    return {**meta, "first_frame": first, "frames": frames, "fixed": len(fixes)}


def calibration(folder: Path) -> Optional[dict[str, Any]]:
    c = _one(folder, "_kalibracio.json")
    if not c:
        return None
    try:
        d = json.loads(c.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return {k: d.get(k) for k in ("H_img_to_mm", "start_gate_mm", "end_gate_mm", "rungs", "source", "rms_mm")}


def state(folder: Path) -> dict[str, Any]:
    pose_data = read_pose(folder)
    mode = (pose_data or {}).get("mode") or detect_mode(folder)
    pts, labels, bones = schema_for(mode)
    return {
        "mode": mode,
        "points": pts,
        "labels": labels,
        "bones": bones,
        "pose": pose_data,
        "calibration": None if mode == "hotpad" else calibration(folder),
    }


class PoseRunner:
    """One pose run at a time, in the background (the model is heavy)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.jobs: dict[str, dict[str, Any]] = {}

    def status(self, folder: str) -> dict[str, Any]:
        with self.lock:
            return dict(self.jobs.get(folder, {"state": ""}))

    def busy(self) -> bool:
        with self.lock:
            return any(j["state"] == "fut" for j in self.jobs.values())

    def start(
        self,
        python: str,
        engine_folder: Path,
        folder: Path,
        video: Path,
        start: float = 0.0,
        end: float = 0.0,
        mode: Optional[str] = None,
    ) -> None:
        eff_mode = mode or detect_mode(folder, video)
        model = model_path(engine_folder, eff_mode)
        if model is None:
            fname = "hotpad_pose_ai.pt" if eff_mode == "hotpad" else "mouse_pose_ai.pt"
            raise ValueError(f"a testhelyzet-modell ({fname}) nincs az elemző motor mellett")
        if self.busy():
            raise ValueError("egy testhelyzet-számítás már fut; várd meg")
        key = str(folder)
        calib = engine_calib(folder) if eff_mode == "static" else {}
        roi_str = str(calib.get("roi", "")) if eff_mode == "static" else ""
        cmd = [
            python, str(SCRIPT),
            "--video", str(video),
            "--model", str(model),
            "--out", str(folder / POSE_FILE),
            "--roi", roi_str,
            "--start", str(start),
            "--end", str(end),
            "--engine", str(engine_folder),
            "--mode", eff_mode,
        ]
        thresh_keys = {k: calib[k] for k in ("dark_t", "diff_t", "ladder_t", "fault_pct") if k in calib}
        if thresh_keys:
            cmd += ["--calib-params", json.dumps(thresh_keys)]
        with self.lock:
            self.jobs[key] = {"state": "fut", "done": 0, "total": 0, "message": "Indul…"}

        def work() -> None:
            env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", YOLO_OFFLINE="true")
            env.setdefault("YOLO_CONFIG_DIR", os.path.join(tempfile.gettempdir(), "mks_ultralytics"))
            tail: list[str] = []
            try:
                proc = subprocess.Popen(cmd, cwd=str(engine_folder), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                        encoding="utf-8", errors="replace", bufsize=1, env=env)
                for line in proc.stdout:  # type: ignore[union-attr]
                    line = line.strip()
                    if line.startswith("progress "):
                        a, _, b = line[len("progress "):].partition("/")
                        with self.lock:
                            self.jobs[key].update(done=int(a), total=int(b), message=f"{a} / {b} képkocka")
                    elif line:
                        tail = (tail + [line])[-6:]
                rc = proc.wait()
                with self.lock:
                    self.jobs[key] = ({"state": "kész", "message": "Kész."} if rc == 0 else
                                      {"state": "hiba", "message": f"A számítás hibával állt le: {' '.join(tail[-2:])}"[:400]})
            except OSError as exc:
                with self.lock:
                    self.jobs[key] = {"state": "hiba", "message": f"Nem indult el: {exc}"}

        threading.Thread(target=work, daemon=True).start()
