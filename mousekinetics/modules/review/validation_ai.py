"""The AI as a blind scorer of the validation sample: it watches the whole video and marks the foot faults itself.

The model gets the whole video as contact sheets (``FPS`` frames a second, ``RUN_FPS`` inside the stretches where the engine
saw a run; ``TILES`` frames per sheet, every frame numbered, cropped to the ladder strip) and lists, per sheet, the foot
faults it sees: the number of the frame where the paw is first clearly below the rung line,
and the limb. It never sees the detector's events or any person's marks. Its marks are kept apart in
``atnezes_validacio_ai.json`` and are **not** one of the two human scorers: they never enter the human reference. The
report compares them with that reference, which says whether the AI could stand in for a scorer.

Privacy as in ``ai_verdict``: frames leave the machine only with ``confirm_upload`` (a local server needs none), and no
file names, animal IDs or groups are sent.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
from pathlib import Path
from typing import Any, Callable, Optional

import cv2
import numpy as np

from ...core.fsutil import atomic_write_text
from . import pose, pose_ai, review
from .ai_verdict import ConsentRequired, _is_remote

AI_SCORE_FILE = "atnezes_validacio_ai.json"
FPS = 4.0  # frames a second shown to the model over the whole video
RUN_FPS = 12.0  # denser inside the engine's runs: a slip lasts 100-300 ms (the engine only sets the density, not what is watched)
TILES = 8  # frames per sheet (2 rows of 4)
TILE_W = 420  # a full frame is shrunk to this width
TILE_W_CROP = 640  # a frame cropped to the ladder strip keeps more pixels on the mouse and the paws
MAX_SHEETS = 200  # a hard stop for very long videos: a record that hits it is flagged `truncated` and kept out of the report
MERGE_S = 0.4  # marks of the same limb this close are one fault seen on neighbouring frames


def load(folder: Path) -> Optional[dict[str, Any]]:
    try:
        d = json.loads((folder / AI_SCORE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and d.get("complete") else None


def _schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "faults": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "frame": {"type": "integer", "description": "Number of the frame where the fault is first clearly visible."},
                        "limb": {"type": "string", "enum": ["FOREPAW", "HINDPAW", "UNKNOWN"]},
                        "confidence": {"type": "number"},
                    },
                    "required": ["frame", "limb", "confidence"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["faults"],
        "additionalProperties": False,
    }


def _prompt(n: int) -> str:
    return (
        "You are scoring a video of a laboratory mouse walking on a horizontal ladder (side view). "
        f"The image is a grid of {n} consecutive video frames, numbered 1 to {n} in reading order (left to right, "
        "top to bottom); the numbers are burned into the top left corner of each frame. "
        "A foot fault is when a paw misses a rung or slips off it, so that the paw drops below the rung line. "
        "List every distinct foot fault you can see in these frames. Give the number of the frame where the paw is first "
        "clearly below the rung line, and the limb (FOREPAW = front paw, HINDPAW = hind paw, UNKNOWN if you cannot tell). "
        "A paw that only touches or crosses a rung normally is not a fault. If the same slip is visible on several "
        "neighbouring frames, list it once. If there is no fault, return an empty list. "
        "Give `confidence` between 0 and 1. Respond strictly with JSON: {\"faults\": [{\"frame\": ..., \"limb\": ..., "
        "\"confidence\": ...}]}."
    )


def _roi(folder: Path, shape: tuple[int, ...]) -> Optional[tuple[int, int, int, int]]:
    """The ladder strip the engine calibrated for this video (padded), as x0, y0, x1, y1; None when there is none."""
    try:
        rx, ry, rw, rh = (int(float(v)) for v in pose.engine_roi(folder).split(","))
    except (ValueError, OSError):
        return None
    if rw <= 0 or rh <= 0:
        return None
    h, w = shape[:2]
    x0, y0 = max(0, rx - int(0.1 * rw)), max(0, ry - int(0.25 * rh))
    x1, y1 = min(w, rx + rw + int(0.1 * rw)), min(h, ry + rh + int(0.35 * rh))
    return (x0, y0, x1, y1) if x1 - x0 >= 32 and y1 - y0 >= 32 else None


def _read_frames(cap: cv2.VideoCapture, times: list[float], fps: float, deint: bool) -> list[Optional[np.ndarray]]:
    """The frames at the given (ascending) times: one jump to the first, then read on without jumping (a jump on an
    MTS/H.264 file is not always exact; reading is)."""
    idx = [max(0, int(round(t * fps))) for t in times]
    out: list[Optional[np.ndarray]] = []
    if not idx:
        return out
    cap.set(cv2.CAP_PROP_POS_FRAMES, idx[0])
    pos = idx[0]
    last: Optional[np.ndarray] = None
    for want in idx:
        while pos <= want:
            ok, fr = cap.read()
            if not ok or fr is None:
                last = None
                pos = want + 1
                break
            last = fr
            pos += 1
        out.append(None if last is None else (pose_ai._deinterlace_blend(last) if deint else last))
    return out


def _segments(folder: Path, duration: float) -> list[tuple[float, float, float]]:
    """The whole video as (start, end, frames a second): ``RUN_FPS`` in the engine's runs, ``FPS`` elsewhere. A run the
    engine missed is still watched, only less densely."""
    try:
        runs = review.load_events(folder).get("runs") or []
    except (OSError, ValueError):
        runs = []
    dense = sorted((max(0.0, float(r["start"]) - 0.5), min(duration, float(r["end"]) + 0.5)) for r in runs
                   if r.get("start") is not None and r.get("end") is not None)
    merged: list[list[float]] = []
    for a, b in dense:
        if b <= a:
            continue
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    out: list[tuple[float, float, float]] = []
    t = 0.0
    for a, b in merged:
        if a > t:
            out.append((t, a, FPS))
        out.append((a, b, RUN_FPS))
        t = b
    if t < duration:
        out.append((t, duration, FPS))
    return out or [(0.0, duration, FPS)]


def _sheet(cap: cv2.VideoCapture, times: list[float], fps: float, deint: bool,
           roi: Optional[tuple[int, int, int, int]] = None) -> Optional[np.ndarray]:
    tiles: list[np.ndarray] = []
    tw = TILE_W_CROP if roi else TILE_W
    for i, fr in enumerate(_read_frames(cap, times, fps, deint), start=1):
        if fr is None:
            continue
        if roi:
            fr = fr[roi[1]:roi[3], roi[0]:roi[2]]
        h = max(2, int(round(fr.shape[0] * tw / fr.shape[1])))
        tile = cv2.resize(fr, (tw, h), interpolation=cv2.INTER_AREA)
        cv2.rectangle(tile, (0, 0), (34, 26), (0, 0, 0), -1)
        cv2.putText(tile, str(i), (4, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2, cv2.LINE_AA)
        tiles.append(tile)
    if not tiles:
        return None
    hmax = max(t.shape[0] for t in tiles)
    tiles = [cv2.copyMakeBorder(t, 0, hmax - t.shape[0], 0, 0, cv2.BORDER_CONSTANT, value=(0, 0, 0)) for t in tiles]
    blank = np.zeros_like(tiles[0])
    cols = TILES // 2
    while len(tiles) < TILES:
        tiles.append(blank)
    return np.vstack([np.hstack(tiles[r * cols:(r + 1) * cols]) for r in range(2)])


def merge_marks(marks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One mark per fault: marks within ``MERGE_S`` are the same fault when they name the same limb or either one does
    not know the limb (``PAW``); the earliest time is kept, with the specific limb if one of them has it."""
    out: list[dict[str, Any]] = []
    for m in sorted(marks, key=lambda x: x["t"]):
        for o in out:
            if abs(o["t"] - m["t"]) <= MERGE_S and (o["code"] == m["code"] or "PAW" in (o["code"], m["code"])):
                if o["code"] == "PAW":
                    o["code"] = m["code"]
                break
        else:
            out.append(dict(m))
    return out


