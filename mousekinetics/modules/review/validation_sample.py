"""Validation sample: a random share of the ladder recordings, scored by hand without seeing the detector.

Reviewing what the detector found anchors the reviewer on its candidates, so the number of missed events is
underestimated and sensitivity looks better than it is. For an honest check the recordings are drawn at random (a fixed
seed, so the draw can be repeated and is written to the audit log), at least ``share`` of every session and group, and
each is scored on an empty timeline: the reviewer only marks the faults they see. Afterwards the marks are matched with
the detector's events in a time window (same limb when both name one). A recording the reviewer watched to the end
counts even when nothing was marked ("watched, no fault"): zero faults is then a real result.

Two independent scorers can score the same recording: each one's marks are kept under their own name and a scorer is
only ever shown their own marks. Where the two disagree (a mark only one made), a third person, the adjudicator, decides
blind (the marks come without the scorer's name) whether it is a real fault; the reference is then the shared marks plus
the confirmed ones. Until that is done, the report gives the detector's figures against the shared marks (intersection,
which flatters sensitivity), against all marks of both (union, which flatters precision) and for each scorer separately. Hot plate recordings are in the sample too; there the scorer enters the latency they
timed by hand (stopwatch), which is compared with the engine's.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import random
from pathlib import Path
from typing import Any, Optional

from ...core import audit
from ...core.animals import included
from ...core.fsutil import atomic_write_text
from ...core.project import Project
from . import validation_stats as vs
from .review import LADDER_CODES, load_events, subject_detail, subjects

SAMPLE_FILE = Path("statisztika") / "validacio_minta.json"
SCORE_FILE = "atnezes_validacio.json"
WINDOW_S = 0.3  # a manual mark and a detector event this close in time are the same fault
PAW_CODES = {"PAW", "FOREPAW", "HINDPAW"}


def _group_of(p: Project) -> dict[str, str]:
    _, rows = p.animals()
    return {str(r.get("Egyed_ID", "")).strip().upper(): (r.get("Csoport") or "").strip() or "Egyéb" for r in included(rows)}


def draw(p: Project, share: float = 0.10, seed: Optional[int] = None, who: str = "") -> dict[str, Any]:
    """Draw the sample (at least ``share``, and at least one recording, per session and group) and save it."""
    share = min(1.0, max(0.01, float(share)))
    seed = int(seed) if seed is not None else random.SystemRandom().randrange(1, 2**31)
    group_of = _group_of(p)
    cells: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for s in subjects(p):
        g = group_of.get(str(s["animal"]).upper(), "Egyéb")
        cells.setdefault((s["kind"], s["session"], g), []).append(
            {"folder": s["folder"], "animal": s["animal"], "session": s["session"], "group": g, "kind": s["kind"]})
    items: list[dict[str, Any]] = []
    for (kind, sess, g) in sorted(cells):
        pool = sorted(cells[(kind, sess, g)], key=lambda x: str(x["animal"]))
        k = min(len(pool), max(1, math.ceil(share * len(pool))))
        # the ladder draw keeps its old seed key, so a sample drawn before hot plate recordings joined is unchanged
        key = f"{seed}|{sess}|{g}" if kind == "letra" else f"{seed}|{kind}|{sess}|{g}"
        items += random.Random(key).sample(pool, k)
    data = {"seed": seed, "share": share, "drawn": dt.datetime.now().isoformat(timespec="seconds"), "items": items}
    (p.folder / SAMPLE_FILE).parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(p.folder / SAMPLE_FILE, json.dumps(data, ensure_ascii=False, indent=2))
    audit.log(p.folder, "validacio_minta", {"seed": seed, "share": share, "recordings": len(items),
                                            "of": sum(len(v) for v in cells.values())}, who=who)
    return data


def load(p: Project) -> Optional[dict[str, Any]]:
    try:
        return json.loads((p.folder / SAMPLE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _read_file(folder: Path) -> dict[str, Any]:
    """The score file without its (old or new) scorer entries, i.e. what must survive when a scorer saves: the adjudication."""
    try:
        d = json.loads((folder / SCORE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in d.items() if k == "adjudication"} if isinstance(d, dict) else {}


def _read_scores(folder: Path) -> dict[str, dict[str, Any]]:
    """{scorer: {"marks", "complete", "latency_s", "updated"}}; the older single-scorer file is read as one scorer."""
    try:
        d = json.loads((folder / SCORE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if isinstance(d.get("scorers"), dict):
        return {str(k): v for k, v in d["scorers"].items() if isinstance(v, dict)}
    if "marks" in d or "complete" in d:
        return {str(d.get("reviewer") or "(névtelen)"): {"marks": d.get("marks", []), "complete": bool(d.get("complete")),
                                                           "updated": d.get("updated", "")}}
    return {}


def load_scores(folder: Path) -> dict[str, dict[str, Any]]:
    """Every scorer's record of one recording, by name."""
    out = {}
    for name, v in _read_scores(folder).items():
        out[name] = {"marks": list(v.get("marks") or []), "complete": bool(v.get("complete")),
                     "latency_s": v.get("latency_s"), "updated": v.get("updated", "")}
    return out


