#!/usr/bin/env python3
"""Body position of the mouse in every frame using the MouseAnalyzer engines.

Runs under the analysis engine's Python (never imports ``mousekinetics``) so it can reuse:
- **Static-camera ladder** (``MouseTracker``): adaptive/calibrated ROI + thresholds, elastic rung-sag
  compensation, global experimenter-occlusion filtering, Kalman prediction, biological skin chromaticity,
  9-keypoint anatomical silhouette fitting, and per-frame Stage-2 RoI Zoom (``imgsz=320``) + wide-ROI tiling.
- **Moving-camera ladder** (``moving_camera_engine``): automatic interlace detection & blend deinterlacing,
  dynamic ladder-rail estimator, chromatic/glove rejection, Stage-2 RoI Zoom refinement, and anatomical fallback.
- **Hotpad top-view** (``hotpad_engine``): empty-plate background, plate ROI, hand/mouse presence scan,
  mouse-centered crop + full-plate fallback with ``hotpad_pose_ai.pt`` (8 top-view keypoints).

Post-processing across all modes rejects isolated single-frame spikes/teleports, bridges short gaps (<= 83 ms,
5 frames at 60 fps) linearly at low confidence, and applies gentle Savitzky-Golay smoothing (83 ms window, polyorder=2)
unless disabled; both are set in time, so recordings of any frame rate are treated alike.
"""

from __future__ import annotations

import logging

import argparse
import csv
import json
import math
import os
import sys
from typing import Any, Optional

import cv2
import numpy as np

log = logging.getLogger(__name__)

LADDER_POINTS = ["orr", "fej", "vall", "mellso_mancs", "gerinc", "csipo", "hatso_mancs", "farokto", "farokvég"]
LADDER_ENGINE_KEYS = [
    "nose_pt", "head_pt", "shoulder_pt", "fore_paw_pt",
    "spine_mid", "hip_pt", "hind_paw_pt", "tail_base", "tail_tip",
]
HOTPAD_POINTS = ["orr", "bal_ful", "jobb_ful", "nyak", "hat_kozep", "bal_csipo", "jobb_csipo", "farokto"]
HOTPAD_FLIP_PAIRS = ((1, 2), (5, 6))
POINTS = LADDER_POINTS  # backward-compatible alias


class _DummyVar:
    """Minimal stand-in for tkinter BooleanVar when running MouseTracker headlessly."""

    def __init__(self, value: Any) -> None:
        self._v = value

    def get(self) -> Any:
        return self._v


def _detect_device() -> str:
    try:
        import torch  # noqa: PLC0415

        if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            return "mps"
        if torch.cuda.is_available():
            return "cuda:0"
    except Exception:
        log.debug("could not query torch for an accelerator, using the CPU", exc_info=True)
    return "cpu"


def _infer_engine_dir(explicit: str, model_path: str) -> str:
    if explicit and os.path.isdir(explicit):
        return os.path.abspath(explicit)
    parent = os.path.dirname(os.path.abspath(model_path))
    if os.path.basename(parent) == "assets":
        cand = os.path.dirname(parent)
        if os.path.isdir(cand):
            return cand
    return parent


def _load_engine_module(engine_dir: str, name: str) -> Any:
    if engine_dir and engine_dir not in sys.path:
        sys.path.insert(0, engine_dir)
    return __import__(name)


def _parse_roi(roi_str: str, width: int, height: int) -> Optional[tuple[int, int, int, int]]:
    if not roi_str:
        return None
    parts = [int(float(v)) for v in roi_str.split(",")]
    if len(parts) != 4:
        return None
    x, y, w, h = parts
    rx = max(0, min(width - 10, x))
    ry = max(0, min(height - 10, y))
    rw = max(10, min(width - rx, w))
    rh = max(10, min(height - ry, h))
    return (rx, ry, rw, rh)


def _parse_calib_params(raw: str) -> dict[str, int]:
    if not raw:
        return {}
    try:
        d = json.loads(raw)
        return {k: int(v) for k, v in d.items() if k in ("dark_t", "diff_t", "ladder_t", "fault_pct")}
    except (ValueError, TypeError):
        return {}


def _resample_contour(cnt: np.ndarray, max_pts: int = 24) -> list[list[float]]:
    """Simplify or uniformly resample a closed OpenCV contour to at most ``max_pts`` vertices."""
    pts = np.asarray(cnt, dtype=np.float64).reshape(-1, 2)
    if len(pts) < 4:
        return []
    perim = float(cv2.arcLength(pts.astype(np.float32), True))
    if perim > 1.0:
        approx = cv2.approxPolyDP(pts.astype(np.float32), max(1.2, 0.008 * perim), True).reshape(-1, 2)
        if len(approx) >= 6:
            pts = approx.astype(np.float64)
    if len(pts) > max_pts:
        idx = np.linspace(0, len(pts) - 1, num=max_pts, dtype=int)
        pts = pts[idx]
    if len(pts) < 4:
        return []
    return [[round(float(x), 1), round(float(y), 1)] for x, y in pts]


def _extract_mask_contour(
    mask: Optional[np.ndarray], ox: float = 0.0, oy: float = 0.0, max_pts: int = 24, min_area: float = 180.0
) -> Optional[list[list[float]]]:
    """Extract the largest foreground mouse contour from a binary mask, shifted by ``(ox, oy)``."""
    if mask is None or mask.size == 0:
        return None
    bin_mask = (mask > 0).astype(np.uint8) * 255
    found = cv2.findContours(bin_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cnts = found[0] if len(found) == 2 else found[1]
    if not cnts:
        return None
    best = max(cnts, key=cv2.contourArea)
    if float(cv2.contourArea(best)) < min_area:
        return None
    pts = _resample_contour(best, max_pts=max_pts)
    if not pts:
        return None
    if ox or oy:
        return [[round(p[0] + float(ox), 1), round(p[1] + float(oy), 1)] for p in pts]
    return pts


def _extract_bbox_contour(
    frame_or_gray: np.ndarray,
    bbox: Optional[tuple[int, int, int, int]],
    bg_bgr: Optional[np.ndarray] = None,
    max_pts: int = 24,
) -> Optional[list[list[float]]]:
    """Extract a mouse contour inside ``bbox`` via background diff (hotpad) or inverted Otsu (ladder)."""
    if frame_or_gray is None or bbox is None or len(bbox) < 4:
        return None
    H, W = frame_or_gray.shape[:2]
    bx, by, bw, bh = (int(round(v)) for v in bbox[:4])
    if bw < 8 or bh < 8:
        return None
    pad = max(6, int(round(0.08 * max(bw, bh))))
    x0 = max(0, bx - pad)
    y0 = max(0, by - pad)
    x1 = min(W, bx + bw + pad)
    y1 = min(H, by + bh + pad)
    if (x1 - x0) < 8 or (y1 - y0) < 8:
        return None
    roi = frame_or_gray[y0:y1, x0:x1]
    if bg_bgr is not None and bg_bgr.shape[:2] == frame_or_gray.shape[:2]:
        diff = cv2.absdiff(roi, bg_bgr[y0:y1, x0:x1])
        diff_g = cv2.cvtColor(diff, cv2.COLOR_BGR2GRAY) if diff.ndim == 3 else diff
        diff_g = cv2.GaussianBlur(diff_g, (5, 5), 0)
        _, mask = cv2.threshold(diff_g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    else:
        g = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY) if roi.ndim == 3 else roi
        g = cv2.GaussianBlur(g, (5, 5), 0)
        _, mask = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    k = np.ones((3, 3), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, k, iterations=1)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, k, iterations=1)
    return _extract_mask_contour(mask, ox=float(x0), oy=float(y0), max_pts=max_pts)


def _write_contour_sidecar(
    out_csv: str, first_frame: int, contours: list[Optional[list[list[float]]]]
) -> None:
    """Write ``testhelyzet_kontur.json`` next to ``out_csv`` if any contour was captured."""
    if not contours or not any(c is not None for c in contours):
        return
    cpath = os.path.join(os.path.dirname(os.path.abspath(out_csv)), "testhelyzet_kontur.json")
    tmp = cpath + ".tmp"
    payload = {"first_frame": int(first_frame), "contours": contours}
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, separators=(",", ":"))
    os.replace(tmp, cpath)


def _parse_intervals(raw: str, fps: float, first: int, last: int) -> list[tuple[int, int]]:
    """Parses JSON [[t0, t1], ...] into sorted, merged frame intervals inside [first, last]."""
    if not raw:
        return [(first, last)]
    try:
        items = json.loads(raw)
    except (ValueError, TypeError):
        return [(first, last)]
    segs: list[tuple[int, int]] = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, (list, tuple)) or len(it) < 2:
            continue
        a = max(first, int(math.floor(float(it[0]) * fps)))
        b = min(last, int(math.ceil(float(it[1]) * fps)))
        if b >= a:
            segs.append((a, b))
    if not segs:
        return [(first, last)]
    segs.sort()
    merged = [segs[0]]
    for a, b in segs[1:]:
        if a <= merged[-1][1] + 5:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


class _SequentialVideoReader:
    """Frame-exact sequential video reader using grab()/read() from frame 0 with monotonic PTS fallback."""

    def __init__(self, video_path: str, fps: float) -> None:
        self._cap = cv2.VideoCapture(video_path)
        self.fps = fps if fps and fps > 0 else 30.0
        self.pos = 0
        self._t0_ms: Optional[float] = None
        self._last_t = -1.0
        self._pos_msec_ok = True

    def _sample_time(self, frame_idx: int) -> float:
        ms = float(self._cap.get(cv2.CAP_PROP_POS_MSEC) or 0.0)
        if frame_idx == 0:
            self._t0_ms = ms
            self._last_t = 0.0
            return 0.0
        if self._pos_msec_ok and self._t0_ms is not None and math.isfinite(ms):
            t = (ms - self._t0_ms) / 1000.0
            if t > self._last_t + 1e-4 and t <= (frame_idx + 5) / max(1.0, self.fps * 0.25):
                self._last_t = t
                return t
            self._pos_msec_ok = False
        return frame_idx / self.fps

    def skip_to(self, target_idx: int) -> list[tuple[int, float]]:
        skipped: list[tuple[int, float]] = []
        while self.pos < target_idx:
            if not self._cap.grab():
                break
            fi = self.pos
            t_sec = self._sample_time(fi)
            self.pos += 1
            skipped.append((fi, t_sec))
        return skipped

    def read_frame(self) -> tuple[bool, int, float, Optional[np.ndarray]]:
        ok, frame = self._cap.read()
        if not ok or frame is None:
            return False, self.pos, 0.0, None
        fi = self.pos
        t_sec = self._sample_time(fi)
        self.pos += 1
        return True, fi, t_sec, frame

    def release(self) -> None:
        self._cap.release()


