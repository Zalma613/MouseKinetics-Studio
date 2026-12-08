"""Live image checks while recording, so a bad video is noticed before the animal has run.

Each check works on a small grey copy of the newest frame (about 640 px wide) a few times per second:

- sharpness: variance of the Laplacian, also compared with the best value of the last minute (a sudden drop means
  the focus moved or the lens fogged);
- exposure: mean brightness and the share of burnt-out pixels;
- camera movement: shift between two checked frames (phase correlation) — off for a moving (tracking) camera;
- frame rate: the frames the camera really delivers per second against the rate it was set to;
- set-up: the view compared with a reference picture (taken when card watching starts, or on request), so a camera
  bumped between two animals is noticed — off for a moving camera;
- markers: how many of the project's ArUco markers are visible, when the project uses them.
"""

from __future__ import annotations

import collections
import time
from dataclasses import dataclass, field
from typing import Any, Optional

import cv2
import numpy as np

WIDTH = 640


@dataclass
class QualitySettings:
    moving_camera: bool = False
    min_sharpness: float = 40.0
    dark_mean: float = 45.0
    bright_mean: float = 215.0
    max_clipped: float = 0.04
    max_shift_px: float = 4.0
    max_setup_shift_px: float = 6.0
    min_fps_ratio: float = 0.85
    moving_min_sharpness: float = 12.0  # a panning camera blurs; only a really unsharp picture is flagged


def small_grey(frame: np.ndarray) -> np.ndarray:
    g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    if g.shape[1] > WIDTH:
        f = WIDTH / g.shape[1]
        g = cv2.resize(g, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    return g


def sharpness(g: np.ndarray) -> float:
    return float(cv2.Laplacian(g, cv2.CV_64F).var())


def exposure(g: np.ndarray) -> tuple[float, float]:
    return float(g.mean()), float((g >= 250).mean())


def shift(a: np.ndarray, b: np.ndarray) -> float:
    if a.shape != b.shape:
        return 0.0
    win = cv2.createHanningWindow((a.shape[1], a.shape[0]), cv2.CV_64F)
    (dx, dy), _ = cv2.phaseCorrelate(a.astype(np.float64), b.astype(np.float64), win)
    return float(np.hypot(dx, dy))


@dataclass
class QualityMonitor:
    settings: QualitySettings = field(default_factory=QualitySettings)
    nominal_fps: float = 30.0
    marker_dictionary: Optional[str] = None
    _prev: Optional[np.ndarray] = None
    _sharp_hist: collections.deque = field(default_factory=lambda: collections.deque(maxlen=120))
    _frames: collections.deque = field(default_factory=lambda: collections.deque(maxlen=200))
    _detector: Any = None
    reference: Optional[np.ndarray] = None
    last: dict[str, Any] = field(default_factory=dict)
    # share of checks with a warning during the current recording
    _rec_counts: collections.Counter = field(default_factory=collections.Counter)
    _rec_n: int = 0

    def frame_arrived(self, t: float) -> None:
        self._frames.append(t)

    def measured_fps(self) -> Optional[float]:
        if len(self._frames) < 20:
            return None
        span = self._frames[-1] - self._frames[0]
        return (len(self._frames) - 1) / span if span > 0 else None

    def _markers(self, g: np.ndarray) -> Optional[int]:
        if not self.marker_dictionary:
            return None
        if self._detector is None:
            d = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, self.marker_dictionary))
            self._detector = cv2.aruco.ArucoDetector(d, cv2.aruco.DetectorParameters())
        _, ids, _ = self._detector.detectMarkers(g)
        return 0 if ids is None else len(ids)

    def check(self, frame: np.ndarray, now: Optional[float] = None) -> dict[str, Any]:
        s = self.settings
        g = small_grey(frame)
        checks: list[dict[str, Any]] = []

        sh = sharpness(g)
        self._sharp_hist.append(sh)
        best = max(self._sharp_hist)
        if sh < (s.moving_min_sharpness if s.moving_camera else s.min_sharpness):
            checks.append({"key": "focus", "label": "Élesség", "state": "bad", "text": "Életlen kép"})
        elif not s.moving_camera and len(self._sharp_hist) >= 10 and sh < 0.45 * best:
            checks.append({"key": "focus", "label": "Élesség", "state": "warn", "text": "Romlott az élesség"})
        else:
            checks.append({"key": "focus", "label": "Élesség", "state": "ok", "text": "Éles"})

        mean, clipped = exposure(g)
        if mean < s.dark_mean:
            checks.append({"key": "light", "label": "Fény", "state": "bad", "text": "Túl sötét"})
        elif mean > s.bright_mean or clipped > s.max_clipped:
            checks.append({"key": "light", "label": "Fény", "state": "warn", "text": "Túlexponált, beégett részek"})
        else:
            checks.append({"key": "light", "label": "Fény", "state": "ok", "text": "Rendben"})

        if not s.moving_camera:
            mv = shift(self._prev, g) if self._prev is not None else 0.0
            checks.append({"key": "shake", "label": "Kamera", "state": "warn" if mv > s.max_shift_px else "ok",
                           "text": f"Elmozdult ({mv:.0f} px)" if mv > s.max_shift_px else "Áll"})
        self._prev = g

        fps = self.measured_fps()
        if fps is not None:
            ok = fps >= s.min_fps_ratio * self.nominal_fps
            checks.append({"key": "fps", "label": "Képkocka/s", "state": "ok" if ok else "warn",
                           "text": f"{fps:.0f}" if ok else f"Csak {fps:.0f} a beállított {self.nominal_fps:.0f} helyett"})

        if not s.moving_camera and self.reference is not None:
            d = shift(self.reference, g)
            moved = d > s.max_setup_shift_px
            checks.append({"key": "setup", "label": "Beállítás", "state": "warn" if moved else "ok",
                           "text": f"Elmozdult a rögzített beállításhoz képest ({d:.0f} px)" if moved else "Mint a rögzítéskor"})

        n_markers = self._markers(g)
        if n_markers is not None:
            checks.append({"key": "markers", "label": "Markerek", "state": "ok" if n_markers >= 2 else "warn",
                           "text": f"{n_markers} látszik" if n_markers >= 2 else f"Csak {n_markers} látszik"})

        worst = "bad" if any(c["state"] == "bad" for c in checks) else "warn" if any(c["state"] == "warn" for c in checks) else "ok"
        self.last = {"state": worst, "checks": checks, "time": now if now is not None else time.monotonic()}
        if self._rec_n >= 0:
            self._rec_n += 1
            for c in checks:
                if c["state"] != "ok":
                    self._rec_counts[c["text"].split(" (")[0]] += 1
        return self.last

    def set_reference(self, frame: np.ndarray) -> None:
        self.reference = small_grey(frame)

    def start_recording(self) -> None:
        self._rec_counts.clear()
        self._rec_n = 0

    def recording_summary(self) -> str:
        """Problems seen in more than 10 % of the checks of a recording, e.g. 'Életlen kép 35%'."""
        if self._rec_n <= 0:
            return ""
        parts = [f"{k} {v / self._rec_n:.0%}" for k, v in self._rec_counts.most_common() if v / self._rec_n > 0.10]
        return "; ".join(parts)
