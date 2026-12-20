"""Step counting for the horizontal ladder: faults per step, not only faults per run.

The engine counts paw dips below the rung line but not the steps. A slower animal that takes more steps then "earns"
more faults, so the plain fault count depends on the length of the run and on the step count as well. From the pose
track (fore and hind paw in ladder millimetres) this module finds where each paw stands (a *stance*), takes two
successive stances of one paw as a *step* and marks a step *faulty* when a fault of the same limb (confirmed or not
rejected) falls in it. The result is a fault rate, ``faulty steps / steps``, per limb and overall.

Everything is in physical units, so it needs a mm calibration; without one no step is counted.
The thresholds are first values: tune them on the validation set (never on the data that is analysed afterwards).
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional

LIMBS = (("FOREPAW", "Mellső"), ("HINDPAW", "Hátsó"))
STANCE_FILE_SUFFIX = "_lepesek.csv"

# A paw is "down" when, on the 60 Hz grid, it moves at most STANCE_MAX_STEP_MM per sample and is not lifted more than
# STANCE_MAX_LIFT_MM above the rung line, for at least STANCE_MIN_S.
HZ = 60.0
STANCE_MAX_STEP_MM = 2.2
STANCE_MAX_LIFT_MM = 6.0
STANCE_MIN_S = 0.04
# Two successive stances of one paw make a step when the paw advanced between MIN and MAX mm in the travel direction.
MIN_ADVANCE_MM = 12.0
MAX_ADVANCE_MM = 110.0
# (Listed among the limits to tune on the validation sample; the run table shows how many steps used the rung rule.)
# A stance belongs to a rung only when it is within this share of the gap to the neighbouring rung of that rung's x:
# near the midpoint between two rungs the rung is unknown (None), so noise there neither makes a step nor a replacement.
RUNG_TOL_FRAC = 0.35
# A fault belongs to a step when it lies between its first stance's start and its second stance's end, plus this margin.
FAULT_MARGIN_S = 0.12

# Metz-Whishaw-style score of one step. Only what a single (top or oblique) camera can tell is scored:
# 6 correct placement, 4 correction (the paw touched down, was drawn back and placed again), 2 slight slip,
# 1 deep slip; with the rung identity of the stances also 3 (replacement on another rung). DEEP_SLIP_MM is a
# provisional value: tune it on the validation sample (3.1) before relying on the scores.
DEEP_SLIP_MM = 12.0
# Added with the second review list (C4): 3 replacement on another rung (needs the rung identity of the stances, known from the
# calibration), 5 partial placement (a step flagged ``partial`` by a source that sees the contact surface: a second
# camera or keypoint; nothing in this module sets it), and 0 also for a body drop: the paw sank BODY_DROP_MM or more below the
# rung line, which a paw slip cannot do. BODY_DROP_MM is provisional like DEEP_SLIP_MM.
BODY_DROP_MM = 40.0
SCORE_LABELS = {6: "helyes letétel", 5: "részleges letétel (csak második nézettel)", 4: "korrekció", 3: "áthelyezés másik fokra",
                2: "enyhe megcsúszás", 1: "mély csúszás", 0: "teljes kihagyás / testleesés / nem rendelhető"}
# A fault that fits no step (a deep slip or a miss breaks the chain of stances, so no step exists there) is a faulty step
# without a placement: it counts as a step and as a faulty step, scores 0 and is counted separately as well.
UNASSIGNED_POOL = "PAW"


@dataclass
class Stance:
    t0: float
    t1: float
    x_mm: float
    depth_mm: Optional[float]
    rung: Optional[int] = None


def _rung_of(x_mm: float, rungs: list[tuple[int, float]]) -> Optional[int]:
    """The rung (``rungs``: ``[(id, x_mm)]``) a stance at ``x_mm`` stands on, or ``None`` when it is not clearly on one:
    farther than ``RUNG_TOL_FRAC`` of the gap to the nearest neighbouring rung."""
    best = min(rungs, key=lambda r: abs(r[1] - x_mm))
    others = [abs(r[1] - best[1]) for r in rungs if r is not best]
    if others and abs(best[1] - x_mm) > RUNG_TOL_FRAC * min(others):
        return None
    return best[0]


def detect_stances(
    samples: list[tuple[float, float, Optional[float]]],
    max_step_mm: float = STANCE_MAX_STEP_MM,
    max_lift_mm: float = STANCE_MAX_LIFT_MM,
    min_s: float = STANCE_MIN_S,
    hz: float = HZ,
    rungs: Optional[list[tuple[int, float]]] = None,
) -> list[Stance]:
    """Stances in one continuous, evenly sampled ``[(t, x_mm, depth_mm or None)]`` segment.

    ``depth_mm`` is the depth below the rung line (positive = lower); a paw lifted higher than ``max_lift_mm`` above it
    is in the swing phase even when it happens to move slowly. ``None`` means the height is unknown: not checked."""
    out: list[Stance] = []
    cur: list[tuple[float, float, Optional[float]]] = []

    def close() -> None:
        if len(cur) >= 2 and (cur[-1][0] - cur[0][0]) + 1.0 / hz >= min_s - 1e-9:
            xs = [c[1] for c in cur]
            ds = [c[2] for c in cur if c[2] is not None]
            mx = sum(xs) / len(xs)
            rid = _rung_of(mx, rungs) if rungs else None
            out.append(Stance(cur[0][0], cur[-1][0], mx, max(ds) if ds else None, rid))

    for j in range(1, len(samples)):
        t, x, d = samples[j]
        slow = abs(x - samples[j - 1][1]) <= max_step_mm
        low = d is None or d >= -max_lift_mm
        if slow and low:
            if not cur:
                cur.append(samples[j - 1])
            cur.append(samples[j])
        else:
            close()
            cur = []
    close()
    return out


def build_steps(
    stances: list[Stance],
    direction: float,
    min_advance_mm: float = MIN_ADVANCE_MM,
    max_advance_mm: float = MAX_ADVANCE_MM,
) -> list[dict[str, Any]]:
    """Steps between successive stances of one limb. ``direction``: +1 when the animal moves towards larger x."""
    steps: list[dict[str, Any]] = []
    sign = 1.0 if direction >= 0 else -1.0
    replaced = 0
    other_rung = False
    for a, b in zip(stances, stances[1:], strict=False):
        adv = (b.x_mm - a.x_mm) * sign
        known = a.rung is not None and b.rung is not None
        if known:
            # both rungs known: a step is a change to a rung further on; the same rung is a correction, an earlier one a
            # replacement on another rung. The mm threshold is not used (rungs may be closer than MIN_ADVANCE_MM).
            moved = a.rung != b.rung
            is_step = moved and 0 < adv <= max_advance_mm
            is_back = moved and adv <= 0
            is_same = not moved
        else:
            is_step = min_advance_mm <= adv <= max_advance_mm
            is_back = False
            is_same = abs(adv) < min_advance_mm
        if is_step:
            steps.append({"t0": a.t0, "t1": b.t1, "from_mm": a.x_mm, "to_mm": b.x_mm,
                          "advance_mm": adv, "depth_mm": max([d for d in (a.depth_mm, b.depth_mm) if d is not None], default=None),
                          "faulty": False, "replaced": replaced, "replaced_other_rung": other_rung,
                          "from_rung": a.rung, "to_rung": b.rung, "rule": "fok" if known else "mm"})
            replaced = 0
            other_rung = False
        elif is_same:
            replaced += 1  # put down again at the same place: the previous placement was corrected
        elif is_back:
            replaced += 1
            other_rung = True  # ... on another rung (both placements are certain)
    return steps


def score_step(step: dict[str, Any], deep_mm: float = DEEP_SLIP_MM, body_drop_mm: float = BODY_DROP_MM) -> int:
    """Score of one step (see ``SCORE_LABELS``); faults decide first, then a re-placement. A body drop is also a fault
    (``score_steps`` marks it faulty), so a score of 0 and the fault columns agree."""
    if step.get("unassigned") or step.get("miss"):
        return 0
    depth = step.get("depth_mm")
    if depth is not None and depth >= body_drop_mm:
        return 0
    if step.get("faulty"):
        return 1 if (depth is not None and depth >= deep_mm) else 2
    if step.get("replaced"):
        return 3 if step.get("replaced_other_rung") else 4
    if step.get("partial"):
        return 5
    return 6


def zero_reason(step: dict[str, Any], body_drop_mm: float = BODY_DROP_MM) -> str:
    """Why a step scores 0: ``nem_rendelt`` (a fault that fits no step), ``testleeses`` (the paw sank ``body_drop_mm`` or
    more below the rung line) or ``kihagyas`` (flagged as a total miss); empty for any other step."""
    if step.get("unassigned"):
        return "nem_rendelt"
    if step.get("miss"):
        return "kihagyas"
    depth = step.get("depth_mm")
    if depth is not None and depth >= body_drop_mm:
        return "testleeses"
    return ""


def score_steps(steps_by_limb: dict[str, list[dict[str, Any]]], deep_mm: float = DEEP_SLIP_MM,
                body_drop_mm: float = BODY_DROP_MM) -> None:
    for pool in steps_by_limb.values():
        for s in pool:
            depth = s.get("depth_mm")
            if depth is not None and depth >= body_drop_mm:
                s["faulty"] = True  # a sink of 40 mm or more is surely a fault, whether or not the engine saw a dip
            s["score"] = score_step(s, deep_mm, body_drop_mm)


def mark_faults(
    steps_by_limb: dict[str, list[dict[str, Any]]],
    faults: Iterable[tuple[float, str]],
    margin_s: float = FAULT_MARGIN_S,
    unassigned_out: Optional[list[tuple[float, str]]] = None,
) -> int:
    """Marks the steps that contain a fault; returns how many faults fell in no step.

    The faults that fell in no step are appended to ``unassigned_out`` when it is given (see ``add_unassigned_steps``).

    A fault of a known limb (FOREPAW / HINDPAW) is looked for among that limb's steps; any other fault (``PAW``,
    hand-added) among the steps of both limbs. Every fault marks at most one step, the nearest one."""
    unassigned = 0
    for t, code in faults:
        pools = [steps_by_limb.get(code, [])] if code in steps_by_limb else list(steps_by_limb.values())
        best: Optional[dict[str, Any]] = None
        best_gap = 1e9
        for pool in pools:
            for s in pool:
                if s["t0"] - margin_s <= t <= s["t1"] + margin_s:
                    gap = abs(t - (s["t0"] + s["t1"]) / 2.0)
                    if gap < best_gap:
                        best, best_gap = s, gap
        if best is None:
            unassigned += 1
            if unassigned_out is not None:
                unassigned_out.append((t, code))
        else:
            best["faulty"] = True
    return unassigned


def add_unassigned_steps(steps_by_limb: dict[str, list[dict[str, Any]]], faults: Iterable[tuple[float, str]]) -> int:
    """Adds one faulty step without a placement (``unassigned``, no stance) per fault that fell in no step; returns how many.

    A fault of a known limb joins that limb's pool, any other one the ``UNASSIGNED_POOL`` (counted in the totals only)."""
    n = 0
    for t, code in faults:
        key = code if code in dict(LIMBS) else UNASSIGNED_POOL
        steps_by_limb.setdefault(key, []).append(
            {"t0": t, "t1": t, "from_mm": None, "to_mm": None, "advance_mm": None, "depth_mm": None,
             "faulty": True, "replaced": 0, "unassigned": True})
        n += 1
    return n