def _write_moving_mm_sidecar(
    out_csv: str,
    reg_path: str,
    events_path: str,
    frame_ids: list[int],
    fps: float,
    W: int,
    seg_records: list[Optional[tuple[int, float, float, Optional[float]]]],
    engine_dir: str,
) -> None:
    """Writes ``testhelyzet_mm.json`` aligning per-frame odometry to ``*_ladder_registration.json``."""
    if not reg_path or not os.path.isfile(reg_path):
        return
    try:
        with open(reg_path, encoding="utf-8") as fh:
            reg = json.load(fh)
        if not reg.get("valid") or not reg.get("alpha"):
            return
        lg = _load_engine_module(engine_dir, "ladder_geometry")
    except Exception:  # noqa: BLE001 - the mm alignment is an extra output
        log.warning("body position in mm not written: the ladder registration %s could not be used", reg_path, exc_info=True)
        return

    # Read START / CEL / HIBA mm anchors from *_letra_hibak.csv if present
    anchors: list[tuple[float, float]] = []
    if events_path and os.path.isfile(events_path):
        try:
            with open(events_path, encoding="utf-8-sig", newline="") as fh:
                sample = fh.read(4096)
                fh.seek(0)
                delim = ";" if sample.count(";") >= sample.count(",") else ","
                for r in csv.DictReader(fh, delimiter=delim):
                    kind = (r.get("Esemeny") or "").upper()
                    t_s = float(str(r.get("Video_Ido_mp") or "nan").replace(",", "."))
                    if not math.isfinite(t_s):
                        continue
                    if kind == "START":
                        anchors.append((t_s, float(reg["start_gate_x_mm"])))
                    elif kind == "CEL":
                        anchors.append((t_s, float(reg["end_gate_x_mm"])))
                    elif kind == "HIBA" and r.get("Pozicio_mm"):
                        anchors.append((t_s, float(str(r["Pozicio_mm"]).replace(",", "."))))
        except Exception:  # noqa: BLE001 - the anchors only refine the alignment
            log.warning("the START/GOAL/fault anchors in %s could not be read: the mm alignment goes without them", events_path,
                        exc_info=True)
            anchors = []

    first = frame_ids[0] if frame_ids else 0
    by_seg: dict[int, list[int]] = {}
    for i, rec in enumerate(seg_records):
        if rec is not None:
            by_seg.setdefault(rec[0], []).append(i)

    seg_du: dict[int, float] = {}
    for seg_id, idxs in by_seg.items():
        deltas: list[float] = []
        if anchors:
            t_lo = frame_ids[idxs[0]] / fps - 0.5
            t_hi = frame_ids[idxs[-1]] / fps + 0.5
            for t_a, x_mm in anchors:
                if not (t_lo <= t_a <= t_hi):
                    continue
                target_fi = int(round(t_a * fps))
                best_i = min(
                    (j for j in idxs if seg_records[j] is not None and seg_records[j][3] is not None),
                    key=lambda j: abs(frame_ids[j] - target_fi),
                    default=None,
                )
                if best_i is not None and abs(frame_ids[best_i] - target_fi) <= max(4, int(fps * 0.4)):
                    _, ox_s_rel, _, mx_px = seg_records[best_i]  # type: ignore[misc]
                    u_target = float(lg.x_mm_to_u_s(reg, x_mm))
                    deltas.append(u_target - (ox_s_rel + 0.5 * float(mx_px)))
        if deltas:
            seg_du[seg_id] = float(np.median(deltas))
        else:
            valid_ox = [seg_records[j][1] for j in idxs if seg_records[j] is not None]
            med_ox = float(np.median(valid_ox)) if valid_ox else 0.0
            seg_du[seg_id] = float(reg.get("u_c_s", 0.0)) - (med_ox + 0.25 * float(W))

    frame_mm: list[Optional[list[float]]] = []
    for rec in seg_records:
        if rec is None:
            frame_mm.append(None)
            continue
        seg_id, ox_s_rel, rail_y, _ = rec
        u_mid = ox_s_rel + seg_du.get(seg_id, 0.0) + 0.25 * float(W)
        x_center = float(lg.u_s_to_x_mm(reg, u_mid))
        x_plus = float(lg.u_s_to_x_mm(reg, u_mid + 50.0))
        x_scale = (x_plus - x_center) / 100.0
        px_per_mm = max(0.2, float(lg.local_px_per_mm_1x(reg, u_mid)))
        frame_mm.append([round(x_center, 2), round(x_scale, 5), round(rail_y, 1), round(px_per_mm, 3)])

    mm_path = os.path.join(os.path.dirname(os.path.abspath(out_csv)), "testhelyzet_mm.json")
    tmp = mm_path + ".tmp"
    payload = {
        "first_frame": first,
        "width": W,
        "start_gate_mm": reg.get("start_gate_x_mm"),
        "end_gate_mm": reg.get("end_gate_x_mm"),
        "rungs": reg.get("rungs") or [],
        "source": "moving-camera registration",
        "frame_mm": frame_mm,
    }
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False)
    os.replace(tmp, mm_path)


def _roi_zoom_crop(
    img_bgr: np.ndarray,
    bbox_xywh: tuple[float, float, float, float],
    pad_w_frac: float = 0.65,
    pad_top_frac: float = 0.50,
    pad_bot_frac: float = 0.80,
    min_pad_w: int = 56,
    min_pad_top: int = 36,
    min_pad_bot: int = 56,
) -> tuple[Optional[np.ndarray], tuple[int, int]]:
    ih, iw = img_bgr.shape[:2]
    px, py, pw, ph = [float(v) for v in bbox_xywh[:4]]
    if pw < 18 or ph < 12:
        return None, (0, 0)
    pad_w = max(min_pad_w, int(round(pw * pad_w_frac)))
    pad_top = max(min_pad_top, int(round(ph * pad_top_frac)))
    pad_bot = max(min_pad_bot, int(round(ph * pad_bot_frac)))
    cx1 = max(0, int(round(px)) - pad_w)
    cy1 = max(0, int(round(py)) - pad_top)
    cx2 = min(iw, int(round(px + pw)) + pad_w)
    cy2 = min(ih, int(round(py + ph)) + pad_bot)
    sub = img_bgr[cy1:cy2, cx1:cx2]
    if sub.shape[0] < 32 or sub.shape[1] < 40:
        return None, (0, 0)
    return sub, (cx1, cy1)


def _extract_yolo_pose_best(
    res: Any,
    offset: tuple[int, int],
    n_pts: int,
    max_w: int,
    max_h: int,
) -> tuple[Optional[tuple[int, int, int, int]], float, Optional[np.ndarray]]:
    """Extract best box (x, y, w, h), box_conf, and (n_pts, 3) float keypoints in target image coords."""
    if res is None or res.boxes is None or len(res.boxes) == 0:
        return None, 0.0, None
    boxes = res.boxes.xyxy.cpu().numpy()
    confs = res.boxes.conf.cpu().numpy() if res.boxes.conf is not None else np.ones(len(boxes), dtype=np.float32)
    best_i = -1
    best_score = -1.0
    for i, box in enumerate(boxes):
        x1, y1, x2, y2 = [float(v) for v in box]
        bw, bh = x2 - x1, y2 - y1
        if bw < 16 or bh < 8:
            continue
        sc = float(confs[i])
        if sc > best_score:
            best_score = sc
            best_i = i
    if best_i < 0:
        return None, 0.0, None
    ox, oy = offset
    x1, y1, x2, y2 = [float(v) for v in boxes[best_i]]
    bx = int(max(0, round(x1 + ox)))
    by = int(max(0, round(y1 + oy)))
    bw = int(max(1, min(max_w - bx, round(x2 - x1))))
    bh = int(max(1, min(max_h - by, round(y2 - y1))))
    kp = getattr(res, "keypoints", None)
    if kp is None or kp.xy is None or len(kp.xy) <= best_i:
        return (bx, by, bw, bh), best_score, None
    kxy = kp.xy[best_i].cpu().numpy()
    kcf = kp.conf[best_i].cpu().numpy() if getattr(kp, "conf", None) is not None else np.ones(len(kxy), dtype=np.float32)
    pts = np.full((n_pts, 3), np.nan, dtype=np.float64)
    for k in range(min(n_pts, len(kxy))):
        kx = float(kxy[k][0])
        ky = float(kxy[k][1])
        kc = float(kcf[k]) if k < len(kcf) else 1.0
        if kx > 1.0 and ky > 1.0 and kc > 0.0:
            pts[k, 0] = float(np.clip(kx + ox, 0.0, float(max_w - 1)))
            pts[k, 1] = float(np.clip(ky + oy, 0.0, float(max_h - 1)))
            pts[k, 2] = kc
    return (bx, by, bw, bh), best_score, pts


