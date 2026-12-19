"""The arithmetic of the validation report: event matching, per-category precision / recall, agreement between two
blind scorers (kappa on the fault type, Dice, ICC(2,1) on counts) and the Bland-Altman comparison of two latencies.

Everything here works on plain lists of ``{"t": seconds, "code": "FOREPAW"}`` marks, so it can be tested without a
project on disk.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Optional

GENERIC = {"PAW", "KÉZI"}  # a mark that names a paw fault but no limb
PAW_CODES = {"PAW", "FOREPAW", "HINDPAW"}


def compatible(a: str, b: str) -> bool:
    """Same code, or a generic mark against any paw fault. Two different limbs never match."""
    a, b = a.upper(), b.upper()
    if a == b:
        return True
    return (a in GENERIC and b in PAW_CODES) or (b in GENERIC and a in PAW_CODES)


def any_code(_a: str, _b: str) -> bool:
    return True


def category(code: str) -> str:
    """The reporting category of a code: manual marks count as the generic paw fault."""
    c = str(code or "").upper()
    return "PAW" if c in GENERIC or not c else c


def _pair_category(a: str, b: str) -> str:
    ca, cb = category(a), category(b)
    return cb if ca == "PAW" else ca


def match(a: list[dict[str, Any]], b: list[dict[str, Any]], window: float,
          fits: Callable[[str, str], bool] = compatible) -> list[tuple[int, int]]:
    """One-to-one pairs (index in a, index in b) within ``window`` seconds that fit by code.

    Optimal assignment (most pairs first, then the smallest total time difference) with scipy; without it, greedy
    matching with the closest pairs first.
    """
    cand = [(abs(float(x["t"]) - float(y["t"])), i, j) for i, x in enumerate(a) for j, y in enumerate(b)
            if abs(float(x["t"]) - float(y["t"])) <= window and fits(str(x.get("code", "")), str(y.get("code", "")))]
    if not cand:
        return []
    try:
        import numpy as np  # noqa: PLC0415
        from scipy.optimize import linear_sum_assignment  # noqa: PLC0415
    except ImportError:
        used_a: set[int] = set()
        used_b: set[int] = set()
        out = []
        for _, i, j in sorted(cand):
            if i not in used_a and j not in used_b:
                used_a.add(i)
                used_b.add(j)
                out.append((i, j))
        return sorted(out)
    big = 1e6
    cost = np.full((len(a), len(b)), big)
    for d, i, j in cand:
        cost[i, j] = d
    rows, cols = linear_sum_assignment(cost)
    return sorted((int(i), int(j)) for i, j in zip(rows, cols, strict=True) if cost[i, j] < big)


def _prf(tp: int, fp: int, fn: int) -> dict[str, Any]:
    def r(x: float) -> float:
        return round(x, 4)

    return {"tp": tp, "fp": fp, "fn": fn,
            "precision": r(tp / (tp + fp)) if tp + fp else None,
            "recall": r(tp / (tp + fn)) if tp + fn else None,
            "f1": r(2 * tp / (2 * tp + fp + fn)) if 2 * tp + fp + fn else None}


def counts(events: list[dict[str, Any]], marks: list[dict[str, Any]], window: float) -> dict[str, Any]:
    """Matched counts of one recording, in total and per category (the detector's event vs. the reference mark)."""
    pairs = match(events, marks, window)
    cats: dict[str, dict[str, int]] = {}

    def cell(c: str) -> dict[str, int]:
        return cats.setdefault(c, {"tp": 0, "fp": 0, "fn": 0})

    used_e = {i for i, _ in pairs}
    used_m = {j for _, j in pairs}
    for i, j in pairs:
        cell(_pair_category(str(events[i].get("code", "")), str(marks[j].get("code", ""))))["tp"] += 1
    for i, e in enumerate(events):
        if i not in used_e:
            cell(category(str(e.get("code", ""))))["fp"] += 1
    for j, m in enumerate(marks):
        if j not in used_m:
            cell(category(str(m.get("code", ""))))["fn"] += 1
    tp = len(pairs)
    return {"tp": tp, "fp": len(events) - tp, "fn": len(marks) - tp, "categories": cats}


def by_category(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pooled precision / recall / F1 per fault category over recordings (``rows`` carry ``categories``)."""
    pooled: dict[str, dict[str, int]] = {}
    for r in rows:
        for c, v in (r.get("categories") or {}).items():
            tot = pooled.setdefault(c, {"tp": 0, "fp": 0, "fn": 0})
            for k in tot:
                tot[k] += v[k]
    return [{"category": c, **_prf(v["tp"], v["fp"], v["fn"])} for c, v in sorted(pooled.items())]


def consensus(a: list[dict[str, Any]], b: list[dict[str, Any]], window: float) -> dict[str, Any]:
    """The marks both scorers made (matched by time only) and the ones only one of them made.

    A consensus mark sits at the mean time and keeps the limb when at least one scorer named it and the two do not
    contradict each other; two different limbs give the generic paw fault (and are counted as a type disagreement).
    """
    pairs = match(a, b, window, any_code)
    agreed = []
    labels: list[tuple[str, str]] = []
    for i, j in pairs:
        ca, cb = category(str(a[i].get("code", ""))), category(str(b[j].get("code", "")))
        labels.append((ca, cb))
        code = cb if ca == "PAW" else (ca if cb in ("PAW", ca) else "PAW")
        agreed.append({"t": round((float(a[i]["t"]) + float(b[j]["t"])) / 2, 3), "code": code,
                       "run": int(a[i].get("run") or b[j].get("run") or 0)})
    only_a = len(a) - len(pairs)
    only_b = len(b) - len(pairs)
    used_a = {i for i, _ in pairs}
    used_b = {j for _, j in pairs}
    # the marks only one scorer made, in time order and without saying whose they are (for a blind third scorer)
    unmatched = sorted(({"t": float(m["t"]), "code": str(m.get("code") or "PAW"), "run": int(m.get("run") or 0), "side": side}
                        for side, marks, used in (("a", a, used_a), ("b", b, used_b))
                        for k, m in enumerate(marks) if k not in used), key=lambda m: (m["t"], m["side"]))
    return {"marks": agreed, "labels": labels, "only_a": only_a, "only_b": only_b, "unmatched": unmatched}


def cohen_kappa(labels: list[tuple[str, str]]) -> dict[str, Any]:
    """Kappa of the fault type two scorers gave to the events both marked (undefined when the type never varies)."""
    n = len(labels)
    if n == 0:
        return {"n": 0, "observed": None, "kappa": None}
    cats = sorted({x for p in labels for x in p})
    po = sum(1 for x, y in labels if x == y) / n
    pe = sum((sum(1 for x, _ in labels if x == c) / n) * (sum(1 for _, y in labels if y == c) / n) for c in cats)
    k = None if pe >= 1.0 else (po - pe) / (1.0 - pe)
    return {"n": n, "observed": round(po, 4), "kappa": None if k is None else round(k, 4)}


def icc21(x: list[float], y: list[float]) -> dict[str, Any]:
    """ICC(2,1): two-way random effects, absolute agreement, single rater, for two raters over n subjects."""
    n = len(x)
    if n < 3 or n != len(y):
        return {"n": n, "icc": None}
    rows = [(float(a), float(b)) for a, b in zip(x, y, strict=True)]
    k = 2
    gm = sum(a + b for a, b in rows) / (n * k)
    mr = [(a + b) / 2 for a, b in rows]
    mc = [sum(a for a, _ in rows) / n, sum(b for _, b in rows) / n]
    msr = k * sum((m - gm) ** 2 for m in mr) / (n - 1)
    msc = n * sum((m - gm) ** 2 for m in mc) / (k - 1)
    sse = sum((a - mr[i] - mc[0] + gm) ** 2 + (b - mr[i] - mc[1] + gm) ** 2 for i, (a, b) in enumerate(rows))
    mse = sse / ((n - 1) * (k - 1))
    den = msr + (k - 1) * mse + k * (msc - mse) / n
    if den <= 0:
        return {"n": n, "icc": None}
    return {"n": n, "icc": round((msr - mse) / den, 4)}


def bland_altman(measured: list[float], reference: list[float]) -> dict[str, Any]:
    """Mean difference (measured − reference) and the 95 % limits of agreement."""
    n = len(measured)
    if n == 0 or n != len(reference):
        return {"n": n, "bias": None}
    d = [float(m) - float(r) for m, r in zip(measured, reference, strict=True)]
    bias = sum(d) / n
    sd = math.sqrt(sum((v - bias) ** 2 for v in d) / (n - 1)) if n > 1 else None
    out: dict[str, Any] = {"n": n, "bias": round(bias, 3), "sd": None if sd is None else round(sd, 3),
                           "mean_abs": round(sum(abs(v) for v in d) / n, 3)}
    out["loa_low"] = None if sd is None else round(bias - 1.96 * sd, 3)
    out["loa_high"] = None if sd is None else round(bias + 1.96 * sd, 3)
    return out


def dice(tp: int, only_a: int, only_b: int) -> Optional[float]:
    tot = 2 * tp + only_a + only_b
    return round(2 * tp / tot, 4) if tot else None
