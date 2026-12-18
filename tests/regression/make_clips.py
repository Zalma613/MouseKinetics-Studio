"""Synthetic hot plate clips for the regression job (no real recordings: this repository is public).

A black plate on a cardboard background with a grey ellipse for the animal. Every clip is drawn by a formula, so the
true time the animal leaves the plate is known: the analysis must find it within a tolerance. Nothing here is random.

``python tests/regression/make_clips.py <output folder>``
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import cv2
import numpy as np

W, H, FPS = 360, 640, 30


def background() -> np.ndarray:
    bg = np.full((H, W, 3), (145, 195, 225), np.uint8)
    cv2.rectangle(bg, (55, 20), (W - 55, H - 30), (38, 38, 40), -1)
    cv2.circle(bg, (W // 2, H // 2), 45, (195, 195, 198), -1)
    cv2.circle(bg, (W // 2, 18), 38, (150, 198, 225), -1)
    return bg


def mouse(frame: np.ndarray, cx: float, cy: float, angle: float = 90.0, length: int = 70, width: int = 32) -> None:
    rad = math.radians(angle)
    a1, a2 = length // 2, width // 2
    cv2.ellipse(frame, (int(cx), int(cy)), (a1, a2), angle, 0, 360, (120, 120, 125), -1)
    cv2.line(frame, (int(cx), int(cy)), (int(cx - math.cos(rad) * (a1 + 35)), int(cy - math.sin(rad) * (a1 + 35))),
             (180, 165, 185), 3)


# name -> (seconds, the animal is put on the plate at, taken off at, path of the animal while on it)
CLIPS = {
    "sziv_A": (12.0, 1.0, 9.0, lambda t: (180.0, 200.0 + (60.0 * math.sin(t) if t > 4.0 else 0.0))),
    "sziv_B": (10.0, 0.5, 7.0, lambda t: (180.0 + 40.0 * math.sin(t * 1.3), 260.0 + 50.0 * math.cos(t * 0.9))),
    "sziv_C": (14.0, 1.5, 11.0, lambda t: (180.0, 380.0 - 12.0 * t)),
}


def make_clip(path: Path, seconds: float, put: float, off: float, track) -> None:
    bg = background()
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    for k in range(int(seconds * FPS)):
        t = k / FPS
        frame = bg.copy()
        if put <= t < off:
            mouse(frame, *track(t))
        vw.write(frame)
    vw.release()


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name, (seconds, put, off, track) in CLIPS.items():
        make_clip(out / f"{name}.mp4", seconds, put, off, track)
        print("wrote", out / f"{name}.mp4")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
