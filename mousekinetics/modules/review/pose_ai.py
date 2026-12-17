"""Optional multi-provider AI vision review & pose verification for MouseKinetics Studio.

Supports OpenAI, Anthropic (Claude), Google Gemini, and any OpenAI-compatible HTTP endpoint
(OpenRouter, Ollama, LM Studio, vLLM, etc.) via standard-library HTTP calls and optional
``google-genai`` SDK. Nothing is sent anywhere unless the user explicitly triggers an AI check.
"""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

import cv2
import numpy as np

from ...core import keystore, settings
from . import kinematics, pose, review

PROVIDERS: dict[str, dict[str, Any]] = {
    "openai": {
        "label": "OpenAI",
        "default_model": "gpt-4.1-mini",
        "models": ["gpt-4.1-mini", "gpt-4.1", "gpt-4o", "gpt-4o-mini"],
        "default_base_url": "https://api.openai.com/v1",
        "env_var": "OPENAI_API_KEY",
        "key_placeholder": "sk-...",
    },
    "anthropic": {
        "label": "Anthropic (Claude)",
        "default_model": "claude-sonnet-4-20250514",
        "models": ["claude-sonnet-4-20250514", "claude-3-7-sonnet-latest", "claude-3-5-haiku-latest"],
        "default_base_url": "https://api.anthropic.com/v1",
        "env_var": "ANTHROPIC_API_KEY",
        "key_placeholder": "sk-ant-...",
    },
    "gemini": {
        "label": "Google Gemini",
        "default_model": "gemini-4-hydrogen",
        "models": ["gemini-4-hydrogen", "gemini-4-neon", "gemini-3.5-flash-lite"],
        "default_base_url": "",
        "env_var": "GEMINI_API_KEY",
        "key_placeholder": "AIza...",
    },
    "openai_compat": {
        "label": "OpenAI-kompatibilis (OpenRouter, Ollama, LM Studio…)",
        "default_model": "qwen2.5vl:7b",
        "models": ["qwen2.5vl:7b", "llama3.2-vision", "google/gemini-2.5-flash", "openai/gpt-4.1-mini"],
        "default_base_url": "http://localhost:11434/v1",
        "env_var": "AI_API_KEY",
        "key_placeholder": "sk-or-... (helyi szervernél opcionális)",
    },
}

DEFAULT_PROVIDER = "openai"
DEFAULT_MODEL = PROVIDERS["gemini"]["default_model"]
MODELS = PROVIDERS["gemini"]["models"]


class _HttpError(RuntimeError):
    def __init__(self, status: int, body: str) -> None:
        self.status = status
        self.body = body
        super().__init__(f"HTTP {status}: {body[:280]}")


def sdk_installed() -> bool:
    try:
        return importlib.util.find_spec("google.genai") is not None
    except (ModuleNotFoundError, ValueError):
        return False


