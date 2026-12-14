"""Check of a finished (phone) recording, right after it has been saved, while the animal is still at hand.

It reads the file itself, so it also finds what the live picture cannot show: a missing sound track (the hot-plate beep
is measured from it), a frame rate below what was asked for, uneven frame times and a dark or unsharp film.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

import cv2

from ..analysis import frame_timing
from .quality import QualitySettings, exposure, sharpness, small_grey

SAMPLES = 8


def has_audio(path: Path) -> bool:
    exe = frame_timing.ffmpeg_exe()
    if exe is None:
        return False
    res = subprocess.run([exe, "-hide_banner", "-nostdin", "-i", str(path)], capture_output=True, text=True, check=False)
    return bool(re.search(r"Stream #\S+.*Audio:", res.stderr or ""))


def picture(path: Path) -> dict[str, Any]:
    """Sharpness and light from a few frames spread over the film."""
    cap = cv2.VideoCapture(str(path))
    try:
        if not cap.isOpened():
            raise ValueError("a fájl nem nyitható meg")
        n = max(0, int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0))
        fps = max(0.0, float(cap.get(cv2.CAP_PROP_FPS) or 0.0))
        sharp: list[float] = []
        means: list[float] = []
        clipped: list[float] = []
        positions = [int(n * (i + 0.5) / SAMPLES) for i in range(SAMPLES)] if n > SAMPLES else []
        for pos in positions:
            cap.set(cv2.CAP_PROP_POS_FRAMES, pos)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            g = small_grey(frame)
            sharp.append(sharpness(g))
            mean, clip = exposure(g)
            means.append(mean)
            clipped.append(clip)
        return {"frames": n, "fps_file": round(fps, 2), "duration_s": round(n / fps, 1) if fps > 0 else 0.0,
                "sharpness": round(sorted(sharp)[len(sharp) // 2], 1) if sharp else None,
                "brightness": round(sum(means) / len(means), 1) if means else None,
                "clipped": round(max(clipped), 3) if clipped else None}
    finally:
        cap.release()


def check(path: Path, want_audio: bool = False, want_fps: float = 0.0) -> dict[str, Any]:
    """Facts about the saved file and a list of problems in plain words (empty = fine)."""
    out: dict[str, Any] = {"file": path.name}
    problems: list[str] = []
    try:
        out.update(picture(path))
    except (OSError, ValueError) as exc:
        return {"file": path.name, "problems": [f"A videó nem olvasható: {exc}"]}
    if not out.get("frames"):
        problems.append("A videóban nincs egyetlen képkocka sem")
    out["audio"] = has_audio(path)
    if want_audio and not out["audio"]:
        problems.append("Nincs hang a videóban, a csippanásból nem mérhető a késleltetés")
    timing = frame_timing.probe(path)
    out["vfr"] = bool(timing.get("vfr"))
    out["fps_real"] = timing.get("fps_measured")
    if timing.get("vfr"):
        problems.append("Változó képkockasebesség: az elemzés előtt állandó sebességű másolat készül")
    rate = out.get("fps_real") or out.get("fps_file")
    if want_fps and rate and rate < 0.85 * want_fps:
        problems.append(f"Csak {rate:.0f} kép/s a kért {want_fps:.0f} helyett")
    s = QualitySettings()
    if out.get("sharpness") is not None and out["sharpness"] < s.min_sharpness:
        problems.append("Életlen film")
    if out.get("brightness") is not None:
        if out["brightness"] < s.dark_mean:
            problems.append("Túl sötét film")
        elif out["brightness"] > s.bright_mean or (out.get("clipped") or 0) > s.max_clipped:
            problems.append("Túlexponált film")
    out["problems"] = problems
    return out
