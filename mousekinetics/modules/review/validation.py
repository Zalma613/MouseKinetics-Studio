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

import re
import datetime as dt
import json
import math
from pathlib import Path
from typing import Any, Optional

from ...core import audit
from ...core.animals import included
from ...core.fsutil import atomic_write_text
from ...core.project import Project
from . import validation_sample
from . import validation_stats as vs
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


def _references(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The detector judged against each possible reference, so the effect of the choice is visible.

    ``intersection`` (only the marks both scorers made) leaves only the clear faults: sensitivity looks too good and
    precision too low. ``union`` (every mark of either scorer) does the opposite. They bound the true values; the
    ``adjudicated`` reference (a third person decides the disagreements) is the one to quote when it exists."""
    two = [r for r in rows if r.get("two")]

    def rep(key: str) -> Optional[dict[str, Any]]:
        sel = [{**r, **{k: r["by_variant"][key][k] for k in ("tp", "fp", "fn")}} for r in two if key in r.get("by_variant", {})]
        return _metrics(sel) if sel else None

    inter, union, adj = rep("intersection"), rep("union"), rep("adjudicated")
    out: dict[str, Any] = {"two_scorer_recordings": len(two), "intersection": inter, "union": union, "adjudicated": adj,
                           "adjudicated_recordings": (adj or {}).get("recordings", 0),
                           "needs_adjudication": sum(1 for r in two if "adjudicated" not in r.get("by_variant", {}))}
    if inter and union:
        lo = union["sensitivity"]
        hi = inter["sensitivity"]
        plo = inter["precision"]
        phi = union["precision"]
        out["bounds"] = {"sensitivity": [lo, hi], "precision": [plo, phi]}
    return out


def _by_scorer(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Precision / recall of the detector against each scorer's own marks (every recording that scorer finished)."""
    names = sorted({n for r in rows for n in r.get("by_scorer", {})})
    return [{"scorer": n, **_metrics([{**r, **{k: r["by_scorer"][n][k] for k in ("tp", "fp", "fn")}} for r in rows if n in r.get("by_scorer", {})])}
            for n in names]


def thresholds_in_use() -> dict[str, Any]:
    """The step and event-merging limits the analysis ran with. All of them are estimates until they are tuned on the blind
    validation sample (the report says so); the values come from the code, so a later tuning shows up here by itself."""
    from . import steps  # noqa: PLC0415

    out: dict[str, Any] = {"MIN_ADVANCE_MM": steps.MIN_ADVANCE_MM, "DEEP_SLIP_MM": steps.DEEP_SLIP_MM,
                           "BODY_DROP_MM": steps.BODY_DROP_MM, "RUNG_TOL_FRAC": steps.RUNG_TOL_FRAC}
    try:  # the engine's two event-merging limits are read from its source, not imported (the engine needs its own libraries)
        text = (Path(__file__).resolve().parents[2] / "engine" / "MouseTracker.py").read_text(encoding="utf-8")
        for key in ("SAME_LIMB_MERGE_S", "SAME_DIP_DX_REF_PX"):
            m = re.search(rf"^{key}\s*=\s*([0-9.]+)", text, re.M)
            if m:
                out[key] = float(m.group(1))
    except OSError:
        pass
    out["tuned_on_validation_sample"] = False
    return out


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
        ladder_items = [i for i in sample["items"] if i.get("kind", "letra") == "letra"]
        out["sample"] = {"seed": sample.get("seed"), "share": sample.get("share"), "drawn": len(sample["items"]),
                         "window_s": validation_sample.WINDOW_S, **_report(rows, totals),
                         # scored_share above is the share of ALL recordings of a session that were scored blind
                         "unscored": len(ladder_items) - len(rows),
                         "by_category": vs.by_category(rows), "scorers": _scorer_agreement(sample),
                         "by_scorer": _by_scorer(rows), "references": _references(rows),
                         "detector_icc": vs.icc21([r.get("n_auto", r["tp"] + r["fp"]) for r in rows], [r.get("n_ref", r["tp"] + r["fn"]) for r in rows]),
                         "reference": {"two_scorers": sum(1 for r in rows if r.get("two")),
                                       "one_scorer": sum(1 for r in rows if not r.get("two"))},
                         "hotpad": _hotpad_agreement(sample),
                         "ai": _ai_scorer(sample),
                         "thresholds": thresholds_in_use(),
                         "engine": audit.engine_version(), "studio": audit.studio_version()}
    return out


REPORT_FILE = Path("statisztika") / "validacio_riport.json"


def snapshot(p: Project, who: str = "") -> dict[str, Any]:
    """Freeze the current report next to the statistics, with the engine and program version, and log it.

    The file is what a methods section can cite: it names the engine that was validated, so a later engine version is
    visibly not the one the figures belong to.
    """
    rep = compute(p)
    smp = rep.get("sample") or {}
    data = {"saved": dt.datetime.now().isoformat(timespec="seconds"), "engine": audit.engine_version(),
            "studio": audit.studio_version(), "report": rep}
    (p.folder / REPORT_FILE).parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(p.folder / REPORT_FILE, json.dumps(data, ensure_ascii=False, indent=2))
    o = (smp.get("overall") or {}).get("all") or {}
    audit.log(p.folder, "validacio_riport", {"recordings": smp.get("scored_recordings", 0), "precision": o.get("precision"),
                                             "recall": o.get("sensitivity"), "f1": o.get("f1"),
                                             "scorer_f1": (smp.get("scorers") or {}).get("f1")}, who=who)
    return data


def _ai_scorer(sample: dict[str, Any]) -> Optional[dict[str, Any]]:
    """How well the AI scorer's marks match the human reference (the AI is never part of that reference)."""
    from . import validation_ai  # noqa: PLC0415

    rows = []
    model = ""
    sampling = ""
    truncated = 0
    for it in sample["items"]:
        if it.get("kind", "letra") != "letra":
            continue
        rec = validation_ai.load(Path(it["folder"]))
        ref, _info = validation_sample.reference_marks(Path(it["folder"]))
        if rec is None or ref is None:
            continue
        if rec.get("truncated"):
            truncated += 1  # only part of the video was watched: not comparable with the whole-video human reference
            continue
        model = rec.get("model", model)
        sampling = rec.get("sampling", sampling)
        rows.append(vs.counts(rec["marks"], ref, validation_sample.WINDOW_S))
    if not rows:
        return {"recordings": 0, "truncated": truncated, "sampling": sampling} if truncated else None
    m = _metrics(rows)
    return {"recordings": len(rows), "model": model, "sampling": sampling, "truncated": truncated, "precision": m["precision"], "recall": m["sensitivity"], "f1": m["f1"],
            "tp": m["tp"], "fp": m["fp"], "fn": m["fn"], "precision_ci": m["precision_ci"], "sensitivity_ci": m["sensitivity_ci"]}


def _scorer_agreement(sample: dict[str, Any]) -> dict[str, Any]:
    """Agreement of the two blind scorers: events both marked (Dice), fault type (kappa), counts per recording (ICC)."""
    tp = only_a = only_b = 0
    labels: list[tuple[str, str]] = []
    ca: list[float] = []
    cb: list[float] = []
    for it in sample["items"]:
        if it.get("kind", "letra") != "letra":
            continue
        done = validation_sample.completed(Path(it["folder"]))
        if len(done) < 2:
            continue
        a, b = (done[n]["marks"] for n in list(done)[:2])
        cons = vs.consensus(a, b, validation_sample.WINDOW_S)
        tp += len(cons["marks"])
        only_a += cons["only_a"]
        only_b += cons["only_b"]
        labels += cons["labels"]
        ca.append(len(a))
        cb.append(len(b))
    return {"recordings": len(ca), "matched": tp, "only_first": only_a, "only_second": only_b,
            "f1": vs.dice(tp, only_a, only_b), "type_kappa": vs.cohen_kappa(labels), "count_icc": vs.icc21(ca, cb)}


def _hotpad_agreement(sample: dict[str, Any]) -> dict[str, Any]:
    """Engine latency against the hand-timed one (mean of the scorers who entered one), as a Bland-Altman summary."""
    eng: list[float] = []
    man: list[float] = []
    rows = []
    for it in sample["items"]:
        if it.get("kind") != "hotpad":
            continue
        lats = [v["latency_s"] for v in validation_sample.completed(Path(it["folder"])).values() if v.get("latency_s") is not None]
        hs = load_events(Path(it["folder"])).get("hotpad_summary") or {}
        a = hs.get("animal_time_s")
        if not lats or a is None:
            continue
        m = sum(lats) / len(lats)
        eng.append(float(a))
        man.append(m)
        rows.append({"animal": it["animal"], "session": it["session"], "group": it["group"], "engine_s": round(float(a), 2),
                     "manual_s": round(m, 2)})
    return {"drawn": sum(1 for i in sample["items"] if i.get("kind") == "hotpad"), "rows": rows,
            "bland_altman": vs.bland_altman(eng, man)}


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