def _is_local_url(url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return host in {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


def _dict_field(s: dict[str, Any], key: str) -> dict[str, str]:
    raw = s.get(key)
    return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}


def current_provider() -> str:
    s = settings.load()
    p = str(s.get("ai_provider") or "").strip()
    if p in PROVIDERS:
        return p
    if str(s.get("gemini_api_key") or "").strip() or keystore.get(_key_name("gemini")) \
            or str(os.environ.get("GEMINI_API_KEY") or "").strip():
        return "gemini"
    return DEFAULT_PROVIDER


def _norm_url(url: str) -> str:
    return str(url or "").strip().rstrip("/")


def _key_name(p: str) -> str:
    return f"ai:{p}"


def _migrate_legacy_keys() -> None:
    """Keys that older versions kept in settings.json move to the secret store (and leave the file)."""
    s = settings.load()
    keys = _dict_field(s, "ai_keys")
    old_gem = str(s.get("gemini_api_key") or "").strip()
    if not keys and not old_gem and "ai_keys" not in s and "gemini_api_key" not in s:
        return
    for p, k in keys.items():
        if k.strip() and p in PROVIDERS and not keystore.get(_key_name(p)):
            keystore.set(_key_name(p), k.strip())
    if old_gem and not keystore.get(_key_name("gemini")):
        keystore.set(_key_name("gemini"), old_gem)
    settings.save({"ai_keys": {}, "gemini_api_key": ""})


def check_base_url(provider: str, base_url: str) -> None:
    """Only the OpenAI-compatible provider may point somewhere else (and only that one may send a key there)."""
    meta = PROVIDERS[provider]
    if provider in ("anthropic", "gemini") and _norm_url(base_url) not in ("", _norm_url(meta["default_base_url"])):
        raise ValueError("Ennél a szolgáltatónál nem adható meg egyedi cím; csak az OpenAI-kompatibilisnél.")


def get_api_key(provider: Optional[str] = None, base_url: Optional[str] = None) -> tuple[str, str]:
    """The key of a provider; it is given out only for the address it was saved for (the one in the settings)."""
    p = provider if provider in PROVIDERS else current_provider()
    configured_url = _norm_url(current_base_url(p))
    if base_url is not None and _norm_url(base_url or PROVIDERS[p]["default_base_url"]) != configured_url:
        return "", ""  # a request-time address override never receives the stored key
    _migrate_legacy_keys()
    k = keystore.get(_key_name(p)).strip()
    if k:
        return k, "settings"
    env_var = PROVIDERS[p]["env_var"]
    ek = str(os.environ.get(env_var) or "").strip()
    if ek and configured_url == _norm_url(PROVIDERS[p]["default_base_url"]):
        return ek, "env"  # an environment key is never sent to an address somebody typed in
    return "", ""


def current_model(provider: Optional[str] = None) -> str:
    p = provider if provider in PROVIDERS else current_provider()
    s = settings.load()
    models = _dict_field(s, "ai_models")
    m = models.get(p, "").strip()
    if not m and p == "gemini":
        m = str(s.get("gemini_model") or "").strip()
    return m or PROVIDERS[p]["default_model"]


def current_base_url(provider: Optional[str] = None) -> str:
    p = provider if provider in PROVIDERS else current_provider()
    s = settings.load()
    urls = _dict_field(s, "ai_base_urls")
    u = urls.get(p, "").strip()
    return u if u else PROVIDERS[p]["default_base_url"]


def _mask_key(key: str) -> str:
    if not key:
        return ""
    return ("••••" + key[-4:]) if len(key) >= 4 else "••••"


def _provider_status(p: str) -> dict[str, Any]:
    meta = PROVIDERS[p]
    key, src = get_api_key(p)
    base_url = current_base_url(p)
    key_opt = bool(p == "openai_compat" and _is_local_url(base_url))
    configured = bool(key) or key_opt
    eff_src = src if key else ("local" if key_opt else "")
    return {
        "id": p,
        "label": meta["label"],
        "default_model": meta["default_model"],
        "models": meta["models"],
        "default_base_url": meta["default_base_url"],
        "key_placeholder": meta["key_placeholder"],
        "model": current_model(p),
        "base_url": base_url,
        "configured": configured,
        "source": eff_src,
        "key_hint": _mask_key(key),
        "key_optional": key_opt,
    }


def ai_settings_public() -> dict[str, Any]:
    p = current_provider()
    cur = _provider_status(p)
    return {
        "provider": p,
        "model": cur["model"],
        "base_url": cur["base_url"],
        "models": cur["models"],
        "configured": cur["configured"],
        "source": cur["source"],
        "key_hint": cur["key_hint"],
        "key_optional": cur["key_optional"],
        "providers": [_provider_status(pid) for pid in PROVIDERS],
        "sdk_installed": sdk_installed(),
    }


def save_ai_settings(
    provider: Optional[str] = None,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
    base_url: Optional[str] = None,
    clear: bool = False,
) -> dict[str, Any]:
    s = settings.load()
    eff_p = (provider or current_provider()).strip()
    if eff_p not in PROVIDERS:
        raise ValueError(f"Ismeretlen AI szolgáltató: {eff_p}")

    _migrate_legacy_keys()
    s = settings.load()
    models = _dict_field(s, "ai_models")
    urls = _dict_field(s, "ai_base_urls")

    upd: dict[str, Any] = {"ai_provider": eff_p}
    if base_url is not None:
        check_base_url(eff_p, base_url)
        new_eff = _norm_url(base_url or PROVIDERS[eff_p]["default_base_url"])
        if new_eff != _norm_url(current_base_url(eff_p)):
            keystore.delete(_key_name(eff_p))  # a key never travels to an address it was not saved for
        urls[eff_p] = base_url.strip()
        upd["ai_base_urls"] = urls

    if clear:
        keystore.delete(_key_name(eff_p))
    elif api_key is not None and api_key.strip():
        keystore.set(_key_name(eff_p), api_key.strip())

    if model is not None and model.strip():
        models[eff_p] = model.strip()
        upd["ai_models"] = models

    settings.save(upd)
    return ai_settings_public()


def _deinterlace_blend(bgr: np.ndarray) -> np.ndarray:
    h = bgr.shape[0]
    if h < 4:
        return bgr
    out = bgr.copy()
    even = bgr[0:h - (h % 2):2].astype(np.uint16)
    odd = bgr[1:h - (h % 2):2].astype(np.uint16)
    avg = ((even + odd) >> 1).astype(np.uint8)
    out[0:h - (h % 2):2] = avg
    out[1:h - (h % 2):2] = avg
    return out


def _crop_for_frame(
    frame_bgr: np.ndarray,
    pose_frame: Optional[list[Any]],
    n_pts: int,
    roi_str: str,
) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    ih, iw = frame_bgr.shape[:2]
    xs, ys = [], []
    if pose_frame is not None:
        for k in range(n_pts):
            x, y = pose_frame[1 + 3 * k], pose_frame[2 + 3 * k]
            if x is not None and y is not None:
                xs.append(float(x))
                ys.append(float(y))
    if len(xs) >= 2:
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        bw, bh = max(60.0, x1 - x0), max(40.0, y1 - y0)
        pad_x = max(70.0, bw * 0.65)
        pad_top = max(45.0, bh * 0.55)
        pad_bot = max(75.0, bh * 0.85)
        cx1 = max(0, int(round(x0 - pad_x)))
        cy1 = max(0, int(round(y0 - pad_top)))
        cx2 = min(iw, int(round(x1 + pad_x)))
        cy2 = min(ih, int(round(y1 + pad_bot)))
        if cx2 - cx1 >= 80 and cy2 - cy1 >= 60:
            return frame_bgr[cy1:cy2, cx1:cx2], (cx1, cy1, cx2 - cx1, cy2 - cy1)
    if roi_str:
        try:
            rx, ry, rw, rh = (int(float(v)) for v in roi_str.split(","))
            cx1, cy1 = max(0, rx), max(0, ry - rh // 3)
            cx2, cy2 = min(iw, rx + rw), min(ih, ry + rh + rh // 4)
            if cx2 - cx1 >= 80 and cy2 - cy1 >= 60:
                return frame_bgr[cy1:cy2, cx1:cx2], (cx1, cy1, cx2 - cx1, cy2 - cy1)
        except ValueError:
            pass
    return frame_bgr, (0, 0, iw, ih)


def _schema_for(mode: str, pts: list[str]) -> dict[str, Any]:
    ev_enum = ["REARING", "LICKING", "JUMP", "NONE"] if mode == "hotpad" else ["FOREPAW", "HINDPAW", "NOSE", "NONE"]
    return {
        "type": "object",
        "properties": {
            "mouse_visible": {"type": "boolean"},
            "points": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "enum": pts},
                        "x": {"type": "number", "description": "Horizontal coordinate normalized to 0..1000 inside this image."},
                        "y": {"type": "number", "description": "Vertical coordinate normalized to 0..1000 inside this image."},
                        "visible": {"type": "boolean"},
                    },
                    "required": ["name", "x", "y", "visible"],
                    "additionalProperties": False,
                },
            },
            "event_assessment": {"type": "string", "enum": ev_enum},
            "confidence": {"type": "number"},
            "note": {"type": "string"},
        },
        "required": ["mouse_visible", "points", "event_assessment", "confidence", "note"],
        "additionalProperties": False,
    }


