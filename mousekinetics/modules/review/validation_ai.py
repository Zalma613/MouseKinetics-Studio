"""The AI as a blind scorer of the validation sample: it watches the whole video and marks the foot faults itself.

The model gets the video as contact sheets (``FPS`` frames a second, ``TILES`` frames per sheet, every frame numbered) and
lists, per sheet, the foot faults it sees: the number of the frame where the paw is first clearly below the rung line,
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
from . import pose_ai, review
from .ai_verdict import ConsentRequired, _is_remote

AI_SCORE_FILE = "atnezes_validacio_ai.json"
FPS = 4.0  # frames a second shown to the model
TILES = 8  # frames per sheet (2 rows of 4)
TILE_W = 420
MAX_SHEETS = 80  # a hard stop for very long videos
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


def _frame_at(cap: cv2.VideoCapture, idx: int, deint: bool) -> Optional[np.ndarray]:
    cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, int(idx)))
    ok, fr = cap.read()
    if not ok or fr is None:
        return None
    return pose_ai._deinterlace_blend(fr) if deint else fr


def _spans(folder: Path, duration: float) -> list[tuple[float, float]]:
    """The stretches to watch: the engine's runs (only their timing is used, not the faults), else the whole video."""
    try:
        runs = review.load_events(folder).get("runs") or []
    except (OSError, ValueError):
        runs = []
    spans = [(max(0.0, float(r["start"]) - 0.5), min(duration, float(r["end"]) + 0.5)) for r in runs
             if r.get("start") is not None and r.get("end") is not None]
    return spans or [(0.0, duration)]


def _sheet(cap: cv2.VideoCapture, times: list[float], fps: float, deint: bool) -> Optional[np.ndarray]:
    tiles: list[np.ndarray] = []
    for i, t in enumerate(times, start=1):
        fr = _frame_at(cap, int(round(t * fps)), deint)
        if fr is None:
            continue
        h = max(2, int(round(fr.shape[0] * TILE_W / fr.shape[1])))
        tile = cv2.resize(fr, (TILE_W, h), interpolation=cv2.INTER_AREA)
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
    """One mark per fault: marks of the same limb within ``MERGE_S`` are the same fault (the earliest is kept)."""
    out: list[dict[str, Any]] = []
    for m in sorted(marks, key=lambda x: x["t"]):
        if any(o["code"] == m["code"] and abs(o["t"] - m["t"]) <= MERGE_S for o in out):
            continue
        out.append(m)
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
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0) or 30.0
        n_total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        duration = n_total / fps if n_total else 0.0
        step = 1.0 / FPS
        for a, b in _spans(folder, duration):
            t = a
            while t < b and sheets < MAX_SHEETS:
                times = [t + k * step for k in range(TILES) if t + k * step < max(b, t + step)]
                t += (TILES - 1) * step  # sheets share one frame, so a fault on the border is seen whole
                sheet = _sheet(cap, times, fps, deint)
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
    finally:
        cap.release()
    rec = {"marks": merge_marks(marks), "model": f"{eff_provider}/{eff_model}", "sheets": sheets, "complete": True,
           "when": dt.datetime.now().isoformat(timespec="seconds")}
    atomic_write_text(folder / AI_SCORE_FILE, json.dumps(rec, ensure_ascii=False, indent=2))
    audit.log(p.folder, "validacio_ai", {"animal": folder.name, "marks": len(rec["marks"]), "model": rec["model"], "sheets": sheets},
              key=f"{folder}|ai")
    return rec
