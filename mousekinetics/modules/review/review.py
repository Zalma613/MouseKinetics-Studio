"""Review of the analysis: the events the engine found, confirmed or rejected by a person, plus the ones it missed.

Events come from the engine's per-animal output:

- ladder, moving camera: ``*_letra_hibak.csv`` (START / HIBA / CEL rows with video time, rung and position in mm);
- ladder, static camera: ``*_meresi_adatok.csv`` (runs with entry / exit times, dips as ``15.73s[NOSE], 16.60s[PAW]``);
- hot plate: ``*_hotpad_esemenyek.csv`` (events with start / end in video time) and ``*_hotpad_osszesito.csv`` (t0, t_end).

Decisions are kept next to the results in ``atnezes.json``; every save also rewrites ``atnezes_osszesito.csv`` of the
session folder, one row per animal and run, for the statistics.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Optional

from ...core.fsutil import atomic_write_text
from ...core.project import Project
from ...core.naming import natural_key
from ..analysis.inventory import RESULTS_DIR, STAGING_DIR

REVIEW_FILE = "atnezes.json"
SUMMARY_FILE = "atnezes_osszesito.csv"
PREVIEW_FILE = "_elonezet.mp4"
BROWSER_EXTS = {".mp4", ".m4v", ".mov", ".webm"}
_DIP_RE = re.compile(r"([0-9]+(?:[.,][0-9]+)?)s\[([A-Za-z_]+)\]")

CODE_LABELS = {
    "PAW": "Mancs (lábhiba)", "FOREPAW": "Mellső láb (lábhiba)", "HINDPAW": "Hátsó láb (lábhiba)", "NOSE": "Orr lenézés",
    "TAIL": "Farok", "SLIP": "Megcsúszás", "DEEP": "Mély lelépés", "REARING": "Ágaskodás", "LICKING": "Lábnyalogatás",
    "JUMP": "Ugrás / rángás", "BEEP_START": "Kezdő csippanás", "BEEP_STOP": "Vég csippanás",
    "KÉZI": "Kézzel hozzáadva",
}
LADDER_CODES = ["PAW", "FOREPAW", "HINDPAW", "SLIP", "DEEP", "NOSE", "TAIL", "KÉZI"]
HOTPAD_CODES = ["LICKING", "REARING", "JUMP", "BEEP_START", "BEEP_STOP", "KÉZI"]


def _num(v: Any) -> Optional[float]:
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        sample = fh.read(4096)
        fh.seek(0)
        delim = ";" if sample.count(";") >= sample.count(",") else ","
        return list(csv.DictReader(fh, delimiter=delim))


def _one(folder: Path, suffix: str) -> Optional[Path]:
    hits = sorted(folder.glob(f"*{suffix}"))
    return hits[0] if hits else None


def subject_kind(folder: Path) -> str:
    return "hotpad" if folder.name.endswith("_hotpad") else "letra"


def subject_stem(folder: Path) -> str:
    n = folder.name[len("Egyed_"):]
    for suf in ("_eredmenyek", "_hotpad"):
        if n.endswith(suf):
            return n[: -len(suf)]
    return n


def event_id(run: int, t: float, code: str) -> str:
    return f"{run}-{t:.2f}-{code}"


def load_events(folder: Path) -> dict[str, Any]:
    """Runs and events of one animal's result folder."""
    runs: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    video_name = ""
    if subject_kind(folder) == "hotpad":
        hotpad_summary: Optional[dict[str, Any]] = None
        summ = _one(folder, "_hotpad_osszesito.csv")
        if summ:
            rows = _read_csv(summ)
            if rows:
                r = rows[0]
                video_name = r.get("Video_Fajl", "")
                t0, t1 = _num(r.get("Kezdes_t0_mp")), _num(r.get("Veg_t_end_mp"))
                if t0 is not None and t1 is not None:
                    runs.append({"run": 1, "start": t0, "end": t1, "label": "Mérés a lapon"})
                hotpad_summary = {
                    "t0": t0,
                    "t_end": t1,
                    "animal_time_s": _num(r.get("Allat_Ideje_mp")),
                    "source": r.get("Allat_Ideje_Forras") or "",
                    "nociceptive_type": r.get("Elso_Nociceptiv_Tipus") or "",
                    "cutoff_reached": (r.get("Cutoff_Elerve") or "").strip().lower() == "igen",
                    "warning": r.get("Figyelmeztetes") or "",
                    "latency_mode": r.get("Latencia_Mod") or "",
                    "removal_s": _num(r.get("Kivetel_Latencia_mp")),
                    "first_nociceptive_s": _num(r.get("Elso_Nociceptiv_Rel_mp")),
                    "needs_decision": "reakció nem detektálva" in (r.get("Allat_Ideje_Forras") or ""),
                }
        ev = _one(folder, "_hotpad_esemenyek.csv")
        if ev:
            for r in _read_csv(ev):
                t = _num(r.get("Kezdet_Video_mp"))
                if t is None:
                    continue
                code = (r.get("Tipus_Kod") or "").upper()
                video_name = video_name or r.get("Video_Fajl", "")
                events.append({"id": event_id(1, t, code), "run": 1, "t": t, "end": _num(r.get("Veg_Video_mp")), "code": code,
                               "label": r.get("Tipus") or CODE_LABELS.get(code, code), "conf": _num(r.get("Megbizhatosag")),
                               "rung": None, "pos_mm": None})
        # The endpoint to suggest first: the animal's first nociceptive reaction (not rearing, not the removal)
        noci = [e for e in events if e["code"] in ("PAW_LICKING", "JUMP_FLINCH")]
        if noci:
            min(noci, key=lambda e: e["t"])["recommended"] = True
        return {"kind": "hotpad", "video_name": video_name, "runs": runs, "events": events, "hotpad_summary": hotpad_summary}

    hib = _one(folder, "_letra_hibak.csv")
    filtered: list[dict[str, Any]] = []
    if hib:
        starts: dict[int, float] = {}
        for r in _read_csv(hib):
            run = int(_num(r.get("Futas")) or 0)
            t = _num(r.get("Video_Ido_mp"))
            video_name = video_name or r.get("Video_Fajl", "")
            kind = (r.get("Esemeny") or "").upper()
            if t is None:
                continue
            if kind == "START":
                starts[run] = t
            elif kind == "CEL":
                runs.append({"run": run, "start": starts.get(run, t), "end": t, "label": f"{run}. futás"})
            elif kind == "KIZART":
                # a candidate the engine's quality filter excluded: kept visible, never counted unless restored
                code = (r.get("Tipus_Kod") or "").upper()
                filtered.append({"id": event_id(run, t, code), "run": run, "t": t, "code": code,
                                 "label": r.get("Tipus") or CODE_LABELS.get(code, code),
                                 "conf": _num(r.get("Megbizhatosag")), "reason": r.get("Szures_Ok") or "",
                                 "pos_mm": _num(r.get("Pozicio_mm"))})
            elif kind == "HIBA":
                code = (r.get("Tipus_Kod") or "").upper()
                rung = _num(r.get("Letrafok_ID"))
                events.append({"id": event_id(run, t, code), "run": run, "t": t, "end": None, "code": code,
                               "label": r.get("Tipus") or CODE_LABELS.get(code, code),
                               "conf": _num(r.get("Megbizhatosag")), "conf_source": "engine",  # newer engines write it
                               "rung": int(rung) if rung is not None else None, "pos_mm": _num(r.get("Pozicio_mm"))})
        for run, t in starts.items():
            if not any(x["run"] == run for x in runs):
                runs.append({"run": run, "start": t, "end": t, "label": f"{run}. futás"})
    else:
        meas = _one(folder, "_meresi_adatok.csv")
        for r in _read_csv(meas) if meas else []:
            run = int(_num(r.get("Futas_Sorszam")) or 0)
            video_name = video_name or r.get("Video_Fajl", "")
            a, b = _num(r.get("Belepesi_Ido_mp")), _num(r.get("Kilepesi_Ido_mp"))
            if a is not None and b is not None:
                runs.append({"run": run, "start": a, "end": b, "label": f"{run}. futás"})
            for m in _DIP_RE.finditer(r.get("Melynyulasok_Idopontjai_mp") or ""):
                t = float(m.group(1).replace(",", "."))
                code = m.group(2).upper()
                events.append({"id": event_id(run, t, code), "run": run, "t": t, "end": None, "code": code,
                               "label": CODE_LABELS.get(code, code), "conf": None, "rung": None, "pos_mm": None})
    runs.sort(key=lambda x: x["run"])
    events.sort(key=lambda e: e["t"])
    filtered.sort(key=lambda e: e["t"])
    return {"kind": "letra", "video_name": video_name, "runs": runs, "events": events, "hotpad_summary": None,
            "filtered": filtered}