def _extract_json(text: str) -> dict[str, Any]:
    raw = text.strip()
    if raw.startswith("```"):
        lines = raw.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        raw = "\n".join(lines).strip()
    try:
        out = json.loads(raw)
        if isinstance(out, dict):
            return out
    except ValueError:
        pass
    i0 = raw.find("{")
    i1 = raw.rfind("}")
    if i0 >= 0 and i1 > i0:
        out = json.loads(raw[i0:i1 + 1])
        if isinstance(out, dict):
            return out
    raise ValueError("Az AI válasza nem tartalmaz érvényes JSON objektumot.")


def _http_json(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: int = 60) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
        raise _HttpError(exc.code, err_body) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Hálózati hiba az AI elérésekor: {exc.reason}") from exc


def _call_openai_chat(
    base_url: str,
    api_key: str,
    model: str,
    prompt: str,
    b64: str,
    schema: dict[str, Any],
    sender: Callable[[str, dict[str, str], dict[str, Any], int], dict[str, Any]],
) -> dict[str, Any]:
    endpoint = base_url.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint += "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    content = [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
    ]
    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "temperature": 0.1,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "pose_review", "strict": True, "schema": schema},
        },
    }
    try:
        resp = sender(endpoint, headers, payload, 60)
    except _HttpError as exc:
        low = exc.body.lower()
        if exc.status in (400, 422) and any(k in low for k in ("response_format", "json_schema", "structured", "unsupported")):
            payload_plain = {
                "model": model,
                "messages": [{"role": "user", "content": content}],
                "temperature": 0.1,
            }
            resp = sender(endpoint, headers, payload_plain, 60)
        else:
            raise

    choices = resp.get("choices") or []
    if not choices:
        raise ValueError("Az OpenAI-kompatibilis válasz nem tartalmaz 'choices' mezőt.")
    msg = (choices[0].get("message") or {}).get("content")
    if isinstance(msg, list):
        msg = "".join(str(part.get("text") or "") for part in msg if isinstance(part, dict))
    return _extract_json(str(msg or ""))


