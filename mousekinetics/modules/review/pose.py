"""Frame-by-frame body position for the review page, and its hand corrections.

``testhelyzet.csv`` (in the animal's result folder) holds what the pose model found in every frame; corrections made
on the review page go into ``testhelyzet_javitas.json`` ({frame: {point: [x, y]}}) and are applied when it is read,
so the model's own output is never overwritten. With a marker calibration of the video (``*_kalibracio.json``,
written by the calibrated analysis) the page can also show the movement on the ladder in millimetres.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import os
import subprocess
import threading
from pathlib import Path
from typing import Any, Optional

from .review import _one

POSE_FILE = "testhelyzet.csv"
FIX_FILE = "testhelyzet_javitas.json"
SCRIPT = Path(__file__).resolve().with_name("pose_track.py")
POINTS = ["orr", "fej", "vall", "mellso_mancs", "gerinc", "csipo", "hatso_mancs", "farokto", "farokvég"]
POINT_LABELS = ["Orr", "Fej", "Váll", "Mellső mancs", "Gerinc közepe", "Csípő", "Hátsó mancs", "Faroktő", "Farok vége"]
BONES = [(0, 1), (1, 2), (2, 4), (4, 5), (5, 7), (7, 8), (2, 3), (5, 6)]


def model_path(engine_folder: Path) -> Optional[Path]:
    for c in (engine_folder / "assets" / "mouse_pose_ai.pt", engine_folder / "mouse_pose_ai.pt"):
        if c.is_file():
            return c
    return None


def engine_roi(folder: Path) -> str:
    """The ladder region the engine used for this video (from the session's ``_kalibracio/kalibracio.csv``)."""
    rep = folder.parent / "_kalibracio" / "kalibracio.csv"
    stem = folder.name[len("Egyed_"):-len("_eredmenyek")] if folder.name.startswith("Egyed_") else folder.name
    try:
        with rep.open(encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh, delimiter=";"):
                if os.path.splitext(r.get("Video", ""))[0] == stem:
                    return ",".join(str(int(float(r[k]))) for k in ("ROI_x", "ROI_y", "ROI_w", "ROI_h"))
    except (OSError, ValueError, KeyError):
        pass
    return ""


def load_fixes(folder: Path) -> dict[str, dict[str, list[float]]]:
    try:
        d = json.loads((folder / FIX_FILE).read_text(encoding="utf-8"))
        return d.get("fixes", {}) if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_fix(folder: Path, frame: int, point: str, xy: Optional[list[float]], who: str = "") -> dict[str, Any]:
    if point not in POINTS:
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
    meta: dict[str, Any] = {"fps": 30.0, "width": 0, "height": 0}
    with f.open(encoding="utf-8") as fh:
        rd = csv.reader(fh, delimiter=";")
        next(rd, None)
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
                continue
            if not frames:
                first = int(row[0])
            vals: list[Any] = [float(row[1])]
            for k in range(len(POINTS)):
                x, y, c = row[2 + 3 * k: 5 + 3 * k]
                vals += [float(x), float(y), float(c)] if x else [None, None, None]
            frames.append(vals)
    fixes = load_fixes(folder)
    for key, pts in fixes.items():
        i = int(key) - first
        if 0 <= i < len(frames):
            for name, (x, y) in pts.items():
                k = POINTS.index(name)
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
    return {"points": POINTS, "labels": POINT_LABELS, "bones": BONES, "pose": read_pose(folder), "calibration": calibration(folder)}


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

    def start(self, python: str, engine_folder: Path, folder: Path, video: Path, start: float = 0.0, end: float = 0.0) -> None:
        model = model_path(engine_folder)
        if model is None:
            raise ValueError("a testhelyzet-modell (mouse_pose_ai.pt) nincs az elemző motor mellett")
        if self.busy():
            raise ValueError("egy testhelyzet-számítás már fut; várd meg")
        key = str(folder)
        cmd = [python, str(SCRIPT), "--video", str(video), "--model", str(model), "--out", str(folder / POSE_FILE),
               "--roi", engine_roi(folder), "--start", str(start), "--end", str(end)]
        with self.lock:
            self.jobs[key] = {"state": "fut", "done": 0, "total": 0, "message": "Indul…"}

        def work() -> None:
            env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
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