def load_score(folder: Path, reviewer: Optional[str] = None) -> dict[str, Any]:
    """One scorer's record; without a name the first one (the usual single-scorer case)."""
    sc = load_scores(folder)
    name = reviewer if reviewer in sc else (next(iter(sorted(sc)), None) if reviewer is None else None)
    d = dict(sc[name]) if name else {"marks": [], "complete": False, "latency_s": None}
    d["reviewer"] = name or (reviewer or "")
    return d


def completed(folder: Path) -> dict[str, dict[str, Any]]:
    """The scorers who watched the recording to the end, by name."""
    return {n: v for n, v in sorted(load_scores(folder).items()) if v["complete"]}


def sample_folders(p: Project) -> set[str]:
    """The result folders in the validation sample, as POSIX strings. They are never used to tune anything."""
    return {Path(i["folder"]).as_posix() for i in (load(p) or {}).get("items", [])}


def in_sample(p: Project, folder: str) -> bool:
    s = load(p)
    return bool(s) and any(Path(i["folder"]) == Path(folder) for i in s["items"])


def detail(p: Project, folder: str, reviewer: str = "") -> dict[str, Any]:
    """The review subject as the blind scorer sees it: no detector events, no decisions, no AI verdicts, and only
    the scorer's own marks."""
    if not in_sample(p, folder):
        raise ValueError("A felvétel nincs a validációs mintában.")
    d = subject_detail(p, folder)
    sc = load_scores(Path(d["folder"])).get((reviewer or "").strip()) or {"marks": [], "complete": False, "latency_s": None}
    d.update({"events": [], "decisions": {}, "types": {}, "ai_verdicts": {}, "conf": None, "added": sc["marks"],
              "complete": bool(sc["complete"]), "reviewer": (reviewer or "").strip(), "validation": True,
              "latency_s": sc.get("latency_s"), "hotpad_summary": None,
              "summary": {"found": 0, "confirmed": 0, "rejected": 0, "added": len(sc["marks"]), "open": 0}})
    return d


