"""What changed when a session is analysed again: events that appeared or vanished per animal.

Before a job writes into a results folder that already holds results, :func:`snapshot` records the events found so far;
when the job ends, :func:`compare` lists the differences. Useful after an engine update or other settings: a re-analysis
should not change the data silently. An event counts as the same when it has the same type and lies within ``TOL`` s.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

TOL = 0.25


def snapshot(out_dir: Path) -> dict[str, list[tuple[float, str]]]:
    from ..review import review  # noqa: PLC0415 - review imports this package's inventory

    snap: dict[str, list[tuple[float, str]]] = {}
    if not out_dir.is_dir():
        return snap
    for f in sorted(x for x in out_dir.iterdir() if x.is_dir() and x.name.startswith("Egyed_")):
        try:
            ev = review.load_events(f)["events"]
        except (OSError, ValueError):
            continue
        snap[review.subject_stem(f)] = [(float(e["t"]), str(e.get("code", ""))) for e in ev]
    return snap


def _match(a: list[tuple[float, str]], b: list[tuple[float, str]]) -> tuple[int, int]:
    """(events only in ``a``, events only in ``b``), pairing each event with at most one of the other list."""
    free = list(b)
    only_a = 0
    for t, code in a:
        hit = next((i for i, (u, c) in enumerate(free) if c == code and abs(u - t) <= TOL), None)
        if hit is None:
            only_a += 1
        else:
            free.pop(hit)
    return only_a, len(free)


def compare(before: dict[str, list[tuple[float, str]]], after: dict[str, list[tuple[float, str]]]) -> list[dict[str, Any]]:
    out = []
    for animal in sorted(set(before) & set(after)):
        gone, new = _match(before[animal], after[animal])
        if gone or new:
            out.append({"animal": animal, "before": len(before[animal]), "after": len(after[animal]),
                        "removed": gone, "added": new})
    return out


def summary_lines(diff: list[dict[str, Any]]) -> list[str]:
    return [f"{d['animal']}: {d['before']} → {d['after']} esemény (+{d['added']} új, −{d['removed']} eltűnt)" for d in diff]