def _call_anthropic(
    base_url: str,
    api_key: str,
    model: str,
    prompt: str,
    b64: str,
    schema: dict[str, Any],
    sender: Callable[[str, dict[str, str], dict[str, Any], int], dict[str, Any]],
) -> dict[str, Any]:
    endpoint = base_url.rstrip("/")
    if not endpoint.endswith("/messages"):
        endpoint += "/messages"
    headers = {
        "Content-Type": "application/json",
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }
    payload = {
        "model": model,
        "max_tokens": 1024,
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": "image/jpeg", "data": b64},
                    },
                    {"type": "text", "text": prompt},
                ],
            }
        ],
        "tools": [
            {
                "name": "submit_pose_review",
                "description": "Submit anatomical mouse pose keypoints and behavioral event assessment as structured JSON.",
                "input_schema": schema,
            }
        ],
        "tool_choice": {"type": "tool", "name": "submit_pose_review"},
    }
    resp = sender(endpoint, headers, payload, 60)
    blocks = resp.get("content") or []
    for blk in blocks:
        if isinstance(blk, dict) and blk.get("type") == "tool_use" and isinstance(blk.get("input"), dict):
            return blk["input"]
    text = "".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
    return _extract_json(text)


def _call_gemini(
    api_key: str,
    model: str,
    prompt: str,
    b64: str,
    schema: dict[str, Any],
    _client_override: Any,
    sender: Callable[[str, dict[str, str], dict[str, Any], int], dict[str, Any]],
    _http_override: Any,
) -> dict[str, Any]:
    if _client_override is not None or (_http_override is None and sdk_installed()):
        if _client_override is not None:
            client = _client_override
        else:
            from google import genai  # noqa: PLC0415

            client = genai.Client(api_key=api_key)
        inter = client.interactions.create(
            model=model,
            input=[
                {"type": "text", "text": prompt},
                {"type": "image", "data": b64, "mime_type": "image/jpeg"},
            ],
            response_format={"type": "text", "mime_type": "application/json", "schema": schema},
            store=False,
        )
        return _extract_json(inter.output_text)

    return _call_openai_chat(
        "https://generativelanguage.googleapis.com/v1beta/openai",
        api_key,
        model,
        prompt,
        b64,
        schema,
        sender,
    )


