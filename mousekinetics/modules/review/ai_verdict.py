"""AI vision verdict for every detected ladder event: is the foot slip real or not?

For each event a short strip of frames around it (±0.4 s, cropped to the mouse, the same crop on every panel) is sent
to the configured vision model (``pose_ai`` providers: OpenAI, Claude, Gemini or a local OpenAI-compatible server).
The model answers CONFIRM / REJECT / UNSURE with a confidence and a short note. The answer is only a *suggestion*:
it is kept in ``atnezes_ai.json`` next to the results and never overwrites a person's decision; the person may accept
the sure suggestions for the open events in one step (the accepted ids are remembered, so they do not count when the
AI is compared with the human decisions).

Privacy: nothing leaves the machine unless the caller passes ``confirm_upload``; a local server (localhost) needs no
confirmation. Only cropped frames are sent, never file names, animal IDs, groups or sessions.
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

AI_FILE = "atnezes_ai.json"
OFFSETS_S = (-0.4, -0.2, 0.0, 0.2, 0.4)
PANEL_H = 260
MAX_SHEET_W = 1500
MIN_CONF = 0.6  # below this the verdict is reported as "unsure"
VERDICTS = {"CONFIRM": "ok", "REJECT": "no", "UNSURE": "unsure"}


class ConsentRequired(ValueError):
    """The chosen provider is a remote service and the caller has not confirmed the upload of frames."""


def load(folder: Path) -> dict[str, Any]:
    try:
        d = json.loads((folder / AI_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    if not isinstance(d, dict):
        d = {}
    d.setdefault("verdicts", {})
    d.setdefault("accepted", [])
    return d


def _save(folder: Path, data: dict[str, Any]) -> None:
    atomic_write_text(folder / AI_FILE, json.dumps(data, ensure_ascii=False, indent=2))


def _schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "verdict": {"type": "string", "enum": ["CONFIRM", "REJECT", "UNSURE"]},
            "seen": {"type": "string", "enum": ["FOREPAW", "HINDPAW", "NOSE", "NONE"]},
            "confidence": {"type": "number", "description": "0..1, how sure the verdict is."},
            "note": {"type": "string"},
        },
        "required": ["verdict", "seen", "confidence", "note"],
        "additionalProperties": False,
    }


def _prompt(code: str, labels: list[str]) -> str:
    claimed = {"FOREPAW": "a front paw", "HINDPAW": "a hind paw", "PAW": "a paw", "SLIP": "a paw",
               "DEEP": "a paw", "NOSE": "the nose"}.get(code, "a paw")
    return (
        "You are reviewing a detected event of a laboratory mouse on a horizontal ladder (side view). "
        f"The image is a left-to-right strip of {len(labels)} frames cut around the event time "
        f"({', '.join(labels)}; the middle one is the detected moment). "
        f"The automatic detector claims that {claimed} slipped off a rung (a foot fault: the paw drops below the "
        "rung line, or misses the rung and falls between the rungs). "
        "Decide whether that really happens: CONFIRM if a real foot slip is visible; REJECT if the paw stays on "
        "or above the rung, only touches or crosses it normally, or the mouse is not there; UNSURE if the "
        "frames do not allow a decision (blur, occlusion). Set `seen` to the body part that slips (or NONE). "
        "Give `confidence` between 0 and 1. Write `note` as one short sentence in Hungarian. "
        "Respond strictly with JSON containing verdict, seen, confidence and note."
    )


def _frame_at(cap: cv2.VideoCapture, idx: int, deint: bool) -> Optional[np.ndarray]:
    cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, int(idx)))
    ok, fr = cap.read()
    if not ok or fr is None:
        return None
    return pose_ai._deinterlace_blend(fr) if deint else fr  # noqa: SLF001


def contact_sheet(
    cap: cv2.VideoCapture,
    t: float,
    fps: float,
    pose_frame: Optional[list[Any]],
    n_pts: int,
    roi_str: str,
    deint: bool,
) -> Optional[tuple[np.ndarray, list[str]]]:
    """A strip of the frames around ``t``; the crop of the middle frame is used for all of them."""
    n_total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    mid = _frame_at(cap, int(round(t * fps)), deint)
    if mid is None:
        return None
    _, (ox, oy, cw, ch) = pose_ai._crop_for_frame(mid, pose_frame, n_pts, roi_str)  # noqa: SLF001
    panels: list[np.ndarray] = []
    labels: list[str] = []
    for off in OFFSETS_S:
        idx = int(round((t + off) * fps))
        if idx < 0 or (n_total and idx >= n_total):
            continue
        fr = mid if off == 0.0 else _frame_at(cap, idx, deint)
        if fr is None:
            continue
        crop = fr[oy:oy + ch, ox:ox + cw]
        if crop.size == 0:
            continue
        w = max(2, int(round(crop.shape[1] * PANEL_H / crop.shape[0])))
        panel = cv2.resize(crop, (w, PANEL_H), interpolation=cv2.INTER_AREA)
        tag = f"{off:+.1f} s" if off else "0 s"
        cv2.rectangle(panel, (0, 0), (74, 20), (0, 0, 0), -1)
        cv2.putText(panel, tag, (4, 15), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
        panels.append(panel)
        labels.append(tag)
    if not panels:
        return None
    wmax = max(p.shape[1] for p in panels)
    panels = [cv2.copyMakeBorder(p, 0, 0, 0, wmax - p.shape[1], cv2.BORDER_CONSTANT, value=(0, 0, 0)) for p in panels]
    sheet = np.hstack(panels)
    if sheet.shape[1] > MAX_SHEET_W:
        nh = max(2, int(round(sheet.shape[0] * MAX_SHEET_W / sheet.shape[1])))
        sheet = cv2.resize(sheet, (MAX_SHEET_W, nh), interpolation=cv2.INTER_AREA)
    return sheet, labels


def _is_remote(provider: str, base_url: str) -> bool:
    return not (provider == "openai_compat" and pose_ai._is_local_url(base_url))  # noqa: SLF001


def verdict_from(parsed: dict[str, Any]) -> dict[str, Any]:
    raw = str(parsed.get("verdict") or "UNSURE").strip().upper()
    v = VERDICTS.get(raw, "unsure")
    try:
        conf = float(parsed.get("confidence") or 0.0)
    except (TypeError, ValueError):
        conf = 0.0
    conf = min(1.0, max(0.0, conf / 100.0 if conf > 1.0 else conf))
    if v != "unsure" and conf < MIN_CONF:
        v = "unsure"
    seen = str(parsed.get("seen") or "NONE").upper()
    return {"verdict": v, "confidence": round(conf, 2), "seen": seen, "note": str(parsed.get("note") or "")[:300]}


def verify_events(
    folder: Path,
    video: Path,
    event_ids: Optional[list[str]] = None,
    only_open: bool = True,
    confirm_upload: bool = False,
    limit: int = 40,
    project: Any = None,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    base_url: Optional[str] = None,
    _http_override: Optional[Callable[[str, dict[str, str], dict[str, Any], int], dict[str, Any]]] = None,
    _client_override: Any = None,
) -> dict[str, Any]:
    ev = review.load_events(folder)
    if ev["kind"] == "hotpad":
        raise ValueError("Az AI-ellenőrzés a létra lenyúlásaira készült, a forrólapra nem.")
    eff_provider = (provider or pose_ai.current_provider()).strip()
    if eff_provider not in pose_ai.PROVIDERS:
        raise ValueError(f"Ismeretlen AI szolgáltató: {eff_provider}")
    eff_model = (model or pose_ai.current_model(eff_provider)).strip() or pose_ai.PROVIDERS[eff_provider]["default_model"]
    eff_url = (base_url if base_url is not None else pose_ai.current_base_url(eff_provider)).strip()
    if eff_provider in ("openai", "anthropic", "openai_compat") and not eff_url:
        eff_url = pose_ai.PROVIDERS[eff_provider]["default_base_url"]
    dec = review.load_decisions(folder)["decisions"]
    wanted = set(event_ids) if event_ids else None
    todo = [e for e in ev["events"] if (wanted is None or e["id"] in wanted) and not (only_open and e["id"] in dec)]
    todo = todo[: max(1, min(int(limit), 200))]

    local: dict[str, dict[str, Any]] = {}
    if project is not None:
        try:
            from . import local_model  # noqa: PLC0415

            local = local_model.predict(project, folder)
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            local = {}
    data = load(folder)
    n_local = 0
    for e in list(todo):
        lv = local.get(e["id"])
        if lv and lv["verdict"] != "unsure":
            data["verdicts"][e["id"]] = lv
            if e["id"] in data["accepted"]:
                data["accepted"].remove(e["id"])
            todo.remove(e)
            n_local += 1
    if not todo:
        data["updated"] = dt.datetime.now().isoformat(timespec="seconds")
        _save(folder, data)
        return {"checked": 0, "local": n_local, "skipped": 0, "remaining": 0, "provider": "", "model": "helyi", "ai": data}
    if n_local:
        _save(folder, data)
    pose_ai.check_base_url(eff_provider, eff_url)
    key, _ = pose_ai.get_api_key(eff_provider, eff_url)
    key_opt = bool(eff_provider == "openai_compat" and pose_ai._is_local_url(eff_url))  # noqa: SLF001
    if not key and not key_opt and _client_override is None and _http_override is None:
        raise ValueError("Nincs beállítva AI API-kulcs ehhez a szolgáltatóhoz.")
    if _is_remote(eff_provider, eff_url) and not confirm_upload:
        raise ConsentRequired(
            "Az ellenőrzéshez az eseményeknél készült, az egérre vágott képkockák egy külső szolgáltatóhoz kerülnek. "
            "Erősítsd meg, hogy ezt engedélyezed."
        )

    pose_data = pose.read_pose(folder)
    mode = (pose_data or {}).get("mode") or "static"
    pts, _, _ = pose.schema_for(mode)
    first = int((pose_data or {}).get("first_frame", 0))
    p_frames = (pose_data or {}).get("frames") or []
    roi_str = pose.engine_roi(folder) if mode == "static" else ""
    deint = video.suffix.lower() in (".mts", ".m2ts")
    sender = _http_override or pose_ai._http_json  # noqa: SLF001
    schema = _schema()

    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise ValueError("A videó nem nyitható meg.")
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0) or float((pose_data or {}).get("fps") or 30.0)
    done = 0
    skipped = 0
    try:
        for e in todo:
            rel = int(round(float(e["t"]) * fps)) - first
            pf = p_frames[rel] if 0 <= rel < len(p_frames) else None
            made = contact_sheet(cap, float(e["t"]), fps, pf, len(pts), roi_str, deint)
            if made is None:
                skipped += 1
                continue
            sheet, labels = made
            ok_enc, buf = cv2.imencode(".jpg", sheet, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
            if not ok_enc:
                skipped += 1
                continue
            b64 = base64.b64encode(buf.tobytes()).decode("ascii")
            prompt = _prompt(str(e.get("code") or ""), labels)
            if eff_provider == "gemini":
                parsed = pose_ai._call_gemini(key, eff_model, prompt, b64, schema, _client_override, sender, _http_override)  # noqa: SLF001
            elif eff_provider == "anthropic":
                parsed = pose_ai._call_anthropic(eff_url, key, eff_model, prompt, b64, schema, sender)  # noqa: SLF001
            else:
                parsed = pose_ai._call_openai_chat(eff_url, key, eff_model, prompt, b64, schema, sender)  # noqa: SLF001
            v = verdict_from(parsed)
            v["model"] = f"{eff_provider}/{eff_model}"
            data["verdicts"][e["id"]] = v
            if e["id"] in data["accepted"]:
                data["accepted"].remove(e["id"])
            done += 1
    finally:
        cap.release()
    data["updated"] = dt.datetime.now().isoformat(timespec="seconds")
    _save(folder, data)
    return {"checked": done, "local": n_local, "skipped": skipped, "remaining": max(0, len([
        x for x in ev["events"] if not (only_open and x["id"] in dec) and x["id"] not in data["verdicts"]
    ])), "provider": eff_provider, "model": eff_model, "ai": data}


def accept(folder: Path, min_confidence: float = 0.75) -> dict[str, Any]:
    """Applies the sure AI verdicts to the *open* events as decisions. Returns the ids applied."""
    ev = review.load_events(folder)
    prev = review.load_decisions(folder)
    data = load(folder)
    new: dict[str, str] = {}
    for e in ev["events"]:
        v = data["verdicts"].get(e["id"])
        if e["id"] in prev["decisions"] or not v or v.get("verdict") not in ("ok", "no"):
            continue
        if float(v.get("confidence") or 0.0) >= min_confidence:
            new[e["id"]] = v["verdict"]
    return {"decisions": new}


def mark_accepted(folder: Path, ids: list[str]) -> None:
    data = load(folder)
    for i in ids:
        if i not in data["accepted"]:
            data["accepted"].append(i)
    _save(folder, data)


def compare(folder: Path) -> dict[str, int]:
    """AI against the person: only events the person decided on their own (not accepted from the AI)."""
    data = load(folder)
    dec = review.load_decisions(folder)["decisions"]
    out = {"n": 0, "agree": 0, "ai_confirm_human_no": 0, "ai_reject_human_ok": 0, "unsure": 0}
    for eid, h in dec.items():
        v = data["verdicts"].get(eid)
        if not v or eid in data["accepted"]:
            continue
        if v["verdict"] == "unsure":
            out["unsure"] += 1
            continue
        out["n"] += 1
        if v["verdict"] == h:
            out["agree"] += 1
        elif v["verdict"] == "ok":
            out["ai_confirm_human_no"] += 1
        else:
            out["ai_reject_human_ok"] += 1
    return out