def score_recording(
    p: Any,
    folder: Path,
    video: Path,
    confirm_upload: bool = False,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    base_url: Optional[str] = None,
    _http_override: Optional[Callable[[str, dict[str, str], dict[str, Any], int], dict[str, Any]]] = None,
    _client_override: Any = None,
) -> dict[str, Any]:
    """Watch one sampled ladder video and store the AI's marks. Returns the stored record."""
    from ...core import audit  # noqa: PLC0415

    if review.subject_kind(folder) == "hotpad":
        raise ValueError("Az AI-pontozó a létra lenyúlásaira készült, a forrólapra nem.")
    eff_provider = (provider or pose_ai.current_provider()).strip()
    if eff_provider not in pose_ai.PROVIDERS:
        raise ValueError(f"Ismeretlen AI szolgáltató: {eff_provider}")
    eff_model = (model or pose_ai.current_model(eff_provider)).strip() or pose_ai.PROVIDERS[eff_provider]["default_model"]
    eff_url = (base_url if base_url is not None else pose_ai.current_base_url(eff_provider)).strip()
    if eff_provider in ("openai", "anthropic", "openai_compat") and not eff_url:
        eff_url = pose_ai.PROVIDERS[eff_provider]["default_base_url"]
    pose_ai.check_base_url(eff_provider, eff_url)
    key, _ = pose_ai.get_api_key(eff_provider, eff_url)
    key_opt = bool(eff_provider == "openai_compat" and pose_ai._is_local_url(eff_url))
    if not key and not key_opt and _client_override is None and _http_override is None:
        raise ValueError("Nincs beállítva AI API-kulcs ehhez a szolgáltatóhoz.")
    if _is_remote(eff_provider, eff_url) and not confirm_upload:
        raise ConsentRequired(
            "Az AI-pontozáshoz a videó képkockái egy külső szolgáltatóhoz kerülnek (fájlnév és azonosító nélkül). "
            "Erősítsd meg, hogy ezt engedélyezed.")
    sender = _http_override or pose_ai._http_json
    schema = _schema()
    deint = video.suffix.lower() in (".mts", ".m2ts")
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise ValueError("A videó nem nyitható meg.")
    marks: list[dict[str, Any]] = []
    sheets = 0
    truncated = False
    watched_s = 0.0
    cropped = False
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0) or 30.0
        n_total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        duration = n_total / fps if n_total else 0.0
        roi = _roi(folder, (int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0), int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)))
        cropped = roi is not None
        for a, b, seg_fps in _segments(folder, duration):
            step = 1.0 / seg_fps
            t = a
            while t < b:
                if sheets >= MAX_SHEETS:
                    truncated = True
                    break
                times = [t + k * step for k in range(TILES) if t + k * step < max(b, t + step)]
                t += (TILES - 1) * step  # sheets share one frame, so a fault on the border is seen whole
                watched_s = max(watched_s, min(b, times[-1] + step))
                sheet = _sheet(cap, times, fps, deint, roi)
                if sheet is None:
                    continue
                ok_enc, buf = cv2.imencode(".jpg", sheet, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
                if not ok_enc:
                    continue
                b64 = base64.b64encode(buf.tobytes()).decode("ascii")
                prompt = _prompt(len(times))
                if eff_provider == "gemini":
                    parsed = pose_ai._call_gemini(key, eff_model, prompt, b64, schema, _client_override, sender, _http_override)
                elif eff_provider == "anthropic":
                    parsed = pose_ai._call_anthropic(eff_url, key, eff_model, prompt, b64, schema, sender)
                else:
                    parsed = pose_ai._call_openai_chat(eff_url, key, eff_model, prompt, b64, schema, sender)
                sheets += 1
                for f in parsed.get("faults") or []:
                    try:
                        k = int(f["frame"])
                        conf = float(f.get("confidence") or 0.0)
                    except (KeyError, TypeError, ValueError):
                        continue
                    if not 1 <= k <= len(times) or conf < 0.5:
                        continue
                    limb = str(f.get("limb") or "UNKNOWN").upper()
                    marks.append({"t": round(times[k - 1], 3), "run": 0, "code": limb if limb in ("FOREPAW", "HINDPAW") else "PAW"})
            if truncated:
                break
    finally:
        cap.release()
    # a record that stopped at the sheet limit watched only part of the video: it is stored, but flagged, and the report
    # leaves it out (its missed faults on the unwatched part would count against the AI's recall)
    sampling = f"{FPS:g} kép/s, a motor futásaiban {RUN_FPS:g} kép/s" + (", a létra sávjára vágva" if cropped else ", teljes kép")
    rec = {"marks": merge_marks(marks), "model": f"{eff_provider}/{eff_model}", "sheets": sheets, "complete": True,
           "truncated": truncated, "watched_s": round(watched_s, 1), "video_s": round(duration, 1), "sampling": sampling,
           "when": dt.datetime.now().isoformat(timespec="seconds")}
    atomic_write_text(folder / AI_SCORE_FILE, json.dumps(rec, ensure_ascii=False, indent=2))
    audit.log(p.folder, "validacio_ai", {"animal": folder.name, "marks": len(rec["marks"]), "model": rec["model"], "sheets": sheets},
              key=f"{folder}|ai")
    return rec