def save_score(p: Project, folder: str, marks: list[dict[str, Any]], complete: bool, reviewer: str,
               latency_s: Optional[float] = None) -> dict[str, Any]:
    if not in_sample(p, folder):
        raise ValueError("A felvétel nincs a validációs mintában.")
    name = (reviewer or "").strip()[:80]
    if not name:
        raise ValueError("Add meg a pontozó nevét (Ki nézte át): a vak pontozást névhez kötjük.")
    f = Path(folder)
    clean = []
    for m in marks:
        try:
            t = float(m["t"])
        except (KeyError, TypeError, ValueError):
            continue
        code = str(m.get("code") or "KÉZI").upper()[:20]
        clean.append({"t": round(t, 3), "run": int(m.get("run") or 0), "code": code if code in LADDER_CODES else "KÉZI"})
    clean.sort(key=lambda x: x["t"])
    lat = None
    if latency_s is not None:
        lat = float(latency_s)
        if not 0 <= lat < 3600:
            raise ValueError("A kézi latencia 0 és 3600 s közötti szám legyen.")
        lat = round(lat, 2)
    scorers = _read_scores(f)
    scorers[name] = {"marks": clean, "complete": bool(complete), "latency_s": lat,
                     "updated": dt.datetime.now().isoformat(timespec="seconds")}
    atomic_write_text(f / SCORE_FILE, json.dumps({**_read_file(f), "scorers": scorers}, ensure_ascii=False, indent=2))
    audit.log(p.folder, "validacio_pontozas", {"animal": f.name, "marks": len(clean), "complete": bool(complete),
                                               "latency_s": lat}, who=name, key=f"{f}|{name}")
    return detail(p, folder, name)


def match(events: list[dict[str, Any]], marks: list[dict[str, Any]], window: float = WINDOW_S) -> dict[str, int]:
    """One-to-one matching of detector events with marks. Returns tp / fp (detector only) / fn (hand only)."""
    c = vs.counts(events, marks, window)
    return {"tp": c["tp"], "fp": c["fp"], "fn": c["fn"]}


def _key(m: dict[str, Any]) -> str:
    return f"{float(m['t']):.3f}|{str(m.get('code') or 'PAW').upper()}"


def disagreements(folder: Path) -> list[dict[str, Any]]:
    """The marks only one of the two scorers made, for the adjudicator: time and fault type, never whose they are."""
    done = completed(folder)
    names = list(done)
    if len(names) < 2:
        return []
    cons = vs.consensus(done[names[0]]["marks"], done[names[1]]["marks"], WINDOW_S)
    return [{"key": _key(m), "t": round(m["t"], 3), "code": m["code"], "run": m["run"]} for m in cons["unmatched"]]


def load_adjudication(folder: Path) -> dict[str, Any]:
    try:
        d = json.loads((folder / SCORE_FILE).read_text(encoding="utf-8")).get("adjudication")
    except (OSError, ValueError, AttributeError):
        d = None
    return d if isinstance(d, dict) else {"by": "", "decisions": {}, "complete": False}


