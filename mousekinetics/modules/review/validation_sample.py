"""Validation sample: a random share of the ladder recordings, scored by hand without seeing the detector.

Reviewing what the detector found anchors the reviewer on its candidates, so the number of missed events is
underestimated and sensitivity looks better than it is. For an honest check the recordings are drawn at random (a fixed
seed, so the draw can be repeated and is written to the audit log), at least ``share`` of every session and group, and
each is scored on an empty timeline: the reviewer only marks the faults they see. Afterwards the marks are matched with
the detector's events in a time window (same limb when both name one). A recording the reviewer watched to the end
counts even when nothing was marked ("watched, no fault"): zero faults is then a real result.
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
        if s["kind"] != "letra":
            continue
        g = group_of.get(str(s["animal"]).upper(), "Egyéb")
        cells.setdefault((s["session"], g), []).append({"folder": s["folder"], "animal": s["animal"], "session": s["session"], "group": g})
    items: list[dict[str, Any]] = []
    for (sess, g) in sorted(cells):
        pool = sorted(cells[(sess, g)], key=lambda x: str(x["animal"]))
        k = min(len(pool), max(1, math.ceil(share * len(pool))))
        items += random.Random(f"{seed}|{sess}|{g}").sample(pool, k)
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


def load_score(folder: Path) -> dict[str, Any]:
    try:
        d = json.loads((folder / SCORE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d.setdefault("marks", [])
    d.setdefault("complete", False)
    return d


def in_sample(p: Project, folder: str) -> bool:
    s = load(p)
    return bool(s) and any(Path(i["folder"]) == Path(folder) for i in s["items"])


def detail(p: Project, folder: str) -> dict[str, Any]:
    """The review subject as the blind scorer sees it: no detector events, no decisions, no AI verdicts."""
    if not in_sample(p, folder):
        raise ValueError("A felvétel nincs a validációs mintában.")
    d = subject_detail(p, folder)
    sc = load_score(Path(d["folder"]))
    d.update({"events": [], "decisions": {}, "types": {}, "ai_verdicts": {}, "conf": None, "added": sc["marks"],
              "complete": bool(sc["complete"]), "reviewer": sc.get("reviewer", ""), "validation": True,
              "summary": {"found": 0, "confirmed": 0, "rejected": 0, "added": len(sc["marks"]), "open": 0}})
    return d


def save_score(p: Project, folder: str, marks: list[dict[str, Any]], complete: bool, reviewer: str) -> dict[str, Any]:
    if not in_sample(p, folder):
        raise ValueError("A felvétel nincs a validációs mintában.")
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
    data = {"marks": clean, "complete": bool(complete), "reviewer": reviewer[:80],
            "updated": dt.datetime.now().isoformat(timespec="seconds")}
    atomic_write_text(f / SCORE_FILE, json.dumps(data, ensure_ascii=False, indent=2))
    audit.log(p.folder, "validacio_pontozas", {"animal": f.name, "marks": len(clean), "complete": bool(complete)},
              who=reviewer, key=str(f))
    return detail(p, folder)


def _compatible(a: str, b: str) -> bool:
    a, b = a.upper(), b.upper()
    if a == b:
        return True
    # a generic mark ("paw", "manual") fits any paw fault; two different limbs never match
    generic = {"PAW", "KÉZI"}
    return (a in generic and b in PAW_CODES) or (b in generic and a in PAW_CODES)


def match(events: list[dict[str, Any]], marks: list[dict[str, Any]], window: float = WINDOW_S) -> dict[str, int]:
    """Greedy one-to-one matching, closest pairs first. Returns tp / fp (detector only) / fn (hand only)."""
    pairs = sorted(((abs(float(e["t"]) - float(m["t"])), i, j) for i, e in enumerate(events) for j, m in enumerate(marks)
                    if abs(float(e["t"]) - float(m["t"])) <= window and _compatible(str(e.get("code", "")), str(m.get("code", "")))))
    used_e: set[int] = set()
    used_m: set[int] = set()
    for _, i, j in pairs:
        if i in used_e or j in used_m:
            continue
        used_e.add(i)
        used_m.add(j)
    tp = len(used_e)
    return {"tp": tp, "fp": len(events) - tp, "fn": len(marks) - tp}


def scored_rows(p: Project) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Per scored sample recording the matched counts, plus how many recordings of the sample each session has."""
    s = load(p)
    rows: list[dict[str, Any]] = []
    drawn: dict[str, int] = {}
    for it in (s or {}).get("items", []):
        drawn[it["session"]] = drawn.get(it["session"], 0) + 1
        sc = load_score(Path(it["folder"]))
        if not sc["complete"]:
            continue
        ev = load_events(Path(it["folder"]))["events"]
        rows.append({"animal": it["animal"], "session": it["session"], "group": it["group"], "blind": True,
                     **match(ev, sc["marks"])})
    return rows, drawn
