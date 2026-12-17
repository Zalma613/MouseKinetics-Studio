"""Validation of the automatic ladder detector against manual scoring.

The Review page is the manual scoring: a reviewer confirms (``ok``) or rejects (``no``) every event the detector found
and adds the ones it missed (``added``). Per recording that gives

* true positives  = confirmed events,
* false positives = rejected events,
* false negatives = events added by hand.

From those the report gives sensitivity, precision, F1, per session and per group, because a
detector that works well on one session's recordings (camera, light, set-up) can still under-count on another's.
Recordings reviewed in blind mode (animal and session hidden) are reported separately: only those are free of
expectation bias. A recording counts only when every one of its events has been decided.

There is deliberately no kappa: without true negatives (the steps or paw placements that were correct) the expected
agreement from the margins is close to 1 and kappa comes out near 0 or negative even for a very good detector.
Sensitivity and precision come with a Wilson 95 % confidence interval, because a 10 % sample gives small counts.
Besides the pooled (event-level) figures, the mean over recordings is given, so animals with many events do not dominate.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Optional

from ...core.animals import included
from ...core.project import Project
from . import validation_sample
from .review import load_decisions, load_events, subjects

TARGET_SHARE = 0.10  # at least this share of the recordings of a session should be scored by hand


def _ratio(a: float, b: float) -> Optional[float]:
    return round(a / b, 4) if b else None


def wilson(k: int, n: int, z: float = 1.96) -> Optional[list[float]]:
    """Wilson score interval for a proportion k / n; ``None`` when n is 0."""
    if n <= 0:
        return None
    ph = k / n
    den = 1 + z * z / n
    centre = (ph + z * z / (2 * n)) / den
    half = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / den
    return [round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4)]


def _macro(rows: list[dict[str, Any]], num: str, other: str) -> Optional[float]:
    """Mean over recordings of num / (num + other); recordings with nothing to compare are skipped."""
    vals = [r[num] / (r[num] + r[other]) for r in rows if r[num] + r[other] > 0]
    return round(sum(vals) / len(vals), 4) if vals else None


def _metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    tp = sum(r["tp"] for r in rows)
    fp = sum(r["fp"] for r in rows)
    fn = sum(r["fn"] for r in rows)
    return {
        "recordings": len(rows), "tp": tp, "fp": fp, "fn": fn,
        "auto_events": tp + fp, "manual_events": tp + fn,
        "sensitivity": _ratio(tp, tp + fn), "sensitivity_ci": wilson(tp, tp + fn),
        "precision": _ratio(tp, tp + fp), "precision_ci": wilson(tp, tp + fp),
        "f1": _ratio(2 * tp, 2 * tp + fp + fn),
        # mean over recordings (each recording counts once)
        "sensitivity_macro": _macro(rows, "tp", "fn"), "precision_macro": _macro(rows, "tp", "fp"),
        # manual / automatic: below 1 the detector over-counts, above 1 it under-counts
        "count_ratio": _ratio(tp + fn, tp + fp),
    }


def _report(scored: list[dict[str, Any]], totals: dict[str, int]) -> dict[str, Any]:
    def bucket(rows: list[dict[str, Any]]) -> dict[str, Any]:
        return {"all": _metrics(rows), "blind": _metrics([r for r in rows if r["blind"]])}

    sessions = sorted({r["session"] for r in scored} | set(totals))
    groups = sorted({r["group"] for r in scored})
    by_session = []
    for ss in sessions:
        rows = [r for r in scored if r["session"] == ss]
        n_total = totals.get(ss, 0)
        share = _ratio(len(rows), n_total)
        by_session.append({"session": ss, "recordings_total": n_total, "scored_share": share,
                           "enough": bool(share is not None and share >= TARGET_SHARE), **bucket(rows)})
    by_group = [{"group": g, **bucket([r for r in scored if r["group"] == g])} for g in groups]
    by_cell = [{"session": ss, "group": g, **bucket([r for r in scored if r["session"] == ss and r["group"] == g])}
               for ss in sessions for g in groups if any(r["session"] == ss and r["group"] == g for r in scored)]
    return {"scored_recordings": len(scored), "blind_recordings": sum(1 for r in scored if r["blind"]),
            "overall": bucket(scored), "by_session": by_session, "by_group": by_group, "by_session_group": by_cell}


def compute(p: Project, test: str = "letra") -> dict[str, Any]:
    """Two separate reports: the random validation sample (scored blind, the one to trust) and the other reviewing."""
    _, arows = p.animals()
    group_of = {str(r.get("Egyed_ID", "")).strip().upper(): (r.get("Csoport") or "").strip() or "Egyéb"
                for r in included(arows)}
    sample = validation_sample.load(p)
    sample_folders = {Path(i["folder"]) for i in (sample or {}).get("items", [])}
    totals: dict[str, int] = {}
    scored: list[dict[str, Any]] = []
    for s in subjects(p):
        if s["test"] != test or s["kind"] != "letra":
            continue
        totals[s["session"]] = totals.get(s["session"], 0) + 1
        if Path(s["folder"]) in sample_folders:
            continue  # a sampled recording is judged only by its blind scoring
        dec = load_decisions(Path(s["folder"]))
        if s["open"] or not (s["found"] or s["added"]):
            continue  # not finished, or nothing to compare
        ev = load_events(Path(s["folder"]))
        ids = {e["id"] for e in ev["events"]}
        tp = sum(1 for i in ids if dec["decisions"].get(i) == "ok")
        fp = sum(1 for i in ids if dec["decisions"].get(i) == "no")
        scored.append({
            "animal": s["animal"], "session": s["session"], "group": group_of.get(str(s["animal"]).upper(), "Egyéb"),
            "blind": bool(dec.get("blind")), "tp": tp, "fp": fp, "fn": len(dec["added"]),
        })
    out = {"test": test, "target_share": TARGET_SHARE, **_report(scored, totals), "sample": None}
    if sample:
        rows, _drawn = validation_sample.scored_rows(p)
        out["sample"] = {"seed": sample.get("seed"), "share": sample.get("share"), "drawn": len(sample["items"]),
                         "window_s": validation_sample.WINDOW_S, **_report(rows, totals),
                         # scored_share above is the share of ALL recordings of a session that were scored blind
                         "unscored": len(sample["items"]) - len(rows)}
    return out


def to_csv(report: dict[str, Any]) -> str:
    cols = ["Session", "Group", "Scope", "Recordings", "TP", "FP", "FN", "Sensitivity", "Sens_CI_low", "Sens_CI_high",
            "Precision", "Prec_CI_low", "Prec_CI_high", "F1", "Sens_macro", "Prec_macro", "Count_ratio"]
    lines = [";".join(cols)]

    def add(ss: str, g: str, scope: str, m: dict[str, Any]) -> None:
        if not m["recordings"]:
            return
        sc, pc = m["sensitivity_ci"] or ["", ""], m["precision_ci"] or ["", ""]
        vals = [ss, g, scope, m["recordings"], m["tp"], m["fp"], m["fn"], m["sensitivity"], sc[0], sc[1],
                m["precision"], pc[0], pc[1], m["f1"], m["sensitivity_macro"], m["precision_macro"], m["count_ratio"]]
        lines.append(";".join("" if v is None else str(v) for v in vals))

    for r in report["by_session"]:
        for scope in ("all", "blind"):
            add(r["session"], "*", scope, r[scope])
    for r in report["by_group"]:
        for scope in ("all", "blind"):
            add("*", r["group"], scope, r[scope])
    for r in report["by_session_group"]:
        for scope in ("all", "blind"):
            add(r["session"], r["group"], scope, r[scope])
    return "\n".join(lines) + "\n"
