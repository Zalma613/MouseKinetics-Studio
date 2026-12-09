"""Lightweight real-time pose and gait feedback during camera recording.

Inference runs asynchronously in its own thread on copies of the newest frame so
video capture and raw frame writing are never stalled or altered. Overlay drawings
are applied only to the browser preview JPEG.
"""

from __future__ import annotations

import collections
import math
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

import cv2
import numpy as np

from ...core import device as dev_mod
from ..review import pose as pose_mod

# Skeleton colors (BGR) matching the review canvas palette cleanly
_BONE_BGR = (210, 210, 210)
_BOX_BGR = (190, 192, 91)  # teal accent in BGR
_KPT_BGR = (91, 192, 190)
_PAW_BGR = (154, 199, 108)
_DIP_BGR = (77, 72, 229)


def _angle_deg(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> Optional[float]:
    v1x, v1y = a[0] - b[0], a[1] - b[1]
    v2x, v2y = c[0] - b[0], c[1] - b[1]
    n1, n2 = math.hypot(v1x, v1y), math.hypot(v2x, v2y)
    if n1 < 1e-6 or n2 < 1e-6:
        return None
    cos_v = max(-1.0, min(1.0, (v1x * v2x + v1y * v2y) / (n1 * n2)))
    return math.degrees(math.acos(cos_v))


class LiveAnalyzer:
    """Real-time preview-only pose analyzer (ladder or hotpad)."""

    def __init__(
        self,
        project_root: Optional[Path] = None,
        engine_folder: Optional[Path] = None,
        mode: str = "ladder",
        _predict_override: Optional[
            Callable[[np.ndarray], tuple[Optional[tuple[float, float, float, float]], Optional[np.ndarray]]]
        ] = None,
    ) -> None:
        self.project_root = project_root
        self.engine_folder = engine_folder
        self.mode = "hotpad" if mode == "hotpad" else "ladder"
        self._predict_override = _predict_override
        self._lock = threading.Lock()
        self._model: Any = None
        self._device: str = "cpu"
        self._attempted = False
        self._available = _predict_override is not None
        self._error = ""

        self._box: Optional[tuple[float, float, float, float]] = None
        self._kpts: Optional[np.ndarray] = None
        self._mouse_detected = False
        self._spine_deg: Optional[float] = None
        self._dips_est = 0
        self._paw_hist: collections.deque[float] = collections.deque(maxlen=20)
        self._last_dip_t = -10.0
        self._dip_until = 0.0
        self._prev_t = 0.0
        self._ai_fps = 0.0
        self._enabled = False

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            self._enabled = bool(enabled)

    def set_mode(self, mode: str) -> None:
        norm = "hotpad" if mode == "hotpad" else "ladder"
        with self._lock:
            if norm != self.mode:
                self.mode = norm
                self._model = None
                self._attempted = False
                self._available = self._predict_override is not None
                self._error = ""
                self._box = None
                self._kpts = None
                self._mouse_detected = False
                self._spine_deg = None
                self._paw_hist.clear()

    def reset_recording(self) -> None:
        with self._lock:
            self._dips_est = 0
            self._paw_hist.clear()
            self._last_dip_t = -10.0
            self._dip_until = 0.0

    def _ensure_model(self) -> bool:
        if self._predict_override is not None:
            self._available = True
            return True
        if self._model is not None:
            return True
        if self._attempted:
            return False
        self._attempted = True

        pose_mode = "hotpad" if self.mode == "hotpad" else "static"
        if self.engine_folder is None:
            self._available = False
            self._error = "Analysis engine not found"
            return False
        mpath, _ = pose_mod.resolve_model(self.engine_folder, pose_mode, self.project_root)
        if mpath is None or not mpath.is_file():
            self._available = False
            self._error = "Pose model weights missing"
            return False
        try:
            from ultralytics import YOLO  # noqa: PLC0415

            info = dev_mod.detect_device()
            self._device = str(info.get("device") or "cpu")
            self._model = YOLO(str(mpath))
            self._available = True
            self._error = ""
            return True
        except Exception as exc:  # noqa: BLE001
            self._available = False
            self._error = f"Live AI unavailable ({type(exc).__name__}: {str(exc)[:80]})"
            return False

    def process_frame(self, frame_bgr: np.ndarray, now: Optional[float] = None) -> None:
        t_now = time.monotonic() if now is None else float(now)
        if not self._ensure_model():
            return
        ih, iw = frame_bgr.shape[:2]
        if iw < 16 or ih < 16:
            return
        scale = min(1.0, 640.0 / float(iw))
        small = (
            cv2.resize(frame_bgr, (int(round(iw * scale)), int(round(ih * scale))), interpolation=cv2.INTER_AREA)
            if scale < 1.0
            else frame_bgr
        )
        n_pts = 8 if self.mode == "hotpad" else 9
        box: Optional[tuple[float, float, float, float]] = None
        kpts: Optional[np.ndarray] = None

        try:
            if self._predict_override is not None:
                box, kpts = self._predict_override(small)
            else:
                res = self._model.predict(small, imgsz=320, conf=0.25, verbose=False, device=self._device)
                if res and res[0].boxes is not None and len(res[0].boxes) > 0:
                    boxes = res[0].boxes.xyxy.cpu().numpy()
                    confs = (
                        res[0].boxes.conf.cpu().numpy()
                        if res[0].boxes.conf is not None
                        else np.ones(len(boxes), dtype=np.float32)
                    )
                    best_i = int(np.argmax(confs))
                    x1, y1, x2, y2 = [float(v) for v in boxes[best_i]]
                    box = (x1, y1, max(1.0, x2 - x1), max(1.0, y2 - y1))
                    kp = getattr(res[0], "keypoints", None)
                    if kp is not None and kp.xy is not None and len(kp.xy) > best_i:
                        kxy = kp.xy[best_i].cpu().numpy()
                        kcf = (
                            kp.conf[best_i].cpu().numpy()
                            if getattr(kp, "conf", None) is not None
                            else np.ones(len(kxy), dtype=np.float32)
                        )
                        arr = np.full((n_pts, 3), np.nan, dtype=np.float64)
                        for k in range(min(n_pts, len(kxy))):
                            if float(kxy[k][0]) > 1.0 and float(kxy[k][1]) > 1.0 and float(kcf[k]) >= 0.2:
                                arr[k] = [float(kxy[k][0]), float(kxy[k][1]), float(kcf[k])]
                        kpts = arr
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._error = str(exc)[:120]
            return

        inv = 1.0 / scale
        full_box = (box[0] * inv, box[1] * inv, box[2] * inv, box[3] * inv) if box is not None else None
        full_kpts: Optional[np.ndarray] = None
        if kpts is not None:
            full_kpts = np.array(kpts, dtype=np.float64, copy=True)
            finite = np.isfinite(full_kpts[:, 0]) & np.isfinite(full_kpts[:, 1])
            full_kpts[finite, 0] *= inv
            full_kpts[finite, 1] *= inv

        spine_deg: Optional[float] = None
        if full_kpts is not None:
            idx_trio = (3, 4, 7) if self.mode == "hotpad" else (2, 4, 5)
            pts_ok = [full_kpts[i] for i in idx_trio]
            if all(np.isfinite(p[0]) and np.isfinite(p[1]) for p in pts_ok):
                ang = _angle_deg((float(pts_ok[0][0]), float(pts_ok[0][1])),
                                 (float(pts_ok[1][0]), float(pts_ok[1][1])),
                                 (float(pts_ok[2][0]), float(pts_ok[2][1])))
                if ang is not None:
                    spine_deg = round(ang, 1)

        with self._lock:
            self._box = full_box
            self._kpts = full_kpts
            self._mouse_detected = full_box is not None or (full_kpts is not None and bool(np.any(np.isfinite(full_kpts[:, 0]))))
            self._spine_deg = spine_deg

            if self.mode == "ladder" and full_kpts is not None:
                paw_ys = [
                    float(full_kpts[k, 1])
                    for k in (3, 6)
                    if np.isfinite(full_kpts[k, 1])
                ]
                if paw_ys:
                    deepest = max(paw_ys)
                    normal_y = min(paw_ys)
                    body_h = full_box[3] if full_box is not None else 45.0
                    thresh = max(12.0, 0.28 * body_h)
                    if self._paw_hist:
                        base_y = float(np.median(self._paw_hist))
                        if deepest - base_y > thresh and (t_now - self._last_dip_t) >= 0.6:
                            self._dips_est += 1
                            self._last_dip_t = t_now
                            self._dip_until = t_now + 0.9
                    if not self._paw_hist or normal_y <= float(np.median(self._paw_hist)) + 8.0:
                        self._paw_hist.append(normal_y)

            if self._prev_t > 0.0:
                dt_s = t_now - self._prev_t
                if 0.01 <= dt_s <= 2.5:
                    inst = 1.0 / dt_s
                    self._ai_fps = inst if self._ai_fps <= 0 else (0.7 * self._ai_fps + 0.3 * inst)
            self._prev_t = t_now

    def draw_overlay(self, img_bgr: np.ndarray, orig_w: int, orig_h: int) -> None:
        """Draws pose skeleton, bbox, and English HUD telemetry onto a preview JPEG copy."""
        if orig_w <= 0 or orig_h <= 0:
            return
        with self._lock:
            box = self._box
            kpts = None if self._kpts is None else self._kpts.copy()
            detected = self._mouse_detected
            spine = self._spine_deg
            dips = self._dips_est
            ai_fps = self._ai_fps
            dip_active = time.monotonic() < self._dip_until
            err = self._error
            mode = self.mode

        ph, pw = img_bgr.shape[:2]
        sx, sy = pw / float(orig_w), ph / float(orig_h)

        if box is not None:
            x1 = int(round(box[0] * sx))
            y1 = int(round(box[1] * sy))
            x2 = int(round((box[0] + box[2]) * sx))
            y2 = int(round((box[1] + box[3]) * sy))
            cv2.rectangle(img_bgr, (x1, y1), (x2, y2), _DIP_BGR if dip_active else _BOX_BGR, 2)

        if kpts is not None:
            bones = pose_mod.HOTPAD_BONES if mode == "hotpad" else pose_mod.BONES
            pts_names = pose_mod.HOTPAD_POINTS if mode == "hotpad" else pose_mod.POINTS
            for ia, ib in bones:
                if ia < len(kpts) and ib < len(kpts):
                    if np.isfinite(kpts[ia, 0]) and np.isfinite(kpts[ib, 0]):
                        pa = (int(round(kpts[ia, 0] * sx)), int(round(kpts[ia, 1] * sy)))
                        pb = (int(round(kpts[ib, 0] * sx)), int(round(kpts[ib, 1] * sy)))
                        cv2.line(img_bgr, pa, pb, _BONE_BGR, 2, cv2.LINE_AA)
            for k in range(min(len(kpts), len(pts_names))):
                if np.isfinite(kpts[k, 0]) and np.isfinite(kpts[k, 1]):
                    pt = (int(round(kpts[k, 0] * sx)), int(round(kpts[k, 1] * sy)))
                    is_paw = mode != "hotpad" and k in (3, 6)
                    col = _DIP_BGR if (is_paw and dip_active) else (_PAW_BGR if is_paw else _KPT_BGR)
                    cv2.circle(img_bgr, pt, 4, col, -1, cv2.LINE_AA)

        # Compact English HUD badge in top-right corner
        if err:
            hud = f"LIVE AI: {err[:36]}"
        elif detected:
            parts = [f"LIVE AI ({ai_fps:.1f} fps)" if ai_fps > 0 else "LIVE AI"]
            if spine is not None:
                parts.append(f"Spine: {spine:.0f} deg")
            if mode == "ladder":
                parts.append(f"Dips: {dips}")
            hud = " | ".join(parts)
        else:
            hud = "LIVE AI: searching..."

        font = cv2.FONT_HERSHEY_SIMPLEX
        (tw, th), _ = cv2.getTextSize(hud, font, 0.52, 1)
        x0 = max(8, pw - tw - 22)
        cv2.rectangle(img_bgr, (x0 - 6, 8), (pw - 8, th + 20), (18, 18, 22), -1)
        cv2.putText(img_bgr, hud, (x0, th + 13), font, 0.52, (240, 240, 245), 1, cv2.LINE_AA)
        if dip_active and mode == "ladder":
            cv2.rectangle(img_bgr, (x0 - 6, th + 24), (x0 + 104, th + 48), _DIP_BGR, -1)
            cv2.putText(img_bgr, "PAW DIP!", (x0, th + 41), font, 0.52, (255, 255, 255), 2, cv2.LINE_AA)

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self._enabled,
                "mode": self.mode,
                "ready": self._available,
                "mouse_detected": self._mouse_detected,
                "spine_deg": self._spine_deg,
                "dips_est": self._dips_est,
                "paw_dip": time.monotonic() < self._dip_until,
                "ai_fps": round(self._ai_fps, 1),
                "error": self._error,
            }