def save_adjudication(p: Project, folder: str, decisions: dict[str, bool], complete: bool, adjudicator: str) -> dict[str, Any]:
    """The adjudicator's blind verdicts (``{mark key: is a real fault}``). The adjudicator must not be one of the two scorers."""
    if not in_sample(p, folder):
        raise ValueError("A felvétel nincs a validációs mintában.")
    name = (adjudicator or "").strip()[:80]
    if not name:
        raise ValueError("Add meg a döntnök nevét.")
    f = Path(folder)
    if name in load_scores(f):
        raise ValueError("A döntnök nem lehet azonos a két pontozó egyikével.")
    known = {m["key"] for m in disagreements(f)}
    clean = {k: bool(v) for k, v in decisions.items() if k in known}
    adj = {"by": name, "decisions": clean, "complete": bool(complete) and set(clean) == known,
           "updated": dt.datetime.now().isoformat(timespec="seconds")}
    try:
        d = json.loads((f / SCORE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d["adjudication"] = adj
    atomic_write_text(f / SCORE_FILE, json.dumps(d, ensure_ascii=False, indent=2))
    audit.log(p.folder, "validacio_donto", {"animal": f.name, "decided": len(clean), "of": len(known), "complete": adj["complete"]},
              who=name, key=f"{f}|donto")
    return {"disagreements": disagreements(f), "adjudication": adj}


def reference_variants(folder: Path) -> dict[str, Any]:
    """Every reference a recording can be judged against: ``intersection`` (marks both scorers made), ``union`` (all marks of
    both), ``adjudicated`` (shared marks plus the ones the adjudicator confirmed; ``None`` until all disagreements are decided)
    and ``scorers`` (each scorer's own marks). ``None`` entries when two scorers have not both finished."""
    done = completed(folder)
    names = list(done)
    out: dict[str, Any] = {"scorers": {n: list(done[n]["marks"]) for n in names}, "two": len(names) >= 2,
                           "intersection": None, "union": None, "adjudicated": None}
    if len(names) < 2:
        if names:
            single = list(done[names[0]]["marks"])
            out.update({"intersection": single, "union": single, "adjudicated": single})
        return out
    cons = vs.consensus(done[names[0]]["marks"], done[names[1]]["marks"], WINDOW_S)
    extra = [{"t": m["t"], "code": m["code"], "run": m["run"]} for m in cons["unmatched"]]
    out["intersection"] = list(cons["marks"])
    out["union"] = sorted(list(cons["marks"]) + extra, key=lambda m: m["t"])
    adj = load_adjudication(folder)
    if not extra:
        out["adjudicated"] = list(cons["marks"])
    elif adj.get("complete"):
        ok = {k for k, v in (adj.get("decisions") or {}).items() if v}
        out["adjudicated"] = sorted(list(cons["marks"]) + [m for m in extra if _key(m) in ok], key=lambda m: m["t"])
    return out


def reference_marks(folder: Path) -> tuple[Optional[list[dict[str, Any]]], dict[str, Any]]:
    """The hand-made reference of a recording and how it came about.

    With two scorers who finished, the reference is the marks both made plus the ones the adjudicator confirmed (only the
    shared marks until the adjudicator has decided); with one, that scorer's marks. ``None`` when nobody has finished it. The second element gives the scorers, and how many marks only one of two scorers made.
    """
    done = completed(folder)
    names = list(done)
    if not names:
        return None, {"scorers": []}
    if len(names) == 1:
        return list(done[names[0]]["marks"]), {"scorers": names, "single": True}
    a, b = done[names[0]]["marks"], done[names[1]]["marks"]
    cons = vs.consensus(a, b, WINDOW_S)
    adjudicated = reference_variants(folder)["adjudicated"]
    return (adjudicated if adjudicated is not None else cons["marks"]), {
        "scorers": names[:2], "single": False, "only_a": cons["only_a"], "only_b": cons["only_b"],
        "labels": cons["labels"], "n_a": len(a), "n_b": len(b), "adjudicated": adjudicated is not None}


def scored_rows(p: Project) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Per scored ladder sample recording the matched counts, plus how many recordings of the sample each session has."""
    s = load(p)
    rows: list[dict[str, Any]] = []
    drawn: dict[str, int] = {}
    for it in (s or {}).get("items", []):
        if it.get("kind", "letra") != "letra":
            continue
        drawn[it["session"]] = drawn.get(it["session"], 0) + 1
        ref, info = reference_marks(Path(it["folder"]))
        if ref is None:
            continue
        ev = load_events(Path(it["folder"]))["events"]
        c = vs.counts(ev, ref, WINDOW_S)
        var = reference_variants(Path(it["folder"]))
        by_variant = {k: vs.counts(ev, var[k], WINDOW_S) for k in ("intersection", "union", "adjudicated") if var[k] is not None}
        by_scorer = {n: vs.counts(ev, m, WINDOW_S) for n, m in var["scorers"].items()}
        rows.append({"animal": it["animal"], "session": it["session"], "group": it["group"], "blind": True,
                     "tp": c["tp"], "fp": c["fp"], "fn": c["fn"], "categories": c["categories"],
                     "n_auto": len(ev), "n_ref": len(ref), "scorers": info["scorers"], "two": not info.get("single", True),
                     "folder": it["folder"], "by_variant": by_variant, "by_scorer": by_scorer})
    return rows, drawn