def pick_suspect_frames(folder: Path, limit: int = 8) -> list[int]:
    """Selects up to ``limit`` high-value frames: unmatched paw-depth suspects + low-confidence detections."""
    pose_data = pose.read_pose(folder)
    if not pose_data or not pose_data.get("frames"):
        return []
    frames = pose_data["frames"]
    first = int(pose_data.get("first_frame", 0))
    fps = float(pose_data.get("fps") or 30.0)
    min_sep = max(5, int(round(0.4 * fps)))

    chosen: list[int] = []
    if pose_data.get("mode") != "hotpad":
        cal = pose.calibration(folder)
        ev = review.load_events(folder)
        ana = kinematics.analyze_ladder_pose(folder, pose_data, cal, ev)
        for s in ana.get("suspects") or []:
            if not s.get("matched"):
                fi = int(s["frame"])
                if all(abs(fi - c) >= min_sep for c in chosen):
                    chosen.append(fi)
                    if len(chosen) >= limit:
                        return chosen

    scored: list[tuple[float, int]] = []
    n_pts = len(pose.schema_for(pose_data.get("mode") or "static")[0])
    for idx, f in enumerate(frames):
        confs = [float(f[3 + 3 * k]) for k in range(n_pts) if f[3 + 3 * k] is not None and float(f[3 + 3 * k]) >= 0]
        if confs:
            scored.append((sum(confs) / len(confs), first + idx))
    scored.sort(key=lambda x: x[0])
    for _, fi in scored:
        if all(abs(fi - c) >= min_sep for c in chosen):
            chosen.append(fi)
            if len(chosen) >= limit:
                break
    return sorted(chosen)


