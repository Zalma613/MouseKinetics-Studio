"""Lens distortion: a one-time calibration per camera from a video of a printed ChArUco board.

Phone and action-camera lenses bend straight lines, most near the edge of the picture. The ladder homography assumes
a straight-line (pinhole) camera, so with a bent picture the far rungs and the gates come out a few mm off. Here the
lens is measured once (OpenCV's radial + tangential model, k1 k2 p1 p2), and from then on every marker corner and
every tracked point is straightened before the homography (``undistort_px``), and points drawn back on the picture
are bent again (``distort_px``).

A profile belongs to one camera at one frame size; the project keeps one profile per frame size in
``kalibracio/lencse/profilok.json``, and a video uses the profile of its own frame size.
"""

from __future__ import annotations

import datetime as dt
import io
import json
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np

from ...core.fsutil import atomic_write_text
from ...core.videocount import frame_count

LENS_DIR = "lencse"
PROFILE_FILE = "profilok.json"
# 7 x 5 squares of 30 mm fit an A4 sheet in landscape; another dictionary than the ladder markers', so a board in
# the picture is never taken for a ladder marker
BOARD = {"squares_x": 7, "squares_y": 5, "square_mm": 30.0, "marker_mm": 22.0, "dictionary": "DICT_5X5_100"}
MIN_FRAMES = 8
MIN_CORNERS = 8
MAX_FRAMES = 40


def board() -> Any:
    d = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, BOARD["dictionary"]))
    return cv2.aruco.CharucoBoard((BOARD["squares_x"], BOARD["squares_y"]), BOARD["square_mm"], BOARD["marker_mm"], d)


def board_pdf() -> bytes:
    """The printable board on an A4 sheet (landscape), with a 50 mm scale to check the print size."""
    from reportlab.lib.pagesizes import A4, landscape  # noqa: PLC0415
    from reportlab.lib.units import mm  # noqa: PLC0415
    from reportlab.lib.utils import ImageReader  # noqa: PLC0415
    from reportlab.pdfgen import canvas  # noqa: PLC0415

    from ..prep.pdfkit import BOLD, REG, register_fonts  # noqa: PLC0415

    w_mm = BOARD["squares_x"] * BOARD["square_mm"]
    h_mm = BOARD["squares_y"] * BOARD["square_mm"]
    img = board().generateImage((int(w_mm * 10), int(h_mm * 10)), marginSize=0, borderBits=1)
    ok, png = cv2.imencode(".png", img)
    if not ok:
        raise RuntimeError("a tábla képe nem készíthető el")
    register_fonts()
    buf = io.BytesIO()
    pw, ph = landscape(A4)
    cv = canvas.Canvas(buf, pagesize=(pw, ph))
    cv.setTitle("ChArUco lens board")
    x0 = (pw - w_mm * mm) / 2
    y0 = 22 * mm
    cv.drawImage(ImageReader(io.BytesIO(png.tobytes())), x0, y0, w_mm * mm, h_mm * mm)
    cv.setFont(BOLD, 11)
    cv.drawString(x0, ph - 12 * mm, "ChArUco lens board")
    cv.setFont(REG, 8)
    cv.drawString(x0, ph - 17 * mm, f"{BOARD['squares_x']} x {BOARD['squares_y']} squares, {BOARD['square_mm']:g} mm, "
                  f"{BOARD['dictionary']} · Print 100%, keep it flat (glue it on card)")
    y = 12 * mm
    cv.setLineWidth(0.8)
    cv.line(x0, y, x0 + 50 * mm, y)
    for t in range(0, 51, 10):
        cv.line(x0 + t * mm, y - 1.5 * mm, x0 + t * mm, y + 1.5 * mm)
    cv.drawString(x0 + 53 * mm, y - 1.2 * mm, "<- 50 mm check")
    cv.showPage()
    cv.save()
    return buf.getvalue()


def _detect(det: Any, b: Any, frame: np.ndarray) -> Optional[tuple[np.ndarray, np.ndarray]]:
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    ch_corners, ch_ids, _, _ = det.detectBoard(gray)
    if ch_ids is None or len(ch_ids) < MIN_CORNERS:
        return None
    obj, img = b.matchImagePoints(ch_corners, ch_ids)
    if obj is None or len(obj) < MIN_CORNERS:
        return None
    return obj.reshape(-1, 3).astype(np.float32), img.reshape(-1, 2).astype(np.float32)


def _max_correction_px(K: np.ndarray, dist: np.ndarray, w: int, h: int) -> float:
    """How far the correction moves a point at most, along the edge of the picture."""
    xs = np.linspace(0, w - 1, 17)
    ys = np.linspace(0, h - 1, 11)
    edge = np.array([[x, y] for x in xs for y in (0, h - 1)] + [[x, y] for y in ys for x in (0, w - 1)], np.float64)
    und = cv2.undistortPoints(edge.reshape(-1, 1, 2), K, dist, P=K).reshape(-1, 2)
    return float(np.max(np.linalg.norm(und - edge, axis=1)))


