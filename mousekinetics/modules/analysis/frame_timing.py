"""Frame timing of a recording: variable frame rate (VFR) check and a constant-rate copy for the analysis.

Phone cameras often record with a variable frame rate: the time between two frames changes, and frames are dropped
when the light is low or the phone is busy. The engines compute the time of a frame as ``frame index / fps``; on such
a video that time drifts away from the real one (the presentation timestamps), and with it the times of the events
and the hot-plate latencies.

``probe`` reads the presentation timestamp of every video packet with FFmpeg (stream copy, nothing is decoded, so it
takes seconds) and measures how far ``index / fps`` gets from them. When the drift is more than one frame, the
analysis gets a constant-frame-rate copy (``cfr_copy``): every frame placed at its real time, at the video's own rate.
The original recording is never changed.
"""

from __future__ import annotations

import json
import shutil
import statistics
import subprocess
from pathlib import Path
from typing import Any, Callable, Optional

CFR_DIR = ".cfr"  # dot: the engines' folder scans and the backup leave it alone
STANDARD_RATES = (23.976, 24.0, 25.0, 29.97, 30.0, 48.0, 50.0, 59.94, 60.0, 90.0, 100.0, 119.88, 120.0, 240.0)
MAX_DRIFT_FRAMES = 1.0  # more than this many frame intervals between index / fps and the real time = VFR
CACHE_VERSION = 1


def ffmpeg_exe() -> Optional[str]:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg  # noqa: PLC0415

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001 - optional dependency
        return None


def nominal_fps(path: Path) -> float:
    """The frame rate OpenCV reports, i.e. the one the engines divide by."""
    import cv2  # noqa: PLC0415

    cap = cv2.VideoCapture(str(path))
    try:
        return float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
    finally:
        cap.release()


def packet_times(path: Path, exe: Optional[str] = None) -> list[float]:
    """Presentation times (s) of the first video stream's frames, sorted, from 0."""
    exe = exe or ffmpeg_exe()
    if exe is None:
        raise RuntimeError("Nincs FFmpeg ezen a gépen (pip install imageio-ffmpeg)")
    cmd = [exe, "-v", "error", "-nostdin", "-i", str(path), "-map", "0:v:0", "-c", "copy", "-f", "framecrc", "-"]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError((res.stderr.strip().splitlines() or ["FFmpeg hiba"])[-1])
    tb = None
    pts: list[int] = []
    for line in res.stdout.splitlines():
        if line.startswith("#tb"):
            num, _, den = line.split(":", 1)[1].strip().partition("/")
            tb = float(num) / float(den)
            continue
        if not line or line.startswith("#"):
            continue
        parts = [x.strip() for x in line.split(",")]
        if len(parts) < 3:
            continue
        try:
            pts.append(int(parts[2]))
        except ValueError:
            try:
                pts.append(int(parts[1]))  # no pts: the decode time is the best we have
            except ValueError:
                continue
    if tb is None or not pts:
        return []
    pts.sort()
    return [(p - pts[0]) * tb for p in pts]


def snap_rate(fps: float) -> float:
    """The standard frame rate nearest to ``fps`` (within 2 %), else ``fps`` rounded to 3 decimals."""
    if fps <= 0:
        return fps
    best = min(STANDARD_RATES, key=lambda r: abs(r - fps))
    return best if abs(best - fps) / fps <= 0.02 else round(fps, 3)


def analyse(times: list[float], fps: float) -> dict[str, Any]:
    """Drift between ``index / fps`` and the real frame times, and whether that makes the video VFR."""
    n = len(times)
    out: dict[str, Any] = {"frames": n, "fps_nominal": round(fps, 4) if fps else None, "fps_measured": None,
                           "drift_max_ms": None, "irregular_pct": None, "vfr": False}
    if n < 3:
        return out
    dts = [b - a for a, b in zip(times, times[1:], strict=False) if b > a]
    if not dts:
        return out
    med = statistics.median(dts)
    measured = 1.0 / med if med > 0 else 0.0
    out["fps_measured"] = round(measured, 3)
    out["irregular_pct"] = round(100.0 * sum(1 for d in dts if abs(d - med) > 0.25 * med) / len(dts), 1)
    rate = fps if fps and fps > 0 else measured
    if rate <= 0:
        return out
    drift = max(abs(t - i / rate) for i, t in enumerate(times))
    out["drift_max_ms"] = round(1000.0 * drift, 1)
    out["vfr"] = drift > MAX_DRIFT_FRAMES / rate
    out["fps_target"] = snap_rate(measured or rate)
    return out


def probe(path: Path) -> dict[str, Any]:
    """``analyse`` of one recording; ``{"vfr": False, "error": ...}`` when it cannot be read."""
    try:
        return analyse(packet_times(path), nominal_fps(path))
    except (OSError, RuntimeError, ValueError) as exc:
        return {"vfr": False, "error": str(exc)}


def _num(v: float) -> str:
    return f"{v:g}".replace(".", ",")


def _source_key(src: Path) -> dict[str, Any]:
    st = src.stat()
    return {"source": str(src.resolve()), "size": st.st_size, "mtime_ns": st.st_mtime_ns, "v": CACHE_VERSION}


def convert_cfr(src: Path, dst: Path, fps: float, exe: Optional[str] = None) -> None:
    """Constant-frame-rate H.264 copy of ``src`` at ``fps``, same picture size, high quality, audio kept."""
    exe = exe or ffmpeg_exe()
    if exe is None:
        raise RuntimeError("Nincs FFmpeg ezen a gépen (pip install imageio-ffmpeg)")
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.stem + ".tmp" + dst.suffix)
    cmd = [exe, "-y", "-v", "error", "-nostdin", "-i", str(src), "-map", "0:v:0", "-map", "0:a:0?",
           "-vf", f"fps={fps:g}", "-c:v", "libx264", "-preset", "fast", "-crf", "14", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(tmp)]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0 or not tmp.is_file():
        tmp.unlink(missing_ok=True)
        raise RuntimeError("Az állandó képkockasebességű másolat nem készült el: "
                           + (res.stderr.strip().splitlines() or ["ismeretlen hiba"])[-1])
    tmp.replace(dst)


def cfr_copy(src: Path, cache_dir: Path, stem: str, info: dict[str, Any],
             log: Callable[[str], None] = lambda _m: None) -> Path:
    """The constant-rate copy of ``src`` in ``cache_dir`` (made now, or reused when the source has not changed)."""
    fps = float(info.get("fps_target") or info.get("fps_measured") or info.get("fps_nominal") or 30.0)
    dst = cache_dir / f"{stem}.mp4"
    meta_file = cache_dir / f"{stem}.json"
    key = {**_source_key(src), "fps": fps}
    try:
        if dst.is_file() and json.loads(meta_file.read_text(encoding="utf-8")).get("key") == key:
            log(f"⏱️ {src.name}: az állandó {_num(fps)} fps-es másolat már megvan, azt használom")
            return dst
    except (OSError, ValueError):
        pass
    drift = info.get("drift_max_ms")
    drift_txt = f"{float(drift):.0f} ms" if drift is not None else "?"
    log(f"⏱️ {src.name}: változó képkockasebesség (az időpontok eltérése legfeljebb {drift_txt}); "
        f"állandó {_num(fps)} fps-es másolat készül az elemzéshez…")
    convert_cfr(src, dst, fps)
    meta_file.write_text(json.dumps({"key": key, "probe": info}, ensure_ascii=False, indent=2), encoding="utf-8")
    return dst