def _merge_flip_kpts(
    kpts1: Optional[np.ndarray],
    kpts2_flipped: Optional[np.ndarray],
    sub_w: int,
    bbox_xywh: Optional[tuple[float, float, float, float]],
    offset: tuple[int, int] = (0, 0),
    flip_pairs: tuple[tuple[int, int], ...] = (),
) -> Optional[np.ndarray]:
    """Reflects horizontal-flip keypoints back and merges with original via confidence-weighted average."""
    if kpts2_flipped is None:
        return kpts1
    n_pts = len(kpts2_flipped)
    unflipped = np.full((n_pts, 3), np.nan, dtype=np.float64)
    perm = list(range(n_pts))
    for a, b in flip_pairs:
        if 0 <= a < n_pts and 0 <= b < n_pts:
            perm[a], perm[b] = perm[b], perm[a]
    ox, oy = offset
    for dst_k in range(n_pts):
        src_k = perm[dst_k]
        fx, fy, fc = float(kpts2_flipped[src_k, 0]), float(kpts2_flipped[src_k, 1]), float(kpts2_flipped[src_k, 2])
        if np.isfinite(fx) and np.isfinite(fy) and np.isfinite(fc) and fc > 0.0:
            unflipped[dst_k] = [float(sub_w - 1) - fx + ox, fy + oy, fc]
    if kpts1 is None:
        return unflipped

    bw = float(bbox_xywh[2]) if bbox_xywh else float(sub_w)
    bh = float(bbox_xywh[3]) if bbox_xywh else float(sub_w)
    max_dist = max(24.0, 0.25 * max(bw, bh))
    out = np.full((n_pts, 3), np.nan, dtype=np.float64)
    for k in range(n_pts):
        x1, y1, c1 = float(kpts1[k, 0]), float(kpts1[k, 1]), float(kpts1[k, 2])
        x2, y2, c2 = float(unflipped[k, 0]), float(unflipped[k, 1]), float(unflipped[k, 2])
        ok1 = np.isfinite(x1) and np.isfinite(y1) and np.isfinite(c1) and c1 > 0.0
        ok2 = np.isfinite(x2) and np.isfinite(y2) and np.isfinite(c2) and c2 > 0.0
        if ok1 and ok2:
            if math.hypot(x1 - x2, y1 - y2) <= max_dist:
                wsum = c1 + c2
                out[k] = [(c1 * x1 + c2 * x2) / wsum, (c1 * y1 + c2 * y2) / wsum, 0.5 * wsum]
            else:
                out[k] = [x1, y1, c1] if c1 >= c2 else [x2, y2, c2]
        elif ok1:
            out[k] = [x1, y1, c1]
        elif ok2:
            out[k] = [x2, y2, c2]
    return out


def _run_zoom_pose(
    yolo_model: Any,
    device: str,
    img_bgr: np.ndarray,
    bbox_xywh: tuple[float, float, float, float],
    imgsz: int = 320,
    conf: float = 0.15,
    n_pts: int = 9,
    tta_flip: bool = False,
    flip_pairs: tuple[tuple[int, int], ...] = (),
) -> tuple[Optional[tuple[int, int, int, int]], float, Optional[np.ndarray]]:
    sub, (ox, oy) = _roi_zoom_crop(img_bgr, bbox_xywh)
    if sub is None:
        return None, 0.0, None
    ih, iw = img_bgr.shape[:2]
    res = yolo_model.predict(sub, conf=conf, imgsz=imgsz, device=device, verbose=False)
    if not res:
        return None, 0.0, None
    box, bconf, kpts = _extract_yolo_pose_best(res[0], (ox, oy), n_pts, iw, ih)
    if tta_flip and kpts is not None:
        sub_h, sub_w = sub.shape[:2]
        res_f = yolo_model.predict(cv2.flip(sub, 1), conf=conf, imgsz=imgsz, device=device, verbose=False)
        if res_f:
            _, fconf, fkpts = _extract_yolo_pose_best(res_f[0], (0, 0), n_pts, sub_w, sub_h)
            kpts = _merge_flip_kpts(kpts, fkpts, sub_w, bbox_xywh, offset=(ox, oy), flip_pairs=flip_pairs)
            bconf = max(bconf, 0.5 * (bconf + fconf))
    return box, bconf, kpts


def _tiled_detect_pose(
    yolo_model: Any,
    device: str,
    img_bgr: np.ndarray,
    imgsz: int = 640,
    conf: float = 0.15,
    zoom_imgsz: int = 320,
    n_pts: int = 9,
    tta_flip: bool = False,
) -> tuple[Optional[tuple[int, int, int, int]], float, Optional[np.ndarray]]:
    """Detect mouse across wide ROIs using overlapping horizontal tiles, then refine with RoI Zoom."""
    ih, iw = img_bgr.shape[:2]
    if iw <= 960:
        res = yolo_model.predict(img_bgr, conf=conf, imgsz=imgsz, device=device, verbose=False)
        box, bconf, kpts = _extract_yolo_pose_best(res[0] if res else None, (0, 0), n_pts, iw, ih)
    else:
        n_tiles = 3 if iw >= 1500 else 2
        tile_w = int(math.ceil(iw / (1.0 + 0.75 * (n_tiles - 1))))
        step = max(1, (iw - tile_w) // max(1, n_tiles - 1))
        tiles, offsets = [], []
        for t in range(n_tiles):
            x0 = min(iw - tile_w, t * step) if t < n_tiles - 1 else max(0, iw - tile_w)
            tiles.append(img_bgr[:, x0:min(iw, x0 + tile_w)])
            offsets.append((x0, 0))
        results = yolo_model.predict(tiles, conf=conf, imgsz=imgsz, device=device, verbose=False)
        box, bconf, kpts = None, 0.0, None
        for r, off in zip(results, offsets, strict=False):
            cand_box, cand_conf, cand_kpts = _extract_yolo_pose_best(r, off, n_pts, iw, ih)
            if cand_box is not None and cand_conf > bconf:
                box, bconf, kpts = cand_box, cand_conf, cand_kpts

    if box is not None:
        z_box, z_conf, z_kpts = _run_zoom_pose(
            yolo_model, device, img_bgr, box, imgsz=zoom_imgsz, conf=conf, n_pts=n_pts, tta_flip=tta_flip
        )
        if z_box is not None and z_kpts is not None:
            valid_z = int(np.count_nonzero(np.nan_to_num(z_kpts[:, 2], nan=0.0) >= 0.18))
            if valid_z >= 4:
                return z_box, max(bconf, z_conf), z_kpts
    return box, bconf, kpts


def _passes_mouse_appearance(img_bgr: np.ndarray, bbox_xywh: tuple[int, int, int, int]) -> bool:
    """Rejects hands, blue gloves and bright background false positives (same logic as MovingCameraMouseDetector)."""
    ih, iw = img_bgr.shape[:2]
    bx, by, bw, bh = bbox_xywh
    x1, y1 = max(0, bx), max(0, by)
    x2, y2 = min(iw, bx + bw), min(ih, by + bh)
    if x2 <= x1 + 8 or y2 <= y1 + 8:
        return False
    patch_bgr = img_bgr[y1:y2, x1:x2]
    hsv = cv2.cvtColor(patch_bgr, cv2.COLOR_BGR2HSV)
    if float(np.median(hsv[:, :, 1])) >= 80.0:
        return False
    h_ch, s_ch = hsv[:, :, 0], hsv[:, :, 1]
    if float(np.mean((h_ch >= 88) & (h_ch <= 132) & (s_ch >= 65))) > 0.12:
        return False
    gray = cv2.cvtColor(patch_bgr, cv2.COLOR_BGR2GRAY)
    return float(np.mean(gray < 110)) >= 0.08


def _to_engine_pose_dict(
    box: Optional[tuple[int, int, int, int]],
    kpts: Optional[np.ndarray],
    rw: int,
    rh: int,
    min_conf: float = 0.18,
) -> Optional[dict[str, Any]]:
    if box is None or kpts is None:
        return None
    parsed: dict[str, Any] = {}
    valid = 0
    for idx, k_name in enumerate(LADDER_ENGINE_KEYS):
        if idx >= len(kpts):
            break
        kx, ky, kc = float(kpts[idx, 0]), float(kpts[idx, 1]), float(kpts[idx, 2])
        if np.isfinite(kx) and np.isfinite(ky) and np.isfinite(kc) and kc >= min_conf:
            parsed[k_name] = (int(np.clip(round(kx), 0, rw - 1)), int(np.clip(round(ky), 0, rh - 1)))
            parsed[k_name + "_conf"] = kc
            valid += 1
    if valid < 4:
        return None
    parsed["bbox"] = box
    return parsed


def _make_headless_tracker(
    mt: Any,
    model_path: str,
    device: str,
    zoom_imgsz: int,
    tta_flip: bool = False,
    tile_imgsz: int = 640,
) -> tuple[Any, Any]:
    """Builds a lightweight headless PerVideoIDTrackerApp + synchronous RoI-Zoom YOLO locator."""
    from ultralytics import YOLO  # noqa: PLC0415

    class _EnginePoseLocator(mt.ParallelYoloOpenCVEngine):
        def _init_yolo(self) -> None:
            self.yolo_model = YOLO(model_path)
            self.model_name = os.path.basename(model_path)
            self.model_path = os.path.abspath(model_path)
            self.device = device
            self.is_pose_model = True
            self.is_rodent_pose = True
            self.batch_thread = None
            try:
                dummy = np.zeros((128, 128, 3), dtype=np.uint8)
                self.yolo_model.predict(dummy, device=self.device, verbose=False, imgsz=128)
            except Exception:
                log.debug("pose model warm-up prediction failed on device %s", self.device, exc_info=True)

        def _predict_yolo_direct(self, crop_bgr, rw, rh, previous_bbox=None):
            box, bconf, kpts = None, 0.0, None
            if previous_bbox is not None:
                box, bconf, kpts = _run_zoom_pose(
                    self.yolo_model, self.device, crop_bgr, previous_bbox, imgsz=zoom_imgsz, conf=0.15, n_pts=9,
                    tta_flip=tta_flip,
                )
                if box is not None and kpts is not None:
                    n_ok = int(np.count_nonzero(np.nan_to_num(kpts[:, 2], nan=0.0) >= 0.18))
                    if n_ok < 4:
                        box = None
            if box is None:
                box, bconf, kpts = _tiled_detect_pose(
                    self.yolo_model, self.device, crop_bgr, imgsz=tile_imgsz, conf=0.15, zoom_imgsz=zoom_imgsz,
                    n_pts=9, tta_flip=tta_flip,
                )
            self.last_float_pose = (getattr(self, "_active_frame_idx", -1), box, bconf, kpts)
            pose_dict = _to_engine_pose_dict(box, kpts, rw, rh)
            seg_mask = self._build_capsule_mask_from_pose(pose_dict, box, rw, rh) if pose_dict else None
            return box, seg_mask, pose_dict

        def _get_yolo_result(self, crop_bgr, rw, rh, stream_id, frame_idx, max_age, force_direct=False, previous_bbox=None):
            self._active_frame_idx = frame_idx
            yolo_bbox, yolo_seg_mask, yolo_pose_kpts = self._predict_yolo_direct(
                crop_bgr, rw, rh, previous_bbox=previous_bbox
            )
            self._set_thread_pose(stream_id or "pose", yolo_pose_kpts, frame_idx or 0)
            return yolo_bbox, yolo_seg_mask, 0

    locator = _EnginePoseLocator(log_callback=lambda *_a, **_k: None)
    locator.last_float_pose = (-1, None, 0.0, None)
    locator._active_frame_idx = -1

    tracker = object.__new__(mt.PerVideoIDTrackerApp)
    tracker.log = lambda *_a, **_k: None
    tracker.kernel_small = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    tracker.kernel_horiz = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 3))
    tracker.kernel_upper_bridge = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 7))
    tracker.kernel_fill = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    tracker.kernel_rung_close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    tracker.kernel_sag_guard = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 13))
    tracker.kernel_blackhat_13 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (13, 13))
    tracker.kernel_torso_open = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 7))
    tracker.kernel_grad_3 = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    tracker.var_lock_lr_direction = _DummyVar(False)
    tracker.var_bidirectional = _DummyVar(False)
    tracker.var_yolo_fusion = _DummyVar(True)
    tracker._run_flags = {"use_yolo_fusion": True, "lock_lr_active": False}
    tracker.auto_engine = mt.AutoAdaptiveLadderEngine(tracker.log)
    tracker.hybrid_locator = locator
    return tracker, locator


