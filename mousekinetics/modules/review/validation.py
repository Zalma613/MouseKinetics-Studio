"""Validation of the automatic ladder detector against manual scoring.

The Review page is the manual scoring: a reviewer confirms (``ok``) or rejects (``no``) every event the detector found
and adds the ones it missed (``added``). Per recording that gives

* true positives  = confirmed events,
* false positives = rejected events,
* false negatives = events added by hand.

From those the report gives sensitivity, precision, F1 and Cohen's kappa, per session and per group, because a
detector that works well on one session's recordings (camera, light, set-up) can still under-count on another's.
Recordings reviewed in blind mode (animal and session hidden) are reported separately: only those are free of
expectation bias. A recording counts only when every one of its events has been decided.

Kappa here is computed over the detected plus the added events only (there is no list of "non-events"), so it is a
conservative figure: it is lowest when the detector misses a lot. Sensitivity and precision are the main numbers.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from ...core.animals import included
from ...core.project import Project
from .agreement import cohen_kappa, kappa_label
from .review import load_decisions, load_events, subjects

TARGET_SHARE = 0.10  # at least this share of the recordings of a session should be scored by hand


def _ratio(a: float, b: float) -> Optional[float]:
    return round(a / b, 4) if b else None


def _metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    tp = sum(r["tp"] for r in rows)
    fp = sum(r["fp"] for r in rows)
    fn = sum(r["fn"] for r in rows)
    pairs: list[tuple[str, str]] = []
    for r in rows:
        pairs += [("ok", "ok")] * r["tp"] + [("ok", "no")] * r["fp"] + [("no", "ok")] * r["fn"]
    kap = cohen_kappa(pairs)
    sens = _ratio(tp, tp + fn)
    prec = _ratio(tp, tp + fp)
    f1 = _ratio(2 * tp, 2 * tp + fp + fn)
    return {
        "recordings": len(rows), "tp": tp, "fp": fp, "fn": fn,
        "auto_events": tp + fp, "manual_events": tp + fn,
        "sensitivity": sens, "precision": prec, "f1": f1,
        "kappa": kap["kappa"], "kappa_label": kappa_label(kap["kappa"]),
        # manual / automatic: below 1 the detector over-counts, above 1 it under-counts
        "count_ratio": _ratio(tp + fn, tp + fp),
    }


def compute(p: Project, test: str = "letra") -> dict[str, Any]:
    _, arows = p.animals()
    group_of = {str(r.get("Egyed_ID", "")).strip().upper(): (r.get("Csoport") or "").strip() or "Egyéb"
                for r in included(arows)}
    totals: dict[str, int] = {}
    scored: list[dict[str, Any]] = []
    for s in subjects(p):
        if s["test"] != test or s["kind"] != "letra":
            continue
        totals[s["session"]] = totals.get(s["session"], 0) + 1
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
    return {"test": test, "target_share": TARGET_SHARE, "scored_recordings": len(scored),
            "blind_recordings": sum(1 for r in scored if r["blind"]),
            "overall": bucket(scored), "by_session": by_session, "by_group": by_group, "by_session_group": by_cell}


def to_csv(report: dict[str, Any]) -> str:
    cols = ["Session", "Group", "Scope", "Recordings", "TP", "FP", "FN", "Sensitivity", "Precision", "F1", "Kappa", "Count_ratio"]
    lines = [";".join(cols)]

    def add(ss: str, g: str, scope: str, m: dict[str, Any]) -> None:
        if not m["recordings"]:
            return
        vals = [ss, g, scope, m["recordings"], m["tp"], m["fp"], m["fn"], m["sensitivity"], m["precision"], m["f1"],
                m["kappa"], m["count_ratio"]]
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