def load_decisions(folder: Path) -> dict[str, Any]:
    try:
        d = json.loads((folder / REVIEW_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d.setdefault("decisions", {})
    d.setdefault("added", [])
    d.setdefault("types", {})
    d.setdefault("hotpad_endpoint", None)
    d.setdefault("rounds", [])
    return d


def _resolve(folder: Path, p: Path) -> Path:
    f = folder.resolve()
    root = (p.folder / RESULTS_DIR).resolve()
    if root not in f.parents or not f.name.startswith("Egyed_") or not f.is_dir():
        raise ValueError("Ismeretlen eredménymappa")
    return f


def subject_folder(p: Project, folder: str) -> Path:
    return _resolve(Path(folder), p)


def find_video(folder: Path, video_name: str = "") -> Optional[Path]:
    """The recording the engine analysed: its link in the session's staging folder, followed to the original."""
    stage = folder.parent / STAGING_DIR
    stem = subject_stem(folder)
    candidates = []
    if stage.is_dir():
        candidates += sorted(x for x in stage.iterdir() if x.stem == stem)
        if video_name:
            candidates.append(stage / video_name)
    if video_name:
        candidates.append(folder.parent / video_name)
    for c in candidates:
        if c.exists():
            return c.resolve()
    return None


def _video_fps(video: Optional[Path]) -> Optional[float]:
    """Frame rate of the recording, for frame-by-frame stepping in the player (None if unknown)."""
    if video is None:
        return None
    try:
        import cv2  # noqa: PLC0415

        cap = cv2.VideoCapture(str(video))
        try:
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        finally:
            cap.release()
    except Exception:  # noqa: BLE001 - OpenCV missing or the file unreadable
        return None
    return round(fps, 4) if 1.0 <= fps <= 1000.0 else None


def summarize(ev: dict[str, Any], dec: dict[str, Any]) -> dict[str, Any]:
    d = dec["decisions"]
    ids = [e["id"] for e in ev["events"]]
    ok = sum(1 for i in ids if d.get(i) == "ok")
    no = sum(1 for i in ids if d.get(i) == "no")
    restored = sum(1 for e in ev.get("filtered") or [] if d.get(e["id"]) == "ok")
    return {"found": len(ids), "confirmed": ok, "rejected": no, "added": len(dec["added"]), "open": len(ids) - ok - no,
            "filtered": len(ev.get("filtered") or []), "restored": restored}


def subjects(p: Project) -> list[dict[str, Any]]:
    base = p.folder / RESULTS_DIR
    out = []
    if not base.is_dir():
        return out
    for test_dir in sorted(x for x in base.iterdir() if x.is_dir()):
        for sess_dir in sorted(x for x in test_dir.iterdir() if x.is_dir()):
            for f in sorted((x for x in sess_dir.iterdir() if x.is_dir() and x.name.startswith("Egyed_")), key=lambda x: natural_key(x.name)):
                ev = load_events(f)
                s = summarize(ev, load_decisions(f))
                from . import quality  # noqa: PLC0415 - quality reads this module's helpers

                q = quality.subject_quality(f)
                out.append({"folder": str(f), "animal": subject_stem(f), "test": test_dir.name, "session": sess_dir.name,
                            "kind": ev["kind"], "runs": len(ev["runs"]), **s,
                            "quality": q["score"], "quality_reasons": q["reasons"]})
    return out


def subject_detail(p: Project, folder: str) -> dict[str, Any]:
    f = subject_folder(p, folder)
    ev = load_events(f)
    dec = load_decisions(f)
    video = find_video(f, ev["video_name"])
    preview = f / PREVIEW_FILE
    playable = video is not None and video.suffix.lower() in BROWSER_EXTS
    reg = _one(f, "_ladder_registration.json")
    ladder = None
    if reg:
        try:
            r = json.loads(reg.read_text(encoding="utf-8"))
            ladder = {"length_mm": r.get("length_mm"), "start_mm": r.get("start_gate_x_mm"), "end_mm": r.get("end_gate_x_mm"),
                      "rungs": r.get("total_rungs")}
        except (OSError, ValueError):
            ladder = None
    cal = _one(f, "_kalibracio.json")
    if ladder is None and cal:  # fixed camera, calibrated by the markers
        try:
            c = json.loads(cal.read_text(encoding="utf-8"))
            rungs = [float(r["x_mm"]) for r in c.get("rungs") or []]
            ladder = {"length_mm": max(rungs + [float(c.get("end_gate_mm") or 0)]), "start_mm": c.get("start_gate_mm"),
                      "end_mm": c.get("end_gate_mm"), "rungs": len(rungs), "rung_mm": rungs}
        except (OSError, ValueError, KeyError, TypeError):
            ladder = None
    types = dec.get("types") or {}
    if ev["kind"] != "hotpad" and any(e.get("conf") is None for e in ev["events"]):
        try:  # the ladder engine reports no confidence: derive one from the pose track, when there is one
            from . import event_confidence  # noqa: PLC0415

            derived = event_confidence.for_events(f, ev["events"])
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            derived = {}
        for e in ev["events"]:
            if e.get("conf") is None and e["id"] in derived:
                e["conf"], e["conf_source"] = derived[e["id"]], "pose"
    for e in ev["events"]:
        ov = str(types.get(e["id"]) or "").upper()
        if ov and ov in CODE_LABELS:
            e["orig_code"] = e["code"]
            e["code"] = ov
            e["label"] = CODE_LABELS[ov]
    beep_cache: Optional[dict[str, Any]] = None
    if ev["kind"] == "hotpad":
        bc = _one(f, "_hang_csippanas.json")
        if bc:
            try:
                beep_cache = json.loads(bc.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                beep_cache = None
    codes = HOTPAD_CODES if ev["kind"] == "hotpad" else LADDER_CODES
    from . import ai_verdict  # noqa: PLC0415

    ai = ai_verdict.load(f) if ev["kind"] != "hotpad" else {"verdicts": {}, "accepted": []}
    return {"folder": str(f), "animal": subject_stem(f), "test": f.parent.parent.name, "session": f.parent.name, **ev,
            "decisions": dec["decisions"], "added": dec["added"], "types": types,
            "code_options": [{"code": c, "label": CODE_LABELS.get(c, c)} for c in codes],
            "reviewer": dec.get("reviewer", ""), "blind": bool(dec.get("blind")), "fps": _video_fps(video),
            "updated": dec.get("updated", ""), "summary": summarize(ev, dec),
            "video": str(video) if video else None, "video_playable": playable, "preview_ready": preview.is_file(),
            "ladder": ladder, "beep_cache": beep_cache, "hotpad_endpoint": dec.get("hotpad_endpoint"),
            "ai_verdicts": ai["verdicts"]}


def save_decisions(
    p: Project,
    folder: str,
    decisions: dict[str, str],
    added: list[dict[str, Any]],
    reviewer: str,
    types: Optional[dict[str, str]] = None,
    blind: bool = False,
) -> dict[str, Any]:
    """``blind``: the reviewer did not see the animal's ID and session (blind review mode); kept once set."""
    f = subject_folder(p, folder)
    ev = load_events(f)
    known = {e["id"] for e in ev["events"]} | {e["id"] for e in ev.get("filtered") or []}
    clean = {k: v for k, v in decisions.items() if k in known and v in ("ok", "no")}
    clean_types = {
        k: str(v).upper()[:20]
        for k, v in (types or {}).items()
        if k in known and str(v).upper() in CODE_LABELS
    }
    adds = []
    for a in added:
        t = _num(a.get("t"))
        if t is None:
            continue
        adds.append({"t": round(t, 3), "run": int(_num(a.get("run")) or 0), "code": str(a.get("code") or "KÉZI")[:20],
                     "note": str(a.get("note") or "")[:200]})
    adds.sort(key=lambda x: x["t"])
    prev = load_decisions(f)
    # When another person saves, the previous reviewer's decisions are kept as a round of their own, so the
    # agreement between reviewers can be computed later (the active decisions are always the latest save).
    rounds = list(prev.get("rounds") or [])
    prev_name = str(prev.get("reviewer") or "").strip()
    if prev_name and reviewer.strip() and prev_name.lower() != reviewer.strip().lower() and (prev["decisions"] or prev["added"]):
        rounds.append({"reviewer": prev_name, "updated": prev.get("updated", ""), "decisions": prev["decisions"],
                       "types": prev["types"], "added": prev["added"]})
        rounds = rounds[-10:]
    data = {"decisions": clean, "rounds": rounds, "added": adds, "types": clean_types, "reviewer": reviewer[:80],
            "blind": bool(blind or prev.get("blind")), "hotpad_endpoint": prev.get("hotpad_endpoint"),
            "updated": dt.datetime.now().isoformat(timespec="seconds")}
    atomic_write_text(f / REVIEW_FILE, json.dumps(data, ensure_ascii=False, indent=2))
    write_session_summary(f.parent)
    return subject_detail(p, str(f))


def save_hotpad_endpoint(
    p: Project,
    folder: str,
    endpoint: dict[str, Any],
    confirm_event_id: str = "",
    reviewer: str = "",
) -> dict[str, Any]:
    """Persist the chosen Hotpad endpoint in ``atnezes.json`` and refresh session summary."""
    f = subject_folder(p, folder)
    ev = load_events(f)
    known = {e["id"] for e in ev["events"]}
    dec = load_decisions(f)
    dec["hotpad_endpoint"] = endpoint
    if confirm_event_id and confirm_event_id in known:
        dec["decisions"][confirm_event_id] = "ok"
    if reviewer:
        dec["reviewer"] = reviewer[:80]
    dec["updated"] = dt.datetime.now().isoformat(timespec="seconds")
    atomic_write_text(f / REVIEW_FILE, json.dumps(dec, ensure_ascii=False, indent=2))
    write_session_summary(f.parent)
    return subject_detail(p, str(f))


def write_session_summary(session_dir: Path) -> Path:
    """One row per animal and run: what the engine found and what the review made of it."""
    rows = []
    for f in sorted(x for x in session_dir.iterdir() if x.is_dir() and x.name.startswith("Egyed_")):
        ev = load_events(f)
        dec = load_decisions(f)
        reviewed = (f / REVIEW_FILE).is_file()
        run_ids = sorted({r["run"] for r in ev["runs"]} | {e["run"] for e in ev["events"]} | {a["run"] for a in dec["added"]})
        for run in run_ids or [0]:
            evs = [e for e in ev["events"] if e["run"] == run]
            ok = sum(1 for e in evs if dec["decisions"].get(e["id"]) == "ok")
            no = sum(1 for e in evs if dec["decisions"].get(e["id"]) == "no")
            add = sum(1 for a in dec["added"] if a["run"] == run)
            rows.append([subject_stem(f), run, len(evs), ok, no, add, len(evs) - ok - no, len(evs) - no + add,
                         "igen" if reviewed else "nem", dec.get("reviewer", "")])
    out = session_dir / SUMMARY_FILE
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["Egyed_ID", "Futas", "Talalt_Db", "Megerositett_Db", "Elvetett_Db", "Hozzaadott_Db", "Ellenorizetlen_Db",
                    "Vegleges_Db", "Atnezve", "Atnezte"])
        w.writerows(rows)
    return out


def ffmpeg_exe() -> Optional[str]:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg  # noqa: PLC0415

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001 - optional dependency
        return None


def make_preview(src: Path, dst: Path) -> None:
    """H.264 copy the browser can play (e.g. from .MTS), at most 1280 px wide."""
    exe = ffmpeg_exe()
    if exe is None:
        raise RuntimeError("Nincs FFmpeg ezen a gépen (pip install imageio-ffmpeg)")
    tmp = dst.with_suffix(".tmp.mp4")
    cmd = [exe, "-y", "-loglevel", "error", "-i", str(src), "-vf", "scale='min(1280,iw)':-2", "-c:v", "libx264",
           "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(tmp)]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0 or not tmp.is_file():
        tmp.unlink(missing_ok=True)
        raise RuntimeError("Az előnézet nem készült el: " + (res.stderr.strip().splitlines() or ["ismeretlen hiba"])[-1])
    tmp.replace(dst)
