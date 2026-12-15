"""Ladder calibration from ArUco markers seen in a recording.

Plane coordinates are millimetres on the camera-facing side of the ladder: ``x`` along the ladder
(0 = start end of the ladder model), ``y`` downward, 0 = the rung line. Each marker is mounted upright
at a measured centre (x, y); its four corners therefore have known plane coordinates, and all
detected corners together give the image -> plane homography (RANSAC). The rungs of the ladder model
are drawn back onto the frame so the fit can be judged by eye.
"""

from __future__ import annotations

import datetime as dt
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from ...core.videocount import frame_count
from ..prep.aruco_sheet import DICTIONARIES
from . import lens as lens_mod
from ..prep.qr_cards import Card, parse_card_payload

VIDEO_EXTS = ["mov", "mp4", "m4v", "avi", "mkv", "mts", "m2ts"]


@dataclass
class MarkerPos:
    """One marker on the ladder plane: its centre, and how it is turned (0, 90, 180 or 270 degrees clockwise from
    upright, as seen in the picture), so a marker may sit anywhere and in any direction."""

    id: int
    x_mm: float
    y_mm: float
    rot: int = 0


@dataclass
class LadderSetup:
    """Per-project calibration settings: marker layout + the ladder model."""

    dictionary: str = "DICT_4X4_50"
    marker_size_mm: float = 25.0
    markers: list[MarkerPos] = field(default_factory=list)
    model: dict[str, Any] = field(default_factory=dict)
    # lens profiles of the project (one per frame size, see lens.py); kept in their own file, not in to_json
    lenses: list[dict[str, Any]] = field(default_factory=list)

    def lens_for(self, frame: np.ndarray) -> dict[str, Any] | None:
        h, w = frame.shape[:2]
        return lens_mod.compact(lens_mod.for_size(self.lenses, w, h))

    @classmethod
    def default(cls, model: dict[str, Any]) -> "LadderSetup":
        length = float(model.get("metadata", {}).get("length_mm", 530.0))
        xs = [12.0, length / 2, length - 12.0]
        # two markers per position (above and below the rung line); positions must be measured once
        markers = [MarkerPos(2 * i + j, round(x, 1), (-20.0 if j == 0 else 45.0)) for i, x in enumerate(xs) for j in range(2)]
        return cls(markers=markers, model=model)

    def to_json(self) -> dict[str, Any]:
        return {"dictionary": self.dictionary, "marker_size_mm": self.marker_size_mm,
                "markers": [m.__dict__ for m in self.markers]}

    @classmethod
    def from_json(cls, data: dict[str, Any], model: dict[str, Any]) -> "LadderSetup":
        ms = [MarkerPos(int(m["id"]), float(m["x_mm"]), float(m["y_mm"]), int(m.get("rot", 0) or 0) % 360)
              for m in data.get("markers", [])]
        return cls(dictionary=data.get("dictionary", "DICT_4X4_50"), marker_size_mm=float(data.get("marker_size_mm", 25.0)),
                   markers=ms, model=model)


def validate_model(model: dict[str, Any]) -> dict[str, Any]:
    """Minimal check of a ``ladder_model.json`` (metadata + rungs with x_mm)."""
    if not isinstance(model, dict) or "rungs" not in model:
        raise ValueError("ez nem létramodell: hiányzik a 'rungs' lista")
    rungs = model["rungs"]
    if not isinstance(rungs, list) or not rungs or not all("x_mm" in r for r in rungs):
        raise ValueError("a létramodellben minden fokhoz kell x_mm")
    meta = model.setdefault("metadata", {})
    meta.setdefault("length_mm", max(float(r["x_mm"]) for r in rungs))
    meta.setdefault("rung_count", len(rungs))
    meta.setdefault("name", "letramodell")
    return model


def validate_setup(setup: LadderSetup) -> None:
    if setup.dictionary not in DICTIONARIES:
        raise ValueError(f"ismeretlen szótár: {setup.dictionary}")
    if not 5.0 <= setup.marker_size_mm <= 200.0:
        raise ValueError("a marker mérete 5 és 200 mm között lehet")
    ids = [m.id for m in setup.markers]
    if len(ids) != len(set(ids)):
        raise ValueError("két markernek ugyanaz az azonosítója")
    if len(ids) < 2:
        raise ValueError("legalább két marker helye kell")
    if any(m.rot % 90 for m in setup.markers):
        raise ValueError("a marker elforgatása 0, 90, 180 vagy 270 fok lehet")


