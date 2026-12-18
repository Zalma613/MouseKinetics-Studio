"""Paw-depth threshold suggested from the review's own decisions.

The body-position (pose) analysis marks a suspect paw dip when a paw goes deeper than a threshold below the rung line
(5 mm, or 12 px without calibration). Every reviewed ladder event is a labelled example: a confirmed or hand-added
foot fault is a real one, a rejected event is not. For each of them the deepest measured paw depth within
±``WINDOW_S`` of the event is taken from the pose data; the suggested threshold is the one that separates the two
groups best (largest sensitivity + specificity − 1, Youden's J). The person decides whether to use it; the choice is
kept in ``atnezes_kuszob.json`` of the project and read by ``kinematics.depth_thresholds``.

The threshold is tuned only on the **tuning part** of the recordings: the validation sample (see ``validation_sample``)
is left out, so the validation figures stay an honest check. The tuning part is cross-validated by animal (every fold
holds out whole animals, so one animal's recordings never help to judge its own threshold), and next to the suggestion
the precision and recall measured on the validation sample are shown, with the number of recordings behind each figure.
The threshold, where it came from and these figures go into ``atnezes_kuszob.json`` and the audit log.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any, Optional

from ...core.fsutil import atomic_write_text
from ...core.project import Project
from ..analysis.inventory import RESULTS_DIR
from . import kinematics, pose, review, validation_sample
from . import validation_stats as vs

WINDOW_S = 0.3
MIN_EACH = 5  # at least this many real and this many rejected events per unit
PAW_CODES = {"PAW", "FOREPAW", "HINDPAW", "SLIP", "DEEP", "KÉZI"}


def _subjects(p: Project) -> list[Path]:
    base = p.folder / RESULTS_DIR
    out = []
    if base.is_dir():
        for test_dir in sorted(x for x in base.iterdir() if x.is_dir()):
            for sess_dir in sorted(x for x in test_dir.iterdir() if x.is_dir()):
                out += sorted(x for x in sess_dir.iterdir() if x.is_dir() and x.name.startswith("Egyed_"))
    return out


def _peak(track: list[tuple[float, Optional[float]]], t: float) -> Optional[float]:
    vals = [d for tt, d in track if d is not None and abs(tt - t) <= WINDOW_S]
    return max(vals) if vals else None


def animal_of(folder: Path) -> str:
    """The animal of a result folder: the first part of ``<animal>_<trial>``."""
    return review.subject_stem(folder).split("_")[0].upper()


def _tuning_subjects(p: Project) -> tuple[list[Path], int]:
    """(result folders outside the validation sample, how many were left out)."""
    held = validation_sample.sample_folders(p)
    subs = _subjects(p)
    keep = [f for f in subs if f.as_posix() not in held]
    return keep, len(subs) - len(keep)


def collect(p: Project) -> dict[str, dict[str, Any]]:
    """{unit: {"pos": [...], "neg": [...], "points": [(animal, depth, 1/0)]}} from the tuning part only."""
    data: dict[str, dict[str, Any]] = {}
    for f in _tuning_subjects(p)[0]:
        ev = review.load_events(f)
        if ev["kind"] == "hotpad":
            continue
        dec = review.load_decisions(f)
        if not dec["decisions"] and not dec["added"]:
            continue
        pdata = pose.read_pose(f)
        if not pdata or not pdata.get("frames"):
            continue
        unit, track = kinematics.depth_track(f, pdata, pose.calibration(f))
        bucket = data.setdefault(unit, {"pos": [], "neg": [], "points": [], "recordings": set()})
        animal = animal_of(f)
        types = dec.get("types") or {}

        def put(label: int, pk: float, animal: str = animal, bucket: dict[str, Any] = bucket, f: Path = f) -> None:
            bucket["pos" if label else "neg"].append(pk)
            bucket["points"].append((animal, pk, label))
            bucket["recordings"].add(f.as_posix())

        for e in ev["events"]:
            d = dec["decisions"].get(e["id"])
            code = str(types.get(e["id"]) or e.get("code") or "").upper()
            if d not in ("ok", "no") or code not in PAW_CODES:
                continue
            pk = _peak(track, float(e["t"]))
            if pk is not None:
                put(1 if d == "ok" else 0, pk)
        for a in dec["added"]:
            if str(a.get("code") or "").upper() in PAW_CODES:
                pk = _peak(track, float(a["t"]))
                if pk is not None:
                    put(1, pk)
    return data


def rates(pos: list[float], neg: list[float], thr: float) -> tuple[float, float]:
    """(sensitivity, specificity) of 'depth >= thr' as the rule for a real fault."""
    sens = sum(1 for v in pos if v >= thr) / len(pos) if pos else 0.0
    spec = sum(1 for v in neg if v < thr) / len(neg) if neg else 0.0
    return sens, spec


def best_threshold(pos: list[float], neg: list[float]) -> Optional[float]:
    """The cut between two neighbouring observed depths with the largest Youden J (ties: the lower cut)."""
    vals = sorted(set(pos) | set(neg))
    if not pos or not neg or len(vals) < 2:
        return None
    cands = [(a + b) / 2.0 for a, b in zip(vals, vals[1:], strict=False)]
    best, best_j = None, -2.0
    for c in cands:
        se, sp = rates(pos, neg, c)
        j = se + sp - 1.0
        if j > best_j + 1e-12:
            best, best_j = c, j
    return best


def grouped_cv(points: list[tuple[str, float, int]], folds: int = 5, min_animals: int = 3) -> Optional[dict[str, Any]]:
    """Threshold chosen on some animals, judged on the held-out ones, over folds of whole animals.

    Returns the pooled held-out sensitivity, specificity and Youden's J, or ``None`` when there are too few animals
    (or one class is missing) for the folds to mean anything.
    """
    animals = sorted({a for a, _, _ in points})
    if len(animals) < min_animals:
        return None
    k = min(folds, len(animals))
    fold_of = {a: i % k for i, a in enumerate(animals)}
    tp = fn = tn = fp = 0
    used = 0
    for fold in range(k):
        train = [(v, y) for a, v, y in points if fold_of[a] != fold]
        test = [(v, y) for a, v, y in points if fold_of[a] == fold]
        thr = best_threshold([v for v, y in train if y], [v for v, y in train if not y])
        if thr is None or not test:
            continue
        used += 1
        for v, y in test:
            hit = v >= thr
            tp += hit and y == 1
            fn += (not hit) and y == 1
            fp += hit and y == 0
            tn += (not hit) and y == 0
    if used == 0 or tp + fn == 0 or tn + fp == 0:
        return None
    se, sp = tp / (tp + fn), tn / (tn + fp)
    return {"folds": used, "animals": len(animals), "sensitivity": round(se, 3), "specificity": round(sp, 3),
            "youden": round(se + sp - 1, 3)}


def validation_check(p: Project, thr_by_unit: dict[str, dict[str, float]]) -> dict[str, dict[str, Any]]:
    """Precision / recall on the validation sample of 'keep a detector event only if the paw dips to the threshold'.

    ``thr_by_unit`` maps the unit to named thresholds (``{"in_use": 5.0, "suggested": 4.2}``). Reference is the blind
    marks of the sample (the consensus of two scorers, else the one scorer's). Marks the detector never proposed count
    as missed at every threshold, so the recall cannot be flattered by the candidates alone.
    """
    held = validation_sample.load(p)
    out: dict[str, dict[str, Any]] = {}
    if not held:
        return out
    for it in held.get("items", []):
        if it.get("kind", "letra") != "letra":
            continue
        f = Path(it["folder"])
        ref, _info = validation_sample.reference_marks(f)
        pdata = pose.read_pose(f) if ref is not None else None
        if ref is None or not pdata or not pdata.get("frames"):
            continue
        unit, track = kinematics.depth_track(f, pdata, pose.calibration(f))
        ev = [e for e in review.load_events(f)["events"] if str(e.get("code") or "").upper() in PAW_CODES]
        pairs = dict(vs.match(ev, ref, validation_sample.WINDOW_S))
        peaks = [_peak(track, float(e["t"])) for e in ev]
        row = out.setdefault(unit, {"recordings": 0, "events": 0, "marks": 0, "_acc": {}})
        row["recordings"] += 1
        row["events"] += len(ev)
        row["marks"] += len(ref)
        for name, thr in (thr_by_unit.get(unit) or {}).items():
            acc = row["_acc"].setdefault(name, {"tp": 0, "fp": 0})
            for i, pk in enumerate(peaks):
                if pk is None or pk < thr:
                    continue
                acc["tp" if i in pairs else "fp"] += 1
    for row in out.values():
        res = {}
        for name, acc in row.pop("_acc").items():
            tp, fp = acc["tp"], acc["fp"]
            res[name] = {"precision": round(tp / (tp + fp), 3) if tp + fp else None,
                         "recall": round(tp / row["marks"], 3) if row["marks"] else None,
                         "kept": tp + fp}
        row["rates"] = res
    return out


def current(p: Project) -> dict[str, Any]:
    try:
        return json.loads((p.folder / kinematics.THRESHOLD_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def suggest(p: Project) -> dict[str, Any]:
    cur = current(p)
    tuning, left_out = _tuning_subjects(p)
    out: dict[str, Any] = {"units": {}, "current": cur, "min_each": MIN_EACH, "validation_left_out": left_out,
                           "tuning_recordings": len(tuning)}
    thr_by_unit: dict[str, dict[str, float]] = {}
    for unit, d in collect(p).items():
        pos, neg = d["pos"], d["neg"]
        in_use = float(cur.get(f"depth_{unit}") or kinematics.DEFAULT_DEPTH[unit][0])
        row: dict[str, Any] = {"real": len(pos), "rejected": len(neg), "in_use": in_use, "recordings": len(d["recordings"]),
                               "animals": len({a for a, _, _ in d["points"]}),
                               "default": kinematics.DEFAULT_DEPTH[unit][0]}
        se, sp = rates(pos, neg, in_use)
        row["in_use_rates"] = {"sensitivity": round(se, 3), "specificity": round(sp, 3)}
        thr_by_unit[unit] = {"in_use": in_use}
        if len(pos) >= MIN_EACH and len(neg) >= MIN_EACH:
            thr = best_threshold(pos, neg)
            if thr is not None:
                thr = round(thr, 1)
                se, sp = rates(pos, neg, thr)
                row["suggested"] = thr
                row["suggested_rates"] = {"sensitivity": round(se, 3), "specificity": round(sp, 3)}
                row["cv"] = grouped_cv(d["points"])
                thr_by_unit[unit]["suggested"] = thr
        out["units"][unit] = row
    for unit, v in validation_check(p, thr_by_unit).items():
        out["units"].setdefault(unit, {"real": 0, "rejected": 0, "in_use": float(cur.get(f"depth_{unit}") or kinematics.DEFAULT_DEPTH[unit][0]),
                                       "default": kinematics.DEFAULT_DEPTH[unit][0]})["validation"] = v
    return out


def provenance(sug: dict[str, Any], depth_mm: Optional[float], depth_px: Optional[float]) -> dict[str, Any]:
    """Where each applied value comes from: the suggestion (tuning part, with its figures) or typed in by hand."""
    out: dict[str, Any] = {}
    for unit, v in (("mm", depth_mm), ("px", depth_px)):
        if v is None:
            continue
        row = (sug.get("units") or {}).get(unit) or {}
        if row.get("suggested") is not None and abs(float(v) - float(row["suggested"])) < 1e-6:
            out[unit] = {"origin": "tuning", "tuning_recordings": row.get("recordings"), "animals": row.get("animals"),
                         "real": row.get("real"), "rejected": row.get("rejected"), "tuning_rates": row.get("suggested_rates"),
                         "cv": row.get("cv"), "validation": (row.get("validation") or {}).get("rates", {}).get("suggested"),
                         "validation_recordings": (row.get("validation") or {}).get("recordings", 0)}
        else:
            out[unit] = {"origin": "manual"}
    return out


def apply(p: Project, depth_mm: Optional[float], depth_px: Optional[float], who: str = "",
          source: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Set (a positive number) or clear (None) the project's thresholds."""
    data = current(p)
    for key, v in (("depth_mm", depth_mm), ("depth_px", depth_px)):
        if v is None:
            data.pop(key, None)
        elif not 0 < float(v) < 200:
            raise ValueError("a küszöb 0 és 200 közötti szám legyen")
        else:
            data[key] = round(float(v), 2)
    data["updated"] = dt.datetime.now().isoformat(timespec="seconds")
    if source is not None:  # where the value came from: tuning part only, cross-validation, validation figures
        data["source"] = source
    if who:
        data["who"] = who[:80]
    f = p.folder / kinematics.THRESHOLD_FILE
    if not any(k in data for k in ("depth_mm", "depth_px")):
        f.unlink(missing_ok=True)
        return {}
    atomic_write_text(f, json.dumps(data, ensure_ascii=False, indent=2))
    return data