def rate_pct(steps: int, faulty: int) -> Optional[float]:
    return round(100.0 * faulty / steps, 1) if steps > 0 else None


def summarize(steps_by_limb: dict[str, list[dict[str, Any]]]) -> dict[str, Optional[float]]:
    """Counts and the fault rate per limb and overall (column names of the run table)."""
    out: dict[str, Optional[float]] = {}
    for code, _label in LIMBS:
        st = steps_by_limb.get(code, [])
        n, f = len(st), sum(1 for s in st if s["faulty"])
        key = "Mellso" if code == "FOREPAW" else "Hatso"
        out[f"Lepesek_Db_{key}"] = float(n)
        out[f"Hibas_Lepes_Db_{key}"] = float(f)
        out[f"Hibaarany_pct_{key}"] = rate_pct(n, f)
        out[f"Lepeshez_Nem_Rendelt_Hiba_Db_{key}"] = float(sum(1 for s in st if s.get("unassigned")))
    pools = list(steps_by_limb.values())
    tot = sum(len(p) for p in pools)
    bad = sum(1 for p in pools for s in p if s["faulty"])
    orphan = sum(1 for p in pools for s in p if s.get("unassigned"))
    out["Lepeshez_Nem_Rendelt_Hiba_Db"] = float(orphan)
    scores = [s["score"] for pool in steps_by_limb.values() for s in pool if "score" in s]
    out["Lepes_Pont_Atlag"] = round(sum(scores) / len(scores), 2) if scores else None
    out["Lepes_Pont_Helyes_pct"] = round(100.0 * sum(1 for x in scores if x == 6) / len(scores), 1) if scores else None
    rules = [s["rule"] for p in pools for s in p if s.get("rule")]
    out["Lepes_Fok_Szabaly_pct"] = round(100.0 * sum(1 for r in rules if r == "fok") / len(rules), 1) if rules else None
    out["Lepesek_Db"] = float(tot)
    out["Hibas_Lepes_Db"] = float(bad)
    out["Hibaarany_pct"] = rate_pct(tot, bad)
    return out


def _mm(row: dict[str, Any], key: str) -> str:
    return "" if row.get(key) is None else f"{row[key]:.1f}"


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    """``egyed_<id>_lepesek.csv``: one row per step."""
    cols = ["Futas", "Vegtag", "Kezdet_mp", "Veg_mp", "Honnan_mm", "Hova_mm", "Elorehaladas_mm", "Melyseg_mm", "Hiba", "Pont", "Pont_neve", "Nulla_Ok", "Szabaly"]
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(cols)
        for r in rows:
            w.writerow([r["run"], r["limb"], f"{r['t0']:.3f}", f"{r['t1']:.3f}", _mm(r, "from_mm"), _mm(r, "to_mm"),
                        _mm(r, "advance_mm"), _mm(r, "depth_mm"),
                        "igen" if r["faulty"] else "nem", r.get("score", ""), SCORE_LABELS.get(r.get("score"), ""),
                        zero_reason(r) if r.get("score") == 0 else "", r.get("rule", "")])