def review_frames(
    folder: Path,
    video: Path,
    frames: list[int],
    apply: bool = True,
    model: Optional[str] = None,
    provider: Optional[str] = None,
    base_url: Optional[str] = None,
    _client_override: Any = None,
    _http_override: Optional[Callable[[str, dict[str, str], dict[str, Any], int], dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Verifies selected video frames with any configured AI vision API and optionally applies point fixes."""
    if not frames:
        raise ValueError("Nincs megadott képkocka az AI-ellenőrzéshez.")
    eff_provider = (provider or current_provider()).strip()
    if eff_provider not in PROVIDERS:
        raise ValueError(f"Ismeretlen AI szolgáltató: {eff_provider}")
    eff_model = (model or current_model(eff_provider)).strip() or PROVIDERS[eff_provider]["default_model"]
    eff_url = (base_url if base_url is not None else current_base_url(eff_provider)).strip()
    if eff_provider in ("openai", "anthropic", "openai_compat") and not eff_url:
        eff_url = PROVIDERS[eff_provider]["default_base_url"]

    check_base_url(eff_provider, eff_url)
    key, _ = get_api_key(eff_provider, eff_url)
    key_opt = bool(eff_provider == "openai_compat" and _is_local_url(eff_url))
    if not key and not key_opt and _client_override is None:
        raise ValueError("Nincs beállítva AI API-kulcs ehhez a szolgáltatóhoz.")

    sender = _http_override or _http_json

    pose_data = pose.read_pose(folder)
    mode = (pose_data or {}).get("mode") or pose.detect_mode(folder, video)
    pts, labels, _ = pose.schema_for(mode)
    first = int((pose_data or {}).get("first_frame", 0))
    p_frames = (pose_data or {}).get("frames") or []
    roi_str = pose.engine_roi(folder) if mode == "static" else ""
    deint = video.suffix.lower() in (".mts", ".m2ts")

    point_desc = ", ".join(f"{p} ({lab})" for p, lab in zip(pts, labels, strict=True))
    task_desc = (
        "top-view hot-plate test (assess REARING, LICKING, JUMP, or NONE)"
        if mode == "hotpad"
        else "side-view horizontal ladder test (assess FOREPAW slip, HINDPAW slip, NOSE dip below rungs, or NONE)"
    )
    prompt = (
        f"You are reviewing a frame from a laboratory mouse {task_desc}. "
        f"Locate the mouse's anatomical keypoints in normalized 0..1000 image coordinates (x left->right, y top->bottom): "
        f"{point_desc}. "
        "Set visible=false if a point is occluded or outside the crop. "
        "Write a concise 1-sentence English observation in `note`. "
        "Respond strictly with JSON containing mouse_visible, points, event_assessment, confidence, and note."
    )
    schema = _schema_for(mode, pts)

    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise ValueError("A videó nem nyitható meg.")
    results: list[dict[str, Any]] = []
    total_applied = 0
    try:
        for fi in frames[:12]:
            rel = fi - first
            pf = p_frames[rel] if 0 <= rel < len(p_frames) else None
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(fi))
            ok, raw = cap.read()
            if not ok or raw is None:
                continue
            fr = _deinterlace_blend(raw) if deint else raw
            crop, (ox, oy, cw, ch) = _crop_for_frame(fr, pf, len(pts), roi_str)
            send_img = crop
            if send_img.shape[1] > 960:
                nh = max(2, int(round(send_img.shape[0] * (960.0 / send_img.shape[1]))))
                send_img = cv2.resize(send_img, (960, nh), interpolation=cv2.INTER_AREA)
            ok_enc, buf = cv2.imencode(".jpg", send_img, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
            if not ok_enc:
                continue
            b64 = base64.b64encode(buf.tobytes()).decode("ascii")

            if eff_provider == "gemini":
                parsed = _call_gemini(key, eff_model, prompt, b64, schema, _client_override, sender, _http_override)
            elif eff_provider == "anthropic":
                parsed = _call_anthropic(eff_url, key, eff_model, prompt, b64, schema, sender)
            else:
                parsed = _call_openai_chat(eff_url, key, eff_model, prompt, b64, schema, sender)

            updated = 0
            if apply and parsed.get("mouse_visible"):
                ih, iw = fr.shape[:2]
                for item in parsed.get("points") or []:
                    name = item.get("name")
                    if name in pts and item.get("visible"):
                        px = float(np.clip(ox + (float(item["x"]) / 1000.0) * cw, 0.0, float(iw - 1)))
                        py = float(np.clip(oy + (float(item["y"]) / 1000.0) * ch, 0.0, float(ih - 1)))
                        pose.save_fix(folder, int(fi), name, [px, py], who=f"AI ({eff_provider}/{eff_model})")
                        updated += 1
            total_applied += updated
            results.append({
                "frame": int(fi),
                "mouse_visible": bool(parsed.get("mouse_visible")),
                "event_assessment": str(parsed.get("event_assessment") or "NONE"),
                "confidence": round(float(parsed.get("confidence") or 0.0), 2),
                "note": str(parsed.get("note") or ""),
                "updated": updated,
            })
    finally:
        cap.release()

    return {
        "provider": eff_provider,
        "model": eff_model,
        "checked": len(results),
        "applied_points": total_applied,
        "results": results,
    }