def _hybrid_ladder_kpts(
    anat: Optional[dict[str, Any]],
    float_kpts: Optional[np.ndarray],
    bbox: Optional[tuple[int, int, int, int]],
    fault_curve: Optional[np.ndarray],
    ox: int,
    oy: int,
    rw: int,
    rh: int,
    min_conf: float,
    pure_ai: bool = False,
) -> np.ndarray:
    """Fuses RoI-Zoom YOLO float keypoints with MouseTracker anatomical silhouette joints (unless pure_ai=True)."""
    out = np.full((9, 3), np.nan, dtype=np.float64)
    bx, by, bw, bh = bbox if bbox is not None else (0, 0, rw, rh)
    max_reach_x = max(54.0, bw * 0.55)

    for k, eng_key in enumerate(LADDER_ENGINE_KEYS):
        yx = float(float_kpts[k, 0]) if float_kpts is not None else math.nan
        yy = float(float_kpts[k, 1]) if float_kpts is not None else math.nan
        yc = float(float_kpts[k, 2]) if float_kpts is not None else math.nan
        y_ok = np.isfinite(yx) and np.isfinite(yy) and np.isfinite(yc) and yc >= min_conf
        if y_ok and bbox is not None:
            if yx < bx - max_reach_x * 0.6 or yx > bx + bw + max_reach_x * 0.6 or yy < by - 40 or yy > by + bh + 60:
                y_ok = False

        if pure_ai:
            if y_ok:
                out[k] = [yx + ox, yy + oy, yc]
            continue

        apt = anat.get(eng_key) if anat is not None else None
        a_ok = apt is not None

        if y_ok and yc >= 0.35:
            out[k] = [yx + ox, yy + oy, yc]
        elif y_ok and a_ok:
            w = 0.55
            if eng_key in ("fore_paw_pt", "hind_paw_pt") and fault_curve is not None and len(fault_curve) > 0:
                fy = float(fault_curve[int(np.clip(round(yx), 0, len(fault_curve) - 1))])
                if yy >= fy + 4.0 and yc >= 0.25:
                    w = 0.85
            out[k] = [w * yx + (1.0 - w) * float(apt[0]) + ox, w * yy + (1.0 - w) * float(apt[1]) + oy, yc]
        elif y_ok:
            out[k] = [yx + ox, yy + oy, yc]
        elif a_ok:
            out[k] = [float(apt[0]) + ox, float(apt[1]) + oy, 0.22]
    return out


# Gap bridging and smoothing are set in time, not in frames (5 frames at 60 fps), so they do the same at any fps.
MAX_GAP_S = 5.0 / 60.0
SMOOTH_WINDOW_S = 5.0 / 60.0
INTERP_CONF = 0.24  # confidence of a bridged (estimated) point; kinematics.py does not count it as measured


# Cross-check of the two trackers: the OpenCV mouse detector and the pose network must confirm each other.
CROSS_GRACE_S = 0.2  # a one-sided frame is kept this close (in time) to a frame both trackers agree on
CROSS_MIN_AGREE = 0.10  # below this share of agreeing frames the check is skipped (one tracker is probably broken)


def _ai_confirms(kpts: Optional[np.ndarray], min_conf: float, need: int = 3) -> bool:
    """True when the pose network gives at least ``need`` confident points (a body, not a stray point)."""
    if kpts is None:
        return False
    good = np.isfinite(kpts[:, 0]) & np.isfinite(kpts[:, 1]) & np.isfinite(kpts[:, 2]) & (kpts[:, 2] >= min_conf)
    return int(good.sum()) >= need


def _cross_check(kpts_arr: np.ndarray, cv_seen: np.ndarray, ai_seen: np.ndarray, fps: float) -> tuple[np.ndarray, dict[str, int]]:
    """Keeps a pose only where the OpenCV detector sees the mouse, and the mouse only where the pose is.

    A frame both trackers confirm is kept. A frame only one of them reports is kept only within CROSS_GRACE_S of
    an agreed frame (bridging brief dropouts, the start and the end of a run); isolated one-sided stretches such as
    a shadow, a hand or a rung the pose network mistakes for the mouse, or a blob without any body, are removed.
    """
    n = len(kpts_arr)
    stats = {"agree": 0, "pose_only": 0, "cv_only": 0, "dropped": 0}
    if n == 0:
        return kpts_arr, stats
    cv_seen = np.asarray(cv_seen, dtype=bool)
    ai_seen = np.asarray(ai_seen, dtype=bool)
    agree = cv_seen & ai_seen
    one = cv_seen ^ ai_seen
    stats.update(agree=int(agree.sum()), pose_only=int((ai_seen & ~cv_seen).sum()), cv_only=int((cv_seen & ~ai_seen).sum()))
    any_seen = int((cv_seen | ai_seen).sum())
    if any_seen == 0 or stats["agree"] < CROSS_MIN_AGREE * any_seen:
        return kpts_arr, stats
    grace = max(2, int(round(CROSS_GRACE_S * (fps if fps and fps > 0 else 60.0))))
    dist = np.full(n, 10 ** 9, dtype=np.int64)
    last = -10 ** 9
    for i in range(n):  # distance to the previous agreed frame
        if agree[i]:
            last = i
        dist[i] = i - last
    nxt = 10 ** 9 + n
    for i in range(n - 1, -1, -1):  # ... and to the next one
        if agree[i]:
            nxt = i
        dist[i] = min(dist[i], nxt - i)
    drop = one & (dist > grace)
    out = kpts_arr.copy()
    out[drop] = np.nan
    stats["dropped"] = int(drop.sum())
    return out, stats


def _frames_for(seconds: float, fps: float, minimum: int) -> int:
    return max(minimum, int(round(seconds * (fps if fps and fps > 0 else 60.0))))


