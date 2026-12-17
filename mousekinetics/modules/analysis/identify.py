"""Loose identification of a recording from its file name: a *suggestion*, never a decision.

The strict naming scheme (``core.naming``) and the ID card are certain. A name like ``abc_3.mov`` that happens to
contain an animal's ID, the test or the session is only a hint: every field that matched is reported on its own, a
token that fits several animals is reported as ambiguous (nothing is chosen), and nothing is guessed when nothing
matched. The caller shows the result as *suggested* and the user confirms it.
"""

from __future__ import annotations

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


def suggest(p: Project, name: str, animal_ids: Iterable[str]) -> dict[str, Any]:
    """Fields of ``name`` that matched uniquely (``animal`` / ``test`` / ``session``) and the ambiguous ones.

    Returns ``{"animal": ..., "test": ..., "session": ..., "ambiguous": {field: [candidates]}}``; a field that did
    not match, or matched several things, is left out of the values.
    """
    stem = name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    stem = stem.rsplit(".", 1)[0] if "." in stem else stem
    low = tokens(stem)
    out: dict[str, Any] = {"ambiguous": {}}
    for field, found in (("animal", _animals(low, animal_ids)), ("test", _tests(p, low)), ("session", _sessions(p, low))):
        if len(found) == 1:
            out[field] = found[0]
        elif len(found) > 1:
            out["ambiguous"][field] = found
    return out
