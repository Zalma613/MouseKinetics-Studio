"""Loose identification of a recording from its file name: a *suggestion*, never a decision.

The strict naming scheme (``core.naming``) and the ID card are certain. A name like ``abc_3.mov`` that happens to
contain an animal's ID, the test or the session is only a hint: every field that matched is reported on its own, a
token that fits several animals is reported as ambiguous (nothing is chosen), and nothing is guessed when nothing
matched. The caller shows the result as *suggested* and the user confirms it.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any, Iterable

from ...core.naming import clean_part
from ...core.project import Project

TEST_WORDS = {"letra": "letra", "ladder": "letra", "hotpad": "hotpad", "hotplate": "hotpad"}


def tokens(stem: str) -> list[str]:
    return [t.lower() for t in re.split(r"[^A-Za-z0-9]+", stem) if t]


def _animals(low: list[str], animal_ids: Iterable[str]) -> list[str]:
    found: list[str] = []
    for aid in animal_ids:
        a = str(aid).strip()
        if a and (a.lower() in low or clean_part(a).lower() in low) and a not in found:
            found.append(a)
    return found


def _tests(p: Project, low: list[str]) -> list[str]:
    found: list[str] = []
    for t in low:
        if t in TEST_WORDS and TEST_WORDS[t] not in found:
            found.append(TEST_WORDS[t])
    for t in p.tests:
        if t.lower() in low and t not in found:
            found.append(t)
    return found


def _sessions(p: Project, low: list[str]) -> list[str]:
    found: list[str] = []
    for s in p.sessions:
        if {s.key.lower(), clean_part(s.name).lower()} & set(low) and s.key not in found:
            found.append(s.key)
    return found


def _id_and_trial(low: list[str], found: list[str]) -> tuple[list[str], int]:
    """Animals can have plain numbers as IDs, and so can trials: in ``D9_1`` both ``D9`` and ``1`` are IDs.

    When one candidate is directly followed by a number that is another candidate (``<ID>_<number>``), the first is
    the animal and the number is the trial. Returns the remaining candidates and the trial (0 when none was found).
    """
    if len(found) == 1:  # ``<ID>_<number>``: the number is the trial
        a = found[0].lower()
        i = next((n for n, t in enumerate(low) if t in (a, clean_part(found[0]).lower())), -1)
        nxt = low[i + 1] if 0 <= i and i + 1 < len(low) else ""
        return found, int(nxt) if nxt.isdigit() and len(nxt) <= 3 else 0
    if len(found) < 2:
        return found, 0
    pos = {a: [i for i, t in enumerate(low) if t in (a.lower(), clean_part(a).lower())] for a in found}
    for a in found:
        for i in pos[a]:
            nxt = low[i + 1] if i + 1 < len(low) else ""
            if nxt.isdigit() and any(b != a and b.lower() == nxt for b in found):
                rest = [b for b in found if b == a or b.lower() != nxt]
                if len(rest) == 1:
                    return rest, int(nxt)
    return found, 0


def apply_template(template: str, stem: str) -> dict[str, str]:
    """Read ``{animal}``, ``{trial}``, ``{test}`` and ``{session}`` out of a name such as ``{animal}_{trial}``."""
    parts = re.split(r"\{(animal|trial|test|session)\}", template)
    if len(parts) < 3:
        return {}
    rx = ""
    for n, part in enumerate(parts):
        rx += f"(?P<{part}>[^_\\-. ]+)" if n % 2 else re.escape(part)
    m = re.fullmatch(rx, stem, re.IGNORECASE)
    return {k: v for k, v in m.groupdict().items() if v} if m else {}


def _session_by_date(p: Project, when: dt.date, within_days: int = 3) -> str:
    best, best_gap = "", within_days + 1
    for s in p.sessions:
        try:
            gap = abs((dt.date.fromisoformat(str(s.date)[:10]) - when).days)
        except ValueError:
            continue
        if gap < best_gap:
            best, best_gap = s.key, gap
        elif gap == best_gap:
            best = ""  # two sessions equally near: no guess
    return best if best_gap <= within_days else ""


def suggest(p: Project, name: str, animal_ids: Iterable[str], template: str = "", folder: str = "",
            file_date: dt.date | None = None) -> dict[str, Any]:
    """Fields of ``name`` that matched uniquely (``animal`` / ``test`` / ``session``) and the ambiguous ones.

    Returns ``{"animal": ..., "test": ..., "session": ..., "trial": n, "ambiguous": {field: [candidates]},
    "from": {field: where}}``; a field that did not match, or matched several things, is left out of the values.
    ``template`` is the source folder's file name pattern, ``folder`` its name and ``file_date`` the recording's date:
    a test and a session the name does not give are looked for there. All of it stays a suggestion.
    """
    stem = name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    stem = stem.rsplit(".", 1)[0] if "." in stem else stem
    low = tokens(stem)
    out: dict[str, Any] = {"ambiguous": {}, "from": {}}
    ids = [str(a).strip() for a in animal_ids if str(a).strip()]
    by_template = apply_template(template, stem) if template else {}
    animals = _animals(low, ids)
    trial = 0
    if by_template.get("animal"):
        hit = [a for a in ids if a.lower() == by_template["animal"].lower() or clean_part(a).lower() == by_template["animal"].lower()]
        if len(hit) == 1:
            animals = hit
            trial = int(by_template["trial"]) if str(by_template.get("trial", "")).isdigit() else 0
            out["from"]["animal"] = "sablon"
    if trial == 0:
        animals, trial = _id_and_trial(low, animals)
    tests, sessions = _tests(p, low), _sessions(p, low)
    for field, found in (("animal", animals), ("test", tests), ("session", sessions)):
        if len(found) == 1:
            out[field] = found[0]
            out["from"].setdefault(field, "fájlnév")
        elif len(found) > 1:
            out["ambiguous"][field] = found
    if trial:
        out["trial"] = trial
    if "animal" in out:  # the folder and the date only help once the file itself is known to be an animal's
        flow = tokens(folder)
        if "test" not in out and "test" not in out["ambiguous"]:
            t = _tests(p, flow)
            if len(t) == 1:
                out["test"], out["from"]["test"] = t[0], "mappanév"
        if "session" not in out and "session" not in out["ambiguous"]:
            ss = _sessions(p, flow)
            if len(ss) == 1:
                out["session"], out["from"]["session"] = ss[0], "mappanév"
            elif not ss and file_date is not None:
                d = _session_by_date(p, file_date)
                if d:
                    out["session"], out["from"]["session"] = d, "dátum"
    return out