def _postprocess_tracks(kpts_arr: np.ndarray, smooth: bool = True, high_accuracy: bool = False,
                        fps: float = 60.0) -> np.ndarray:
    """Rejects isolated 1-frame spikes/teleports, bridges short gaps (<= MAX_GAP_S), and gently smooths."""
    n_frames, n_pts, _ = kpts_arr.shape
    if n_frames < 3:
        return kpts_arr
    out = kpts_arr.copy()

    # Estimate characteristic body length in pixels for scale-aware jump & gap checks
    scales = []
    if n_pts >= 8:
        for i in range(n_frames):
            if np.isfinite(out[i, 0, 0]) and np.isfinite(out[i, 7, 0]):
                scales.append(float(math.hypot(out[i, 0, 0] - out[i, 7, 0], out[i, 0, 1] - out[i, 7, 1])))
            elif n_pts >= 6 and np.isfinite(out[i, 2, 0]) and np.isfinite(out[i, 5, 0]):
                scales.append(2.0 * float(math.hypot(out[i, 2, 0] - out[i, 5, 0], out[i, 2, 1] - out[i, 5, 1])))
    body_scale = float(np.median(scales)) if scales else 100.0
    body_scale = max(45.0, min(500.0, body_scale))

    # 1. Remove isolated 1-frame detections & single-frame teleport glitches
    has_det = np.any(np.isfinite(out[:, :, 0]), axis=1)
    centroids = np.full((n_frames, 2), np.nan, dtype=np.float64)
    for i in range(n_frames):
        if has_det[i]:
            centroids[i, 0] = float(np.nanmedian(out[i, :, 0]))
            centroids[i, 1] = float(np.nanmedian(out[i, :, 1]))

    if n_frames >= 2:
        if has_det[0] and not has_det[1]:
            out[0] = np.nan
            has_det[0] = False
        if has_det[n_frames - 1] and not has_det[n_frames - 2]:
            out[n_frames - 1] = np.nan
            has_det[n_frames - 1] = False

    for i in range(1, n_frames - 1):
        if not has_det[i]:
            continue
        if not has_det[i - 1] and not has_det[i + 1]:
            out[i] = np.nan
            has_det[i] = False
        elif has_det[i - 1] and has_det[i + 1]:
            d_prev = math.hypot(centroids[i, 0] - centroids[i - 1, 0], centroids[i, 1] - centroids[i - 1, 1])
            d_next = math.hypot(centroids[i, 0] - centroids[i + 1, 0], centroids[i, 1] - centroids[i + 1, 1])
            d_nbr = math.hypot(centroids[i + 1, 0] - centroids[i - 1, 0], centroids[i + 1, 1] - centroids[i - 1, 1])
            if d_prev > 2.0 * body_scale and d_next > 2.0 * body_scale and d_nbr < 1.2 * body_scale:
                out[i] = np.nan
                has_det[i] = False

    # 1b. High-accuracy per-keypoint spike & anatomical outlier filter
    if high_accuracy:
        for k in range(n_pts):
            for i in range(1, n_frames - 1):
                if np.isfinite(out[i - 1, k, 0]) and np.isfinite(out[i, k, 0]) and np.isfinite(out[i + 1, k, 0]):
                    d_prev = math.hypot(out[i, k, 0] - out[i - 1, k, 0], out[i, k, 1] - out[i - 1, k, 1])
                    d_next = math.hypot(out[i, k, 0] - out[i + 1, k, 0], out[i, k, 1] - out[i + 1, k, 1])
                    d_nbr = math.hypot(out[i + 1, k, 0] - out[i - 1, k, 0], out[i + 1, k, 1] - out[i - 1, k, 1])
                    if d_prev > 0.55 * body_scale and d_next > 0.55 * body_scale and d_nbr < 0.35 * body_scale:
                        out[i, k] = np.nan
        if n_pts >= 8:
            for i in range(n_frames):
                anc = [k for k in (2, 4, 5) if np.isfinite(out[i, k, 0])]
                if len(anc) < 2:
                    anc = [k for k in range(n_pts) if np.isfinite(out[i, k, 0])]
                if len(anc) < 2:
                    continue
                ax = float(np.median([out[i, k, 0] for k in anc]))
                ay = float(np.median([out[i, k, 1] for k in anc]))
                for k in range(n_pts):
                    if not np.isfinite(out[i, k, 0]):
                        continue
                    lim = (1.65 if k == 8 else 1.35) * body_scale
                    if math.hypot(out[i, k, 0] - ax, out[i, k, 1] - ay) > lim:
                        out[i, k] = np.nan

    # 2. Linearly bridge short gaps (<= MAX_GAP_S: 5 frames at 60 fps, 10 at 120 fps) within continuous tracks
    max_gap = _frames_for(MAX_GAP_S, fps, 2)
    max_jump = 1.2 * body_scale
    for k in range(n_pts):
        i = 0
        while i < n_frames:
            if np.isfinite(out[i, k, 0]):
                i += 1
                continue
            j = i
            while j < n_frames and not np.isfinite(out[j, k, 0]):
                j += 1
            gap = j - i
            if 1 <= gap <= max_gap and i > 0 and j < n_frames:
                d = math.hypot(out[j, k, 0] - out[i - 1, k, 0], out[j, k, 1] - out[i - 1, k, 1])
                if d <= max_jump:
                    for g in range(i, j):
                        alpha = (g - (i - 1)) / float(gap + 1)
                        out[g, k, 0] = (1.0 - alpha) * out[i - 1, k, 0] + alpha * out[j, k, 0]
                        out[g, k, 1] = (1.0 - alpha) * out[i - 1, k, 1] + alpha * out[j, k, 1]
                        out[g, k, 2] = INTERP_CONF
            i = max(i + 1, j)

    # 3. Gentle Savitzky-Golay smoothing (polyorder=2, window SMOOTH_WINDOW_S: 5 frames at 60 fps) preserving dip peaks
    if smooth:
        win = _frames_for(SMOOTH_WINDOW_S, fps, 5)
        win += 1 - win % 2  # odd
        try:
            from scipy.signal import savgol_filter  # noqa: PLC0415

            def _sg5(arr: np.ndarray) -> np.ndarray:
                w = min(win, len(arr) - 1 + len(arr) % 2)  # odd and not longer than the run
                return savgol_filter(arr, window_length=w, polyorder=2) if w >= 5 else arr
        except Exception:  # noqa: BLE001 - SciPy missing: the same filter as a fixed kernel
            log.debug("SciPy's Savitzky-Golay filter unavailable, using the 5-point kernel", exc_info=True)
            sg_ker = np.array([-3.0, 12.0, 17.0, 12.0, -3.0], dtype=np.float64) / 35.0

            def _sg5(arr: np.ndarray) -> np.ndarray:  # without SciPy: the 5-point kernel at any fps
                res = arr.copy()
                if len(arr) >= 5:
                    res[2:-2] = np.convolve(arr, sg_ker, mode="valid")
                return res

        for k in range(n_pts):
            valid = np.isfinite(out[:, k, 0])
            i = 0
            while i < n_frames:
                if not valid[i]:
                    i += 1
                    continue
                j = i
                while j < n_frames and valid[j]:
                    j += 1
                if j - i >= 5:
                    rx = out[i:j, k, 0].copy()
                    ry = out[i:j, k, 1].copy()
                    sx = _sg5(rx)
                    sy = _sg5(ry)
                    if high_accuracy and k in (3, 6):
                        hi_c = out[i:j, k, 2] >= 0.65
                        w = np.where(hi_c, 0.55, 1.0)
                        out[i:j, k, 0] = w * sx + (1.0 - w) * rx
                        out[i:j, k, 1] = w * sy + (1.0 - w) * ry
                    else:
                        out[i:j, k, 0] = sx
                        out[i:j, k, 1] = sy
                i = max(i + 1, j)

    return out