# --------------------------------------------------------------------------------------------- video
def video_info(path: Path) -> dict[str, Any]:
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise ValueError(f"a videó nem nyitható meg: {Path(path).name}")
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0) or 30.0
        n = frame_count(path)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    finally:
        cap.release()
    return {"path": str(path), "name": Path(path).name, "width": w, "height": h, "fps": round(fps, 3),
            "frames": n, "duration_s": round(n / fps, 2) if n else 0.0}


def read_frame(path: Path, t_s: float) -> tuple[np.ndarray, int]:
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise ValueError(f"a videó nem nyitható meg: {Path(path).name}")
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0) or 30.0
        n = frame_count(path)
        idx = int(round(max(0.0, t_s) * fps))
        if n:
            idx = min(idx, n - 1)
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, frame = cap.read()
        if not ok and idx > 0:  # some containers seek badly near the end
            cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, idx - 5))
            ok, frame = cap.read()
        if not ok:
            raise ValueError("ezen az időponton nem olvasható képkocka")
        return frame, idx
    finally:
        cap.release()


def read_frames(path: Path, t_s: float, count: int = 15) -> tuple[list[np.ndarray], int]:
    """``count`` consecutive frames from ``t_s`` (fewer near the end), and the index of the first one."""
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise ValueError(f"a videó nem nyitható meg: {Path(path).name}")
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0) or 30.0
        n = frame_count(path)
        idx = int(round(max(0.0, t_s) * fps))
        if n:
            idx = max(0, min(idx, n - count))
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        frames = []
        for _ in range(max(1, count)):
            ok, frame = cap.read()
            if not ok:
                break
            frames.append(frame)
    finally:
        cap.release()
    if not frames:
        frame, idx = read_frame(path, t_s)
        frames = [frame]
    return frames, idx