def calibrate_video(path: Path, samples: int = 120) -> dict[str, Any]:
    """Measures the lens from a video of the board shown in many positions and angles (tilted, near the edges and
    corners of the picture). Raises ValueError when the board is not seen in enough frames."""
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise ValueError(f"a videó nem nyitható meg: {Path(path).name}")
    b = board()
    det = cv2.aruco.CharucoDetector(b)
    views: list[tuple[np.ndarray, np.ndarray]] = []
    try:
        n = frame_count(path)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        idxs = sorted({int(i) for i in np.linspace(0, max(0, n - 1), min(samples, max(1, n)))})
        for i in idxs:
            cap.set(cv2.CAP_PROP_POS_FRAMES, i)
            ok, frame = cap.read()
            if not ok:
                continue
            hit = _detect(det, b, frame)
            if hit is not None:
                views.append(hit)
    finally:
        cap.release()
    if len(views) < MIN_FRAMES:
        raise ValueError(f"a tábla csak {len(views)} képkockán látszott jól; legalább {MIN_FRAMES} kell. Mozgasd lassabban "
                         "a táblát, döntsd meg, és vidd a kép széleire és sarkaiba is")
    if len(views) > MAX_FRAMES:
        keep = np.linspace(0, len(views) - 1, MAX_FRAMES).round().astype(int)
        views = [views[k] for k in keep]
    obj = [v[0] for v in views]
    img = [v[1] for v in views]
    rms, K, dist, _, _ = cv2.calibrateCamera(obj, img, (w, h), None, None, flags=cv2.CALIB_FIX_K3)
    dist = np.asarray(dist, float).reshape(-1)[:5]
    return {"width": w, "height": h, "K": np.asarray(K, float).tolist(), "dist": dist.tolist(), "rms_px": round(float(rms), 3),
            "frames": len(views), "max_correction_px": round(_max_correction_px(np.asarray(K, float), dist, w, h), 1),
            "video": Path(path).name, "created": dt.datetime.now().isoformat(timespec="seconds")}


# ------------------------------------------------------------------------------------------- profiles
def _file(calib_dir: Path) -> Path:
    return calib_dir / LENS_DIR / PROFILE_FILE


def load(calib_dir: Path) -> list[dict[str, Any]]:
    try:
        d = json.loads(_file(calib_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [p for p in d.get("profiles", []) if isinstance(p, dict) and p.get("K") and p.get("dist")]


def save(calib_dir: Path, profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Adds the profile; it replaces the one of the same frame size."""
    profiles = [p for p in load(calib_dir) if (p.get("width"), p.get("height")) != (profile["width"], profile["height"])]
    profiles.append(profile)
    f = _file(calib_dir)
    f.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(f, json.dumps({"profiles": profiles}, ensure_ascii=False, indent=2))
    return profiles


def remove(calib_dir: Path, width: int, height: int) -> list[dict[str, Any]]:
    profiles = [p for p in load(calib_dir) if (p.get("width"), p.get("height")) != (width, height)]
    f = _file(calib_dir)
    if profiles:
        atomic_write_text(f, json.dumps({"profiles": profiles}, ensure_ascii=False, indent=2))
    else:
        f.unlink(missing_ok=True)
    return profiles


def for_size(profiles: list[dict[str, Any]], width: int, height: int) -> Optional[dict[str, Any]]:
    for p in profiles:
        if (int(p.get("width") or 0), int(p.get("height") or 0)) == (int(width), int(height)):
            return p
    return None


def compact(profile: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """What a calibration result carries along: enough to straighten and bend points."""
    if not profile:
        return None
    return {"K": profile["K"], "dist": profile["dist"], "width": profile["width"], "height": profile["height"]}


# ------------------------------------------------------------------------------------------- points
def undistort_px(pts: Any, lens: Optional[dict[str, Any]]) -> np.ndarray:
    """Picture pixels -> straightened pixels (same camera matrix); unchanged without a profile."""
    a = np.asarray(pts, np.float64).reshape(-1, 2)
    if not lens or not len(a):
        return a
    K = np.asarray(lens["K"], np.float64)
    return cv2.undistortPoints(a.reshape(-1, 1, 2), K, np.asarray(lens["dist"], np.float64), P=K).reshape(-1, 2)


def distort_px(pts: Any, lens: Optional[dict[str, Any]]) -> np.ndarray:
    """Straightened pixels -> picture pixels (for drawing on the frame)."""
    a = np.asarray(pts, np.float64).reshape(-1, 2)
    if not lens or not len(a):
        return a
    K = np.asarray(lens["K"], np.float64)
    norm = np.column_stack([(a[:, 0] - K[0, 2]) / K[0, 0], (a[:, 1] - K[1, 2]) / K[1, 1], np.ones(len(a))])
    out, _ = cv2.projectPoints(norm, np.zeros(3), np.zeros(3), K, np.asarray(lens["dist"], np.float64))
    return out.reshape(-1, 2)