def _run_static_ladder(
    args: argparse.Namespace,
    cap: cv2.VideoCapture,
    fps: float,
    W: int,
    H: int,
    first: int,
    last: int,
    device: str,
    engine_dir: str,
) -> tuple[list[int], list[float], np.ndarray, dict[str, str], np.ndarray]:
    mt = _load_engine_module(engine_dir, "MouseTracker")
    try:
        mce = _load_engine_module(engine_dir, "moving_camera_engine")
        do_deinterlace = bool(mce.needs_deinterlace(args.video))
        deint_fn = mce.deinterlace_frame
    except Exception:  # noqa: BLE001 - tracking can go on, but an interlaced video then keeps its comb artefacts
        log.warning("deinterlacing is off for %s: the engine's deinterlace check failed", args.video, exc_info=True)
        do_deinterlace = False
        deint_fn = lambda f: f  # noqa: E731

    tracker, locator = _make_headless_tracker(
        mt, args.model, device, args.zoom_imgsz, tta_flip=bool(args.tta),
        tile_imgsz=(768 if args.high_accuracy else 640),
    )
    roi = _parse_roi(args.roi, W, H)
    calib_p = _parse_calib_params(args.calib_params)

    if roi is None:
        cal0 = tracker.auto_engine.auto_calibrate_from_video(cap, num_bg_samples=28)
        v_rx, v_ry, v_rw, v_rh = int(cal0["rx"]), int(cal0["ry"]), int(cal0["rw"]), int(cal0["rh"])
        dark_t = int(calib_p.get("dark_t", cal0["calib_dark_thresh"]))
        diff_t = int(calib_p.get("diff_t", cal0["calib_diff_thresh"]))
        ladder_t = int(calib_p.get("ladder_t", cal0["calib_ladder_thresh"]))
        fault_pct = int(calib_p.get("fault_pct", cal0["calib_fault_Ratio"]))
        base_gray = cal0.get("roi_bg")
        curve_3pt = cal0.get("fault_curve_3pt")
    else:
        v_rx, v_ry, v_rw, v_rh = roi
        base_gray = tracker._compute_clean_background(cap, v_rx, v_ry, v_rw, v_rh, num_samples=28)
        if base_gray is None:
            raise RuntimeError("A videóból nem sikerült háttérképet számolni.")
        if calib_p and len(calib_p) == 4:
            dark_t, diff_t = calib_p["dark_t"], calib_p["diff_t"]
            ladder_t, fault_pct = calib_p["ladder_t"], calib_p["fault_pct"]
        else:
            total_n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            sample_idxs = np.linspace(0, max(0, total_n - 2), min(20, max(4, total_n)), dtype=int).tolist()
            frames_g = []
            for si in sample_idxs:
                cap.set(cv2.CAP_PROP_POS_FRAMES, int(si))
                ok, fr = cap.read()
                if ok and fr is not None:
                    frames_g.append(cv2.cvtColor(deint_fn(fr) if do_deinterlace else fr, cv2.COLOR_BGR2GRAY))
            ap = tracker.auto_engine.compute_auto_thresholds(
                frames_g, sample_idxs, base_gray, v_rx, v_ry, v_rw, v_rh, int(v_rh * 0.65)
            )
            dark_t = int(calib_p.get("dark_t", ap["dark_thresh"]))
            diff_t = int(calib_p.get("diff_t", ap["diff_thresh"]))
            ladder_t = int(calib_p.get("ladder_t", ap["ladder_thresh"]))
            fault_pct = int(calib_p.get("fault_pct", ap["fault_ratio"]))
        curve_3pt = None

    fault_y_local = int(v_rh * (fault_pct / 100.0))
    rung_pts = tracker.auto_engine.extract_rung_keypoints(base_gray, max(10, fault_y_local - 12), ladder_t)
    if curve_3pt is None:
        curve_3pt = tracker.auto_engine.fit_static_fault_curve_3pt(
            base_gray, max(10, fault_y_local - 15), ladder_t, rung_pts=rung_pts
        )
    base_fault_curve_1d = mt.build_curved_fault_from_3pt(v_rw, v_rh, fault_y_local, curve_3pt)
    ladder_mask = tracker._create_ladder_mask(base_gray, ladder_t, fault_y_local=base_fault_curve_1d)
    inv_ladder_mask = cv2.bitwise_not(ladder_mask)
    base_smooth_static = cv2.GaussianBlur(base_gray, (3, 3), 0)
    bg_grad_static = cv2.morphologyEx(base_smooth_static, cv2.MORPH_GRADIENT, tracker.kernel_grad_3)
    static_blemish_base = cv2.dilate(
        (((base_smooth_static <= min(215, dark_t + 8)) | (bg_grad_static >= 16)).astype(np.uint8) * 255),
        tracker.kernel_small,
        iterations=1,
    ) > 0

    kalman = mt.MouseKalmanTracker()
    elastic_tracker = mt.ElasticLadderTracker(base_gray, inv_ladder_mask, rung_pts, base_fault_curve_1d)
    last_bbox_local = None
    miss_count = 0
    move_dir = 1.0
    prev_gx = None

    segments = _parse_intervals(args.intervals, fps, first, last)
    total = max(1, sum(b - a + 1 for a, b in segments))
    done_active = 0
    frame_ids: list[int] = []
    frame_times: list[float] = []
    kpts_list: list[np.ndarray] = []
    contours_list: list[Optional[list[list[float]]]] = []
    flags_list: list[tuple[bool, bool]] = []  # per frame: (OpenCV sees the mouse, pose network confirms)

    reader = _SequentialVideoReader(args.video, fps)
    try:
        reader.skip_to(first)
        for seg_a, seg_b in segments:
            for s_fi, s_t in reader.skip_to(seg_a):
                frame_ids.append(s_fi)
                frame_times.append(s_t)
                kpts_list.append(np.full((9, 3), np.nan, dtype=np.float64))
                flags_list.append((False, False))
                contours_list.append(None)
            if reader.pos < seg_a:
                break
            last_bbox_local = None
            miss_count = 0
            kalman.initialized = False
            while reader.pos <= seg_b:
                ok, idx, _t_sec, raw_frame = reader.read_frame()
                if not ok or raw_frame is None:
                    break
                frame = deint_fn(raw_frame) if do_deinterlace else raw_frame
                crop = frame[v_ry:v_ry + v_rh, v_rx:v_rx + v_rw]
                crop_gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)

                active_base_gray, active_inv_ladder, active_fault_target = elastic_tracker.update(
                    crop_gray, mouse_bbox_local=last_bbox_local
                )
                active_base_smooth = (
                    base_smooth_static if active_base_gray is base_gray else cv2.GaussianBlur(active_base_gray, (3, 3), 0)
                )
                active_fault_scalar = int(np.median(active_fault_target))
                torso_top_chk = max(12, min(v_rh, active_fault_scalar - 6))
                upper_diff_chk = cv2.subtract(active_base_gray[:torso_top_chk, :], crop_gray[:torso_top_chk, :])
                upper_fg_pixels = int(np.count_nonzero(
                    (upper_diff_chk > max(24, diff_t)) & (crop_gray[:torso_top_chk, :] < min(145, dark_t + 15))
                ))
                human_occluded = upper_fg_pixels > max(58000, int(v_rw * torso_top_chk * 0.18))

                row_kpts = np.full((9, 3), np.nan, dtype=np.float64)
                row_contour: Optional[list[list[float]]] = None
                cv_f = ai_f = False
                if human_occluded:
                    miss_count += 1
                    if miss_count > 6:
                        last_bbox_local = None
                        kalman.initialized = False
                else:
                    skip_empty = False
                    if last_bbox_local is None and (idx % 5 != 0):
                        q_diff = cv2.subtract(active_base_gray, crop_gray)
                        if cv2.countNonZero(((q_diff > max(12, int(diff_t * 0.6))) & (crop_gray < min(215, dark_t + 15))).astype(np.uint8)) < 180:
                            skip_empty = True

                    if not skip_empty:
                        prev_box = last_bbox_local
                        if prev_box is not None and kalman.initialized:
                            pred_pos = kalman.predict_next(dt_frames=max(1, miss_count + 1))
                            if pred_pos is not None:
                                lbx, lby, lbw, lbh = prev_box
                                shift_x = int(np.clip((pred_pos[0] - v_rx) - (lbx + lbw // 2), -45, 45))
                                prev_box = (int(np.clip(lbx + shift_x, 0, max(0, v_rw - lbw))), lby, lbw, lbh)

                        active_blemish = static_blemish_base if active_base_gray is base_gray else None
                        detected, final_mask, bbox, skin_map = tracker._detect_mouse_on_crop(
                            crop, active_base_gray, active_inv_ladder, v_rw, v_rh, dark_t, diff_t,
                            fault_y_local=active_fault_target, stream_id="pose", frame_idx=idx,
                            ai_max_age=2, previous_bbox=prev_box, base_smooth_cached=active_base_smooth,
                            return_skin=True, use_yolo=True, gray_raw_cached=crop_gray, static_blemish_cached=active_blemish,
                        )

                        f_idx, f_box, f_conf, f_kpts = locator.last_float_pose
                        if f_idx != idx:
                            f_box, f_conf, f_kpts = None, 0.0, None

                        if f_kpts is not None and np.isfinite(f_kpts[0, 0]) and np.isfinite(f_kpts[7, 0]):
                            if float(f_kpts[0, 2]) >= 0.35 and float(f_kpts[7, 2]) >= 0.35:
                                move_dir = 1.0 if f_kpts[0, 0] >= f_kpts[7, 0] else -1.0

                        mask_area = cv2.countNonZero(final_mask) if (detected and final_mask is not None) else 0
                        if detected and bbox is not None and mask_area >= 900 and mask_area <= 54000 and bbox[2] <= max(640, int(v_rw * 0.48)):
                            gx = v_rx + bbox[0] + bbox[2] * 0.5
                            gy = v_ry + bbox[1] + bbox[3] * 0.5
                            if prev_gx is not None and abs(gx - prev_gx) > 3.0 and (f_kpts is None or not np.isfinite(f_kpts[0, 0])):
                                move_dir = 1.0 if gx >= prev_gx else -1.0
                            prev_gx = gx
                            if kalman.initialized:
                                kalman.update(gx, gy, dt_frames=max(1, miss_count + 1))
                            else:
                                kalman.reset(gx, gy)
                            last_bbox_local = bbox
                            miss_count = 0
                            anat = tracker._extract_rodent_anatomy(
                                final_mask, active_fault_target, bbox, previous_bbox=prev_box,
                                move_dir=move_dir, crop=crop, skin_map=skin_map, stream_id="pose", frame_idx=idx, ai_max_age=2,
                            )
                            row_kpts = _hybrid_ladder_kpts(
                                anat, f_kpts, bbox, active_fault_target, v_rx, v_ry, v_rw, v_rh, args.min_conf,
                                pure_ai=bool(args.pure_ai),
                            )
                            row_contour = _extract_mask_contour(final_mask, ox=float(v_rx), oy=float(v_ry))
                            cv_f = True
                            ai_f = _ai_confirms(f_kpts, args.min_conf)
                        elif f_box is not None and f_kpts is not None and f_conf >= (0.25 if args.pure_ai else 0.35) and _passes_mouse_appearance(crop, f_box):
                            row_kpts = _hybrid_ladder_kpts(
                                None, f_kpts, f_box, active_fault_target, v_rx, v_ry, v_rw, v_rh, args.min_conf,
                                pure_ai=bool(args.pure_ai),
                            )
                            last_bbox_local = f_box
                            miss_count = 0
                            ai_f = _ai_confirms(f_kpts, args.min_conf)
                            gx, gy = v_rx + f_box[0] + f_box[2] * 0.5, v_ry + f_box[1] + f_box[3] * 0.5
                            if kalman.initialized:
                                kalman.update(gx, gy, dt_frames=1)
                            else:
                                kalman.reset(gx, gy)
                        else:
                            miss_count += 1
                            if miss_count > 6:
                                last_bbox_local = None
                                kalman.initialized = False

                frame_ids.append(idx)
                frame_times.append(_t_sec)
                kpts_list.append(row_kpts)
                flags_list.append((cv_f, ai_f))
                contours_list.append(row_contour)
                done_active += 1
                if done_active % 16 == 0:
                    print(f"progress {done_active}/{total}", flush=True)
    finally:
        reader.release()

    if frame_ids:
        _write_contour_sidecar(args.out, frame_ids[0], contours_list)

    meta = {
        "kivagas": f"{v_rx},{v_ry},{v_rw},{v_rh}",
        "mod": "static",
        "motor": "MouseTracker + RoI Zoom" + (" (High Accuracy)" if args.high_accuracy else ""),
        "pontok": ",".join(LADDER_POINTS),
    }
    arr = np.stack(kpts_list, axis=0) if kpts_list else np.zeros((0, 9, 3), dtype=np.float64)
    return frame_ids, frame_times, arr, meta, np.array(flags_list, dtype=bool).reshape(-1, 2)


def _run_moving_ladder(
    args: argparse.Namespace,
    cap: cv2.VideoCapture,
    fps: float,
    W: int,
    H: int,
    first: int,
    last: int,
    device: str,
    engine_dir: str,
) -> tuple[list[int], list[float], np.ndarray, dict[str, str], np.ndarray]:
    mce = _load_engine_module(engine_dir, "moving_camera_engine")
    do_deinterlace = bool(mce.needs_deinterlace(args.video))
    detector = mce.MovingCameraMouseDetector(model_path=args.model, imgsz=512, conf=0.22)
    rail_est = mce.DynamicLadderLineEstimator(H, W)
    odo = mce.CameraPanOdometry(scale=0.5) if (args.reg and os.path.isfile(args.reg)) else None

    segments = _parse_intervals(args.intervals, fps, first, last)
    total = max(1, sum(b - a + 1 for a, b in segments))
    done_active = 0
    frame_ids: list[int] = []
    frame_times: list[float] = []
    kpts_list: list[np.ndarray] = []
    contours_list: list[Optional[list[list[float]]]] = []
    flags_list: list[tuple[bool, bool]] = []  # per frame: (OpenCV sees the mouse, pose network confirms)
    seg_records: list[Optional[tuple[int, float, float, Optional[float]]]] = []

    reader = _SequentialVideoReader(args.video, fps)
    try:
        reader.skip_to(first)
        for seg_id, (seg_a, seg_b) in enumerate(segments):
            for s_fi, s_t in reader.skip_to(seg_a):
                frame_ids.append(s_fi)
                frame_times.append(s_t)
                kpts_list.append(np.full((9, 3), np.nan, dtype=np.float64))
                flags_list.append((False, False))
                contours_list.append(None)
                seg_records.append(None)
            if reader.pos < seg_a:
                break
            if odo is not None:
                odo.reset()
            prev_bbox = None
            prev_cx = None
            prev_sec = -999.0
            miss_count = 0

            while reader.pos <= seg_b:
                ok, idx, sec, raw_frame = reader.read_frame()
                if not ok or raw_frame is None:
                    break
                frame = mce.deinterlace_frame(raw_frame) if do_deinterlace else raw_frame
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)

                det = detector.detect(
                    frame, gray=gray, hsv=hsv, rail_estimator=rail_est,
                    prev_world_x=prev_cx, cum_cam_x=(odo.cum_cam_x if odo else 0.0), dt_since_prev=(sec - prev_sec),
                )
                yolo_model = detector._own_model
                row_kpts = np.full((9, 3), np.nan, dtype=np.float64)

                if det is None and prev_bbox is not None and miss_count <= 4 and yolo_model is not None:
                    z_box, z_conf, z_kpts = _run_zoom_pose(
                        yolo_model, detector.device, frame, prev_bbox, imgsz=args.zoom_imgsz, conf=0.15, n_pts=9,
                        tta_flip=bool(args.tta),
                    )
                    if z_box is not None and z_kpts is not None and z_conf >= 0.25 and _passes_mouse_appearance(frame, z_box):
                        if (not rail_est.initialized) or abs((z_box[1] + z_box[3]) - rail_est.rail_y_at(z_box[0] + z_box[2] * 0.5)) <= 0.22 * H:
                            kpts_dict = {}
                            move_dir = 1.0
                            for k, name in enumerate(LADDER_ENGINE_KEYS):
                                if np.isfinite(z_kpts[k, 0]) and z_kpts[k, 2] >= 0.18:
                                    kpts_dict[name] = (int(round(z_kpts[k, 0])), int(round(z_kpts[k, 1])))
                                    kpts_dict[name + "_conf"] = float(z_kpts[k, 2])
                            if "nose_pt" in kpts_dict and "tail_base" in kpts_dict:
                                move_dir = 1.0 if kpts_dict["nose_pt"][0] >= kpts_dict["tail_base"][0] else -1.0
                            det = {
                                "bbox": z_box,
                                "conf": z_conf,
                                "center": (z_box[0] + z_box[2] * 0.5, z_box[1] + z_box[3] * 0.5),
                                "keypoints": kpts_dict,
                                "move_dir": move_dir,
                                "_zoom_kpts": z_kpts,
                            }

                mx_px: Optional[float] = None
                row_contour: Optional[list[list[float]]] = None
                merged_kpts = None
                if det is not None:
                    bbox = det["bbox"]
                    row_contour = (
                        _extract_mask_contour(det.get("mask"))
                        if det.get("mask") is not None
                        else _extract_bbox_contour(gray, bbox)
                    )
                    z_kpts = det.get("_zoom_kpts")
                    if z_kpts is None and yolo_model is not None:
                        z_box, z_conf, z_kpts = _run_zoom_pose(
                            yolo_model, detector.device, frame, bbox, imgsz=args.zoom_imgsz, conf=0.15, n_pts=9,
                            tta_flip=bool(args.tta),
                        )
                        if z_box is None or z_kpts is None:
                            z_kpts = None
                    elif args.tta and yolo_model is not None:
                        _, _, z_kpts_tta = _run_zoom_pose(
                            yolo_model, detector.device, frame, bbox, imgsz=args.zoom_imgsz, conf=0.15, n_pts=9,
                            tta_flip=True,
                        )
                        if z_kpts_tta is not None:
                            z_kpts = z_kpts_tta
                    det_kpts = det.get("keypoints") or {}
                    merged_kpts = np.full((9, 3), np.nan, dtype=np.float64)
                    n_real = 0
                    for k, name in enumerate(LADDER_ENGINE_KEYS):
                        if z_kpts is not None and np.isfinite(z_kpts[k, 0]) and z_kpts[k, 2] >= 0.18:
                            merged_kpts[k] = z_kpts[k]
                        elif name in det_kpts:
                            merged_kpts[k] = [float(det_kpts[name][0]), float(det_kpts[name][1]), float(det_kpts.get(name + "_conf", 0.5))]
                        if np.isfinite(merged_kpts[k, 0]) and merged_kpts[k, 2] >= args.min_conf:
                            n_real += 1

                    anat = None if args.pure_ai else (mce._build_full_anatomy_from_det(det, W, H) if n_real >= 4 else None)
                    for k, name in enumerate(LADDER_ENGINE_KEYS):
                        if np.isfinite(merged_kpts[k, 0]) and merged_kpts[k, 2] >= args.min_conf:
                            row_kpts[k] = merged_kpts[k]
                        elif anat is not None and name in anat:
                            row_kpts[k] = [float(anat[name][0]), float(anat[name][1]), 0.20]

                    rail_est.update(gray, mouse_bbox=bbox)
                    prev_bbox = bbox
                    prev_cx = float(det["center"][0])
                    mx_px = float(row_kpts[0, 0]) if np.isfinite(row_kpts[0, 0]) else prev_cx
                    prev_sec = sec
                    miss_count = 0
                else:
                    rail_est.update(gray, mouse_bbox=None)
                    miss_count += 1
                    if miss_count > 6:
                        prev_bbox = None

                if odo is not None:
                    _, _, cum_x, _ = odo.update(gray, mouse_bbox=(det["bbox"] if det else None), hsv_frame=hsv)
                    rail_y = float(rail_est.rail_y_at(W * 0.5)) if rail_est.initialized else (H * 0.65)
                    seg_records.append((seg_id, 0.5 * cum_x, rail_y, mx_px))

                frame_ids.append(idx)
                frame_times.append(sec)
                kpts_list.append(row_kpts)
                # the moving-camera detector is the OpenCV side; the pose side is the keypoint network (zoom or detector)
                flags_list.append((det is not None, det is not None and _ai_confirms(merged_kpts, args.min_conf)))
                contours_list.append(row_contour)
                done_active += 1
                if done_active % 16 == 0:
                    print(f"progress {done_active}/{total}", flush=True)
    finally:
        reader.release()

    if odo is not None and frame_ids:
        _write_moving_mm_sidecar(args.out, args.reg, args.events, frame_ids, fps, W, seg_records, engine_dir)
    if frame_ids:
        _write_contour_sidecar(args.out, frame_ids[0], contours_list)

    meta = {
        "kivagas": f"0,0,{W},{H}",
        "mod": "moving",
        "motor": "MovingCamera + RoI Zoom" + (" (High Accuracy)" if args.high_accuracy else ""),
        "pontok": ",".join(LADDER_POINTS),
    }
    arr = np.stack(kpts_list, axis=0) if kpts_list else np.zeros((0, 9, 3), dtype=np.float64)
    return frame_ids, frame_times, arr, meta, np.array(flags_list, dtype=bool).reshape(-1, 2)


def _run_hotpad(
    args: argparse.Namespace,
    cap: cv2.VideoCapture,
    fps: float,
    W: int,
    H: int,
    first: int,
    last: int,
    device: str,
    engine_dir: str,
) -> tuple[list[int], list[float], np.ndarray, dict[str, str], np.ndarray]:
    hpe = _load_engine_module(engine_dir, "hotpad_engine")
    bg_bgr = hpe.compute_clean_hotpad_bg(cap)
    if bg_bgr is None:
        raise RuntimeError("A hotpad videóból nem sikerült háttérképet számolni.")
    plate_info = hpe.detect_hotpad_plate_roi(bg_bgr)
    plate_bbox = plate_info["bbox"]
    presence = hpe.scan_video_presence(cap, bg_bgr, plate_info, stride=1)
    by_fidx = {int(r["frame_idx"]): r for r in presence.get("records", [])}

    model, dev = hpe._get_yolo_pose_model(args.model)
    n_pts = len(HOTPAD_POINTS)
    segments = _parse_intervals(args.intervals, fps, first, last)
    total = max(1, sum(b - a + 1 for a, b in segments))
    done_active = 0
    frame_ids: list[int] = []
    frame_times: list[float] = []
    kpts_list: list[np.ndarray] = []
    contours_list: list[Optional[list[list[float]]]] = []
    flags_list: list[tuple[bool, bool]] = []  # per frame: (OpenCV sees the mouse, pose network confirms)

    bsize = max(1, int(args.batch))
    last_box: Optional[tuple[int, int, int, int]] = None

    reader = _SequentialVideoReader(args.video, fps)
    try:
        reader.skip_to(first)
        for seg_a, seg_b in segments:
            for s_fi, s_t in reader.skip_to(seg_a):
                frame_ids.append(s_fi)
                frame_times.append(s_t)
                kpts_list.append(np.full((n_pts, 3), np.nan, dtype=np.float64))
                flags_list.append((False, False))
                contours_list.append(None)
            if reader.pos < seg_a:
                break
            while reader.pos <= seg_b:
                batch_frames, batch_ids, batch_times, batch_boxes, skip_flags = [], [], [], [], []
                while len(batch_frames) < bsize and reader.pos <= seg_b:
                    ok, fi, t_sec, fr = reader.read_frame()
                    if not ok or fr is None:
                        seg_b = fi - 1
                        break
                    rec = by_fidx.get(fi, {})
                    hand_only = bool(rec.get("hand_present")) and not bool(rec.get("mouse_present"))
                    box = rec.get("dlc_bbox") or rec.get("bbox")
                    if box is not None:
                        last_box = tuple(int(v) for v in box)
                    batch_frames.append(fr)
                    batch_ids.append(fi)
                    batch_times.append(t_sec)
                    batch_boxes.append(box or last_box or plate_bbox)
                    skip_flags.append(hand_only)
                if not batch_frames:
                    break

                active_indices = [i for i, sk in enumerate(skip_flags) if not sk]
                batch_out = [np.full((n_pts, 3), np.nan, dtype=np.float64) for _ in batch_frames]
                batch_contours: list[Optional[list[list[float]]]] = [None for _ in batch_frames]

                hp_imgsz = 448 if args.high_accuracy else 320
                if active_indices:
                    crops, origins = [], []
                    for bi in active_indices:
                        batch_contours[bi] = _extract_bbox_contour(batch_frames[bi], batch_boxes[bi], bg_bgr=bg_bgr)
                        c_img, org = hpe.compute_hotpad_pose_crop(
                            batch_frames[bi], batch_boxes[bi], pad_scale=2.2, min_side=240
                        )
                        crops.append(c_img)
                        origins.append(org)
                    results = model.predict(crops, imgsz=hp_imgsz, conf=0.10, verbose=False, device=dev)
                    results_flip = (
                        model.predict([cv2.flip(c, 1) for c in crops], imgsz=hp_imgsz, conf=0.10, verbose=False, device=dev)
                        if args.tta else []
                    )

                    missed_local = []
                    for off, res in enumerate(results):
                        bi = active_indices[off]
                        row = hpe._extract_best_yolo_row(res)
                        if row is None or float(np.max(row[:, 2])) < 0.25:
                            missed_local.append(bi)
                            continue
                        ox, oy = origins[off]
                        k1 = np.full((n_pts, 3), np.nan, dtype=np.float64)
                        for k in range(n_pts):
                            kc = float(row[k, 2])
                            if kc >= args.min_conf and row[k, 0] > 0 and row[k, 1] > 0:
                                k1[k] = [
                                    float(np.clip(row[k, 0] + ox, 0.0, float(W - 1))),
                                    float(np.clip(row[k, 1] + oy, 0.0, float(H - 1))),
                                    kc,
                                ]
                        if args.tta and off < len(results_flip):
                            rf = hpe._extract_best_yolo_row(results_flip[off])
                            if rf is not None:
                                k1 = _merge_flip_kpts(
                                    k1, rf, crops[off].shape[1], batch_boxes[bi], offset=(ox, oy), flip_pairs=HOTPAD_FLIP_PAIRS
                                )
                        batch_out[bi] = k1

                    if missed_local:
                        fb_imgs, fb_orgs = [], []
                        for bi in missed_local:
                            c_fb, org_fb = hpe.compute_hotpad_pose_crop(
                                batch_frames[bi], plate_bbox, pad_scale=1.15, min_side=320
                            )
                            fb_imgs.append(c_fb)
                            fb_orgs.append(org_fb)
                        res_fb = model.predict(fb_imgs, imgsz=hp_imgsz, conf=0.15, verbose=False, device=dev)
                        for off, res in enumerate(res_fb):
                            bi = missed_local[off]
                            row = hpe._extract_best_yolo_row(res)
                            if row is None or float(np.max(row[:, 2])) < 0.25:
                                continue
                            ox, oy = fb_orgs[off]
                            for k in range(n_pts):
                                kc = float(row[k, 2])
                                if kc >= args.min_conf and row[k, 0] > 0 and row[k, 1] > 0:
                                    batch_out[bi][k] = [
                                        float(np.clip(row[k, 0] + ox, 0.0, float(W - 1))),
                                        float(np.clip(row[k, 1] + oy, 0.0, float(H - 1))),
                                        kc,
                                    ]

                frame_ids.extend(batch_ids)
                frame_times.extend(batch_times)
                kpts_list.extend(batch_out)
                for bi, fi_ in enumerate(batch_ids):
                    rec_ = by_fidx.get(fi_)
                    # no presence record = the scan has no opinion: count the frame as seen so only real "empty" frames are cut
                    seen_cv = True if rec_ is None else bool(rec_.get("mouse_present"))
                    flags_list.append((seen_cv, _ai_confirms(batch_out[bi], args.min_conf)))
                contours_list.extend(batch_contours)
                done_active += len(batch_frames)
                print(f"progress {done_active}/{total}", flush=True)
    finally:
        reader.release()

    if frame_ids:
        _write_contour_sidecar(args.out, frame_ids[0], contours_list)

    px, py, pw, ph = plate_bbox
    meta = {
        "kivagas": f"{px},{py},{pw},{ph}",
        "mod": "hotpad",
        "motor": "Hotpad YOLO-Pose" + (" (High Accuracy)" if args.high_accuracy else ""),
        "pontok": ",".join(HOTPAD_POINTS),
    }
    arr = np.stack(kpts_list, axis=0) if kpts_list else np.zeros((0, n_pts, 3), dtype=np.float64)
    return frame_ids, frame_times, arr, meta, np.array(flags_list, dtype=bool).reshape(-1, 2)


def _resolve_mode(args: argparse.Namespace) -> str:
    if args.mode != "auto":
        return args.mode
    if os.path.basename(args.model).lower().startswith("hotpad"):
        return "hotpad"
    ext = os.path.splitext(args.video)[1].lower()
    if ext in (".mts", ".m2ts") and not args.roi:
        return "moving"
    return "static"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--roi", default="", help="x,y,w,h of the ladder region (empty = auto/whole frame)")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float, default=0.0, help="0 = to the end")
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--min-conf", type=float, default=0.18)
    ap.add_argument("--engine", default="", help="MouseAnalyzer engine folder")
    ap.add_argument("--mode", default="auto", choices=["auto", "static", "moving", "hotpad"])
    ap.add_argument("--calib-params", default="", help="JSON with dark_t, diff_t, ladder_t, fault_pct")
    ap.add_argument("--zoom-imgsz", type=int, default=320)
    ap.add_argument("--no-smooth", action="store_true")
    ap.add_argument("--no-cross-check", action="store_true",
                    help="Do not require the OpenCV detector and the pose network to confirm each other")
    ap.add_argument("--intervals", default="", help="JSON [[t0, t1], ...] intervals to track")
    ap.add_argument("--reg", default="", help="Path to *_ladder_registration.json for moving-camera mm output")
    ap.add_argument("--events", default="", help="Path to *_letra_hibak.csv for moving-camera gate alignment")
    ap.add_argument("--high-accuracy", action="store_true", help="512px zoom, flip-TTA, pure-AI & spike filtering")
    ap.add_argument("--tta", action="store_true", help="Horizontal-flip TTA on zoom crops")
    ap.add_argument("--pure-ai", action="store_true", help="Disable heuristic silhouette/bbox limb fallbacks")
    args = ap.parse_args()
    if args.high_accuracy:
        args.zoom_imgsz = max(args.zoom_imgsz, 512)
        args.min_conf = max(args.min_conf, 0.25)
        args.tta = True
        args.pure_ai = True

    cap = cv2.VideoCapture(args.video)
    if not cap.isOpened():
        sys.exit("A videó nem nyitható meg.")
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0) or 30.0
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    H = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    first = max(0, int(args.start * fps))
    last = int(args.end * fps) if args.end > 0 else (n - 1 if n > 0 else 10 ** 9)

    mode = _resolve_mode(args)
    engine_dir = _infer_engine_dir(args.engine, args.model)
    device = _detect_device()

    try:
        if mode == "hotpad":
            frame_ids, frame_times, raw_arr, meta, flags = _run_hotpad(args, cap, fps, W, H, first, last, device, engine_dir)
        elif mode == "moving":
            frame_ids, frame_times, raw_arr, meta, flags = _run_moving_ladder(args, cap, fps, W, H, first, last, device, engine_dir)
        else:
            frame_ids, frame_times, raw_arr, meta, flags = _run_static_ladder(args, cap, fps, W, H, first, last, device, engine_dir)
    finally:
        cap.release()

    pts_names = meta["pontok"].split(",")
    if len(raw_arr) and not args.no_cross_check and len(flags) == len(raw_arr):
        raw_arr, cc = _cross_check(raw_arr, flags[:, 0], flags[:, 1], fps)
        print(
            f"keresztellenőrzés: {cc['agree']} képkockán egyezik az OpenCV és a póz, "
            f"csak póz: {cc['pose_only']}, csak OpenCV: {cc['cv_only']}, kihagyva: {cc['dropped']}",
            flush=True,
        )
    processed = (
        _postprocess_tracks(raw_arr, smooth=not args.no_smooth, high_accuracy=bool(args.high_accuracy), fps=fps)
        if len(raw_arr) else raw_arr
    )

    tmp = args.out + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        wr = csv.writer(fh, delimiter=";")
        wr.writerow(["Kepkocka", "Ido_mp"] + [f"{p}_{k}" for p in pts_names for k in ("x", "y", "c")])
        wr.writerow([
            "#",
            f"fps={fps:.4f}",
            f"meret={W}x{H}",
            f"kivagas={meta['kivagas']}",
            f"mod={meta['mod']}",
            f"motor={meta['motor']}",
            f"pontok={meta['pontok']}",
        ])
        for row_idx, fi in enumerate(frame_ids):
            t_val = frame_times[row_idx] if row_idx < len(frame_times) else (fi / fps)
            row: list[Any] = [fi, f"{t_val:.4f}"]
            for k in range(len(pts_names)):
                x, y, c = processed[row_idx, k]
                if np.isfinite(x) and np.isfinite(y) and np.isfinite(c):
                    row += [f"{x:.1f}", f"{y:.1f}", f"{c:.2f}"]
                else:
                    row += ["", "", ""]
            wr.writerow(row)
    os.replace(tmp, args.out)
    print(f"progress {len(frame_ids)}/{max(1, len(frame_ids))}", flush=True)
    print(f"kész: {len(frame_ids)} képkocka ({meta['motor']})", flush=True)


if __name__ == "__main__":
    main()