# ------------------------------------------------------------------------------------------ markers
def detect_markers(frame: np.ndarray, dictionary: str) -> dict[int, np.ndarray]:
    """{marker id: 4x2 image corners (TL, TR, BR, BL)}; the largest copy wins if an ID appears twice."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    params = cv2.aruco.DetectorParameters()
    params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    det = cv2.aruco.ArucoDetector(cv2.aruco.getPredefinedDictionary(DICTIONARIES[dictionary]), params)
    corners, ids, _ = det.detectMarkers(gray)
    out: dict[int, np.ndarray] = {}
    if ids is None:
        return out
    for c, i in zip(corners, ids.ravel(), strict=True):
        pts = c.reshape(4, 2).astype(np.float64)
        i = int(i)
        if i not in out or cv2.contourArea(pts.astype(np.float32)) > cv2.contourArea(out[i].astype(np.float32)):
            out[i] = pts
    return out


def marker_plane_corners(m: MarkerPos, size_mm: float) -> np.ndarray:
    h = size_mm / 2.0
    upright = np.array([[m.x_mm - h, m.y_mm - h], [m.x_mm + h, m.y_mm - h], [m.x_mm + h, m.y_mm + h], [m.x_mm - h, m.y_mm + h]])
    # the detector lists the corners from the marker's own top-left; a marker turned 90 degrees clockwise has that
    # corner where the upright one has its top-right
    return np.roll(upright, -((int(m.rot) % 360) // 90), axis=0)


def project(H: np.ndarray, pts: np.ndarray) -> np.ndarray:
    p = cv2.perspectiveTransform(np.asarray(pts, np.float64).reshape(-1, 1, 2), H)
    return p.reshape(-1, 2)


@dataclass
class Fit:
    ok: bool
    message: str
    found_ids: list[int]
    used_ids: list[int]
    unknown_ids: list[int]
    H_img_to_mm: np.ndarray | None = None
    H_mm_to_img: np.ndarray | None = None
    rms_mm: float = math.nan
    max_err_mm: float = math.nan
    px_per_mm: float = math.nan
    span_mm: float = 0.0
    corners: dict[int, np.ndarray] = field(default_factory=dict)
    frames_used: int = 1
    # held-out check: each inner marker predicted from the others (its error is not part of its own fit)
    check_rms_mm: float = math.nan
    check_max_mm: float = math.nan
    check_markers: int = 0
    # how far (mm, one standard deviation) the ladder moves along its length if every marker corner is off by a
    # typical detection noise: tells whether the markers' places pin the whole ladder down (nan = not estimated)
    extrap_mm: float = math.nan
    # the lens profile the corners were straightened with (then the homographies work on straightened pixels)
    lens: dict[str, Any] | None = None

    def summary(self) -> dict[str, Any]:
        f = (lambda v: None if (v is None or (isinstance(v, float) and math.isnan(v))) else round(float(v), 3))
        return {"ok": self.ok, "message": self.message, "found_ids": self.found_ids, "used_ids": self.used_ids,
                "unknown_ids": self.unknown_ids, "rms_mm": f(self.rms_mm), "max_err_mm": f(self.max_err_mm),
                "px_per_mm": f(self.px_per_mm), "span_mm": f(self.span_mm), "frames_used": self.frames_used,
                "check_rms_mm": f(self.check_rms_mm), "check_max_mm": f(self.check_max_mm), "check_markers": self.check_markers,
                "extrap_mm": f(self.extrap_mm),
                "lens": self.lens,
                "H_img_to_mm": None if self.H_img_to_mm is None else self.H_img_to_mm.tolist(),
                "H_mm_to_img": None if self.H_mm_to_img is None else self.H_mm_to_img.tolist()}


def _straight(corners: dict[int, np.ndarray], lens: dict[str, Any] | None) -> dict[int, np.ndarray]:
    if not lens:
        return corners
    return {i: lens_mod.undistort_px(c, lens).astype(np.float32) for i, c in corners.items()}


def _fit_lens(corners: dict[int, np.ndarray], setup: LadderSetup, lens: dict[str, Any] | None) -> Fit:
    """Fit on the straightened corners; the fit keeps the picture corners for drawing."""
    fit = fit_corners(_straight(corners, lens), setup)
    fit.corners = corners
    fit.lens = lens
    return fit


def fit_frame(frame: np.ndarray, setup: LadderSetup) -> Fit:
    return _fit_lens(detect_markers(frame, setup.dictionary), setup, setup.lens_for(frame))


def fit_frames(frames: list[np.ndarray], setup: LadderSetup) -> Fit:
    """Fit on the per-corner median of several frames: less detection noise than one frame, and a hand or the mouse
    covering a marker in a few frames does not matter (a marker counts when it is seen in at least half of them)."""
    seen: dict[int, list[np.ndarray]] = {}
    for fr in frames:
        for i, c in detect_markers(fr, setup.dictionary).items():
            seen.setdefault(i, []).append(c)
    need = max(1, (len(frames) + 1) // 2)
    corners = {i: np.median(np.stack(cs), axis=0) for i, cs in seen.items() if len(cs) >= need}
    fit = _fit_lens(corners, setup, setup.lens_for(frames[0]) if frames else None)
    fit.frames_used = len(frames)
    return fit


def _held_out_check(corners: dict[int, np.ndarray], known: dict[int, MarkerPos], used: list[int], size_mm: float) -> list[float]:
    """Corner errors (mm) of every marker lying between the others along the ladder, predicted from the others alone."""
    errs: list[float] = []
    if len(used) < 3:
        return errs
    for i in used:
        rest = [j for j in used if j != i]
        xs = [known[j].x_mm for j in rest]
        if not min(xs) < known[i].x_mm < max(xs):
            continue  # an end marker would be an extrapolation, not a fair check
        H, _ = cv2.findHomography(np.vstack([corners[j] for j in rest]),
                                  np.vstack([marker_plane_corners(known[j], size_mm) for j in rest]), 0)
        if H is None:
            continue
        pred = project(H, corners[i])
        errs += [float(e) for e in np.linalg.norm(pred - marker_plane_corners(known[i], size_mm), axis=1)]
    return errs


NOISE_PX = 0.4  # typical corner detection noise (pixels) the extrapolation estimate assumes
EXTRAP_WARN_MM = 1.0
EXTRAP_FAIL_MM = 3.0


def extrapolation_error_mm(img: np.ndarray, pln: np.ndarray, length_mm: float, trials: int = 40) -> float:
    """Reach of the markers: the corners are shaken by ``NOISE_PX`` and refitted; the result is how far (mm, 1 sigma)
    points along the ladder (both ends, the middle, 20 mm above and below the rung line) move. Markers only on one side
    of the ladder, or all in one corner, give a large value away from them; markers spread around the ladder a small one.
    It does not depend on how the markers are laid out, only on what they pin down."""
    probe = np.array([[x, y] for x in np.linspace(0.0, length_mm, 7) for y in (-20.0, 0.0, 20.0)])
    H0, _ = cv2.findHomography(img, pln, 0)
    if H0 is None:
        return math.nan
    ref = project(H0, project(np.linalg.inv(H0), probe))  # = probe; keeps the shape of the calculation below
    rng = np.random.default_rng(0)
    d2 = np.zeros(len(probe))
    n = 0
    Hi0 = np.linalg.inv(H0)
    for _ in range(trials):
        H, _ = cv2.findHomography(img + rng.normal(0.0, NOISE_PX, img.shape), pln, 0)
        if H is None:
            return math.inf
        # where the noisy fit puts the pixels that the true fit puts at the probe points
        d2 += np.sum((project(H, project(Hi0, probe)) - ref) ** 2, axis=1)
        n += 1
    return float(np.sqrt(np.max(d2 / max(1, n))))


def fit_corners(corners: dict[int, np.ndarray], setup: LadderSetup) -> Fit:
    known = {m.id: m for m in setup.markers}
    found = sorted(corners)
    used = [i for i in found if i in known]
    unknown = [i for i in found if i not in known]
    fit = Fit(False, "", found, used, unknown, corners=corners)
    if len(used) < 2:
        fit.message = ("nem találtam markert a képen" if not found else
                       f"csak {len(used)} ismert marker látszik; legalább 2 kell (3 vagy több a jobb), minél szétszórtabban")
        return fit
    img = np.vstack([corners[i] for i in used])
    pln = np.vstack([marker_plane_corners(known[i], setup.marker_size_mm) for i in used])
    H, mask = cv2.findHomography(img, pln, cv2.RANSAC, 2.0)
    if H is None:
        fit.message = "a markerekből nem számolható átváltás"
        return fit
    err = np.linalg.norm(project(H, img) - pln, axis=1)
    xs = [known[i].x_mm for i in used]
    span = max(xs) - min(xs)
    Hi = np.linalg.inv(H)
    probe = project(Hi, np.array([[min(xs), 0.0], [min(xs) + 10.0, 0.0]]))
    fit.H_img_to_mm, fit.H_mm_to_img = H, Hi
    fit.rms_mm = float(np.sqrt(np.mean(err ** 2)))
    fit.max_err_mm = float(err.max())
    fit.px_per_mm = float(np.linalg.norm(probe[1] - probe[0]) / 10.0)
    fit.span_mm = float(span)
    held = _held_out_check(corners, known, used, setup.marker_size_mm)
    if held:
        fit.check_rms_mm = float(np.sqrt(np.mean(np.square(held))))
        fit.check_max_mm = float(max(held))
        fit.check_markers = len(held) // 4
    length = float(setup.model.get("metadata", {}).get("length_mm", 530.0))
    fit.extrap_mm = extrapolation_error_mm(img, pln, length)
    ex = f"{fit.extrap_mm:.1f}".replace(".", ",")
    if fit.rms_mm > 1.5:
        fit.message = f"pontatlan illesztés ({fit.rms_mm:.1f} mm): ellenőrizd a markerek bemért helyét".replace(".", ",", 1)
    elif fit.extrap_mm > EXTRAP_FAIL_MM:
        fit.message = (f"a markerek elrendezése nem tartja meg az egész létrát (a létra mentén akár {ex} mm bizonytalanság): "
                       "tegyél további markert a létra távolabbi részeihez, vagy távolítsd el egymástól a markereket")
    elif fit.extrap_mm > EXTRAP_WARN_MM or span < 0.5 * length:
        fit.ok = True
        fit.message = f"a markerek a létra egy részéhez közelebb vannak; a távoli fokoknál pontatlanabb lehet (kb. {ex} mm)"
    else:
        fit.ok = True
        fit.message = "rendben"
    return fit


def draw_overlay(frame: np.ndarray, fit: Fit, setup: LadderSetup) -> np.ndarray:
    out = frame.copy()
    scale = max(1.0, out.shape[1] / 1280.0)
    th = max(1, int(round(2 * scale)))
    known = {m.id for m in setup.markers}
    for i, c in fit.corners.items():
        col = (190, 192, 91) if i in known else (80, 80, 230)  # teal (BGR) = used, red = not in the layout
        cv2.polylines(out, [c.astype(np.int32)], True, col, th, cv2.LINE_AA)
        cv2.putText(out, f"ID {i}", tuple(int(v) for v in c[0] + np.array([0, -6 * scale])), cv2.FONT_HERSHEY_SIMPLEX,
                    0.6 * scale, col, th, cv2.LINE_AA)
    if fit.H_mm_to_img is not None and not fit.ok:
        # a fit that does not hold (markers measured wrongly) would draw the rungs skewed across the picture; say so instead
        cv2.putText(out, "A markerek bemert helye nem egyezik: a fokok nem rajzolhatok", (int(20 * scale), int(40 * scale)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8 * scale, (80, 80, 230), th, cv2.LINE_AA)
    elif fit.H_mm_to_img is not None:
        rungs = setup.model.get("rungs", [])
        length = float(setup.model.get("metadata", {}).get("length_mm", 530.0))

        def to_img(pts_mm: np.ndarray) -> np.ndarray:  # with a lens profile the straight ladder is bent like the picture
            return lens_mod.distort_px(project(fit.H_mm_to_img, pts_mm), fit.lens).astype(np.int32)

        line = to_img(np.column_stack([np.linspace(0.0, length, 41), np.zeros(41)]))
        cv2.polylines(out, [line.reshape(-1, 1, 2)], False, (255, 255, 255), th, cv2.LINE_AA)
        for r in rungs:
            x = float(r["x_mm"])
            seg = to_img(np.array([[x, -6.0], [x, 6.0]]))
            cv2.line(out, tuple(seg[0]), tuple(seg[1]), (190, 192, 91), th + 1, cv2.LINE_AA)
    return out


def encode_jpeg(img: np.ndarray, max_w: int = 1280, quality: int = 85) -> bytes:
    if img.shape[1] > max_w:
        f = max_w / img.shape[1]
        img = cv2.resize(img, (max_w, int(round(img.shape[0] * f))), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError("a kép nem kódolható")
    return buf.tobytes()


# ---------------------------------------------------------------------------------------- drift, QR
def check_drift(path: Path, setup: LadderSetup, ref: Fit, samples: int = 12) -> dict[str, Any]:
    """Marker centres across the recording, in mm relative to the reference fit; > 2 mm = the camera moved."""
    info = video_info(path)
    dur = info["duration_s"] or 0.0
    if ref.H_img_to_mm is None or dur <= 0:
        return {"ok": False, "message": "előbb kell egy sikeres bemérés", "samples": []}
    known = {m.id: m for m in setup.markers}
    rows = []
    for k in range(samples):
        t = dur * (k + 0.5) / samples
        try:
            frame, _ = read_frame(path, t)
        except ValueError:
            continue
        corners = _straight(detect_markers(frame, setup.dictionary), ref.lens)
        shifts = []
        for i, c in corners.items():
            if i in known:
                centre_mm = project(ref.H_img_to_mm, c.mean(axis=0, keepdims=True))[0]
                shifts.append(float(np.hypot(centre_mm[0] - known[i].x_mm, centre_mm[1] - known[i].y_mm)))
        rows.append({"t_s": round(t, 2), "markers": len(shifts), "max_shift_mm": round(max(shifts), 2) if shifts else None})
    seen = [r["max_shift_mm"] for r in rows if r["max_shift_mm"] is not None]
    worst = max(seen) if seen else None
    base = ref.max_err_mm if not math.isnan(ref.max_err_mm) else 0.0
    moved = worst is not None and worst > base + 2.0
    w = f"{worst:.1f}".replace(".", ",") if worst is not None else ""
    msg = ("nem láttam markert a mintavételi pontokon" if worst is None else
           (f"a kamera elmozdult: legfeljebb {w} mm. Az elemzés a felvétel álló szakaszait külön átváltással számolja, ha "
            "a markerek a videóban is látszanak" if moved else f"a kamera stabil (legfeljebb {w} mm eltérés)"))
    return {"ok": worst is not None and not moved, "moved": moved, "max_shift_mm": worst, "message": msg, "samples": rows}


# ladder points whose apparent movement tells whether the camera moved: both ends and the middle, on the rung line and
# 50 mm above it
def _ladder_probe_mm(setup: LadderSetup) -> np.ndarray:
    length = float(setup.model.get("metadata", {}).get("length_mm", 530.0))
    return np.array([[x, y] for x in (0.0, 0.5 * length, length) for y in (0.0, -50.0)], float)


def ladder_shift_mm(a: Fit, b: Fit, setup: LadderSetup) -> float:
    """How far (mm, at most over the probe points) the ladder seen by fit ``b`` lies from where fit ``a`` puts it."""
    pts = _ladder_probe_mm(setup)
    back = project(a.H_img_to_mm, project(b.H_mm_to_img, pts))
    return float(np.max(np.linalg.norm(back - pts, axis=1)))


def _move_time(path: Path, setup: LadderSetup, before: Fit, lo: float, hi: float, move_mm: float,
               precision_s: float = 0.1) -> float:
    """When the camera moved between ``lo`` (still as ``before``) and ``hi`` (moved): halving the interval on single
    frames until it is shorter than ``precision_s`` (or the markers are not seen)."""
    while hi - lo > precision_s:
        mid = (lo + hi) / 2.0
        try:
            frame, _ = read_frame(path, mid)
        except ValueError:
            break
        fit = fit_frame(frame, setup)
        if not fit.ok or fit.H_img_to_mm is None:
            break
        if ladder_shift_mm(before, fit, setup) > move_mm:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2.0


def fit_segments(path: Path, setup: LadderSetup, step_s: float = 2.0, max_probes: int = 30, count: int = 3,
                 move_mm: float = 2.0) -> list[dict[str, Any]]:
    """Camera-motion compensation: the recording is cut where the ladder's markers show that the camera moved by more
    than ``move_mm``, and every piece gets its own homography. Returns the pieces ([{t0, H_img_to_mm, H_mm_to_img,
    rms_mm}], the first from 0 s), or an empty list when the camera stayed still (one homography is enough) or the
    markers were not seen. A piece starts halfway between the last probe before the move and the first one after it."""
    try:
        dur = float(video_info(path)["duration_s"] or 0.0)
    except ValueError:
        return []
    if dur <= 0:
        return []
    n = int(min(max_probes, max(2, dur // step_s)))
    segs: list[dict[str, Any]] = []
    cur: Fit | None = None
    last_t = 0.0
    for k in range(n):
        t = dur * (k + 0.5) / n
        try:
            frames, _ = read_frames(path, t, count=count)
        except ValueError:
            continue
        fit = fit_frames(frames, setup)
        if not fit.ok or fit.rms_mm > 1.5 or fit.H_img_to_mm is None:
            continue
        if cur is None or ladder_shift_mm(cur, fit, setup) > move_mm:
            t0 = 0.0 if cur is None else _move_time(path, setup, cur, last_t, t, move_mm)
            segs.append({"t0": round(t0, 3), "fit": fit})
            cur = fit
        elif fit.rms_mm < segs[-1]["fit"].rms_mm:
            segs[-1]["fit"] = fit  # the best fit of the piece stands for it (the reference stays the first one)
        last_t = t
    if len(segs) < 2:
        return []
    return [{"t0": s["t0"], "H_img_to_mm": s["fit"].H_img_to_mm.tolist(), "H_mm_to_img": s["fit"].H_mm_to_img.tolist(),
             "rms_mm": round(float(s["fit"].rms_mm), 2)} for s in segs]


def homography_at(cal: dict[str, Any], t: float | None, key: str = "H_img_to_mm") -> Any:
    """The homography of a calibration for video time ``t``: that of the camera-motion piece holding ``t`` if there are
    pieces, else the single one."""
    segs = cal.get("segments") or []
    if t is not None and segs:
        best = segs[0]
        for s in segs:
            if float(s["t0"]) <= t:
                best = s
        return best[key]
    return cal.get(key)


def scan_id_card(path: Path, seconds: float = 10.0, step_s: float = 0.5) -> dict[str, Any]:
    """Look for an MKS ID card QR code in the first seconds of the recording."""
    det = cv2.QRCodeDetector()
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        return {"found": False}
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0) or 30.0
        stride = max(1, int(round(step_s * fps)))
        last = int(seconds * fps)
        idx = 0
        while idx <= last:
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if not ok:
                break
            for img in (frame, cv2.resize(frame, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)):
                text, _, _ = det.detectAndDecode(img)
                card = parse_card_payload(text) if text else None
                if card is not None:
                    return {"found": True, "t_s": round(idx / fps, 2), "card": card.__dict__}
            idx += stride
    finally:
        cap.release()
    return {"found": False}


def save_calibration(folder: Path, video: dict[str, Any], t_s: float, frame_idx: int, fit: Fit, setup: LadderSetup,
                     drift: dict[str, Any] | None = None, card: Card | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    stem = Path(video["name"]).stem
    out = folder / f"{stem}.json"
    data = {
        "kind": "mousekinetics.calibration", "version": 1, "created": dt.datetime.now().isoformat(timespec="seconds"),
        "video": video, "frame_index": frame_idx, "t_s": round(t_s, 3),
        "plane": "mm on the camera-facing side; x along the ladder, y downward, y=0 = rung line",
        "setup": setup.to_json(), "ladder_model": setup.model.get("metadata", {}),
        "fit": fit.summary(), "drift": drift, "id_card": card.__dict__ if card else None,
    }
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return out
