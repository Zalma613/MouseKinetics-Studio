"""Local (offline) classifier for ladder events, trained on the person's own confirmed / rejected decisions.

Every reviewed ladder event is a labelled example (confirmed = real foot fault, rejected = not). The features come from
the body-position (pose) track around the event, so no video leaves the machine and no extra package is needed (a small
ridge logistic regression in numpy):

- deepest paw depth within ±0.3 s and ±0.1 s of the event, relative to the default threshold of its unit (mm or px);
- mean and lowest paw confidence around the event, and the share of frames with a missing paw;
- the event type (fore paw / hind paw / nose / other) and where in the run it happens.

The model is only switched on once there are enough decisions of both kinds (``MIN_EACH``) and a 5-fold
cross-validation says its *confident* answers (probability ≥ ``HI`` or ≤ ``LO``) are right at least ``MIN_ACC`` of the
time. It then decides the clear open events; the unclear ones go to the AI vision check, the rest to the person.
It is a suggestion like the vision check and never overwrites a decision. Stored in ``atnezes_helyi_modell.json``.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any, Optional

import numpy as np

from ...core.fsutil import atomic_write_text
from ...core.project import Project
from . import kinematics, pose, review, thresholds
from .event_confidence import PAWS

MODEL_FILE = "atnezes_helyi_modell.json"
MIN_EACH = 20
HI, LO = 0.9, 0.1
MIN_ACC = 0.9
RIDGE = 1.0
NAMES = ["depth_ratio", "depth_ratio_near", "conf_mean", "conf_min", "missing_share", "fore", "hind", "nose", "run_pos"]


def _paw_stats(frames: list[list[Any]], t: float, half: float) -> tuple[float, float, float]:
    vals: list[float] = []
    missing = 0
    n = 0
    for f in frames:
        if abs(float(f[0]) - t) > half:
            continue
        for k in PAWS:
            if 3 + 3 * k >= len(f):
                continue
            n += 1
            c = f[3 + 3 * k]
            if f[1 + 3 * k] is None or c is None:
                missing += 1
                vals.append(0.0)
            else:
                vals.append(1.0 if float(c) < 0 else min(1.0, float(c)))
    if not vals:
        return 0.0, 0.0, 1.0
    return float(np.mean(vals)), float(np.min(vals)), missing / max(1, n)


def features(folder: Path) -> dict[str, list[float]]:
    """{event id: feature vector} of a ladder result folder; empty without a pose track."""
    ev = review.load_events(folder)
    if ev["kind"] == "hotpad":
        return {}
    pdata = pose.read_pose(folder)
    if not pdata or not pdata.get("frames"):
        return {}
    frames = pdata["frames"]
    unit, track = kinematics.depth_track(folder, pdata, pose.calibration(folder))
    ref = float(kinematics.DEFAULT_DEPTH[unit][0]) or 1.0
    types = review.load_decisions(folder).get("types") or {}
    runs = ev["runs"]
    out: dict[str, list[float]] = {}
    for e in ev["events"]:
        t = float(e["t"])
        code = str(types.get(e["id"]) or e.get("code") or "").upper()
        wide = [d for tt, d in track if d is not None and abs(tt - t) <= 0.3]
        near = [d for tt, d in track if d is not None and abs(tt - t) <= 0.1]
        mean_c, min_c, miss = _paw_stats(frames, t, 0.15)
        run = next((r for r in runs if r["run"] == e["run"]), None)
        pos = 0.5
        if run and run["end"] > run["start"]:
            pos = min(1.0, max(0.0, (t - run["start"]) / (run["end"] - run["start"])))
        out[e["id"]] = [
            (max(wide) if wide else 0.0) / ref, (max(near) if near else 0.0) / ref, mean_c, min_c, miss,
            1.0 if code == "FOREPAW" else 0.0, 1.0 if code == "HINDPAW" else 0.0, 1.0 if code == "NOSE" else 0.0, pos,
        ]
    return out


def _fit(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, float, np.ndarray, np.ndarray]:
    mu, sd = x.mean(axis=0), x.std(axis=0)
    sd[sd < 1e-9] = 1.0
    z = (x - mu) / sd
    a = np.hstack([z, np.ones((len(z), 1))])
    w = np.zeros(a.shape[1])
    n1, n0 = max(1, int(y.sum())), max(1, int(len(y) - y.sum()))
    cw = np.where(y == 1, len(y) / (2.0 * n1), len(y) / (2.0 * n0))  # class-balanced
    reg = np.eye(len(w)) * RIDGE
    reg[-1, -1] = 0.0
    for _ in range(50):
        p = 1.0 / (1.0 + np.exp(-np.clip(a @ w, -30, 30)))
        g = a.T @ (cw * (p - y)) + reg @ w
        h = (a * (cw * p * (1 - p))[:, None]).T @ a + reg + np.eye(len(w)) * 1e-6
        step = np.linalg.solve(h, g)
        w -= step
        if float(np.abs(step).max()) < 1e-6:
            break
    return w[:-1], float(w[-1]), mu, sd


def _proba(x: np.ndarray, w: np.ndarray, b: float, mu: np.ndarray, sd: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(((x - mu) / sd) @ w + b, -30, 30)))


def training_set(p: Project) -> tuple[np.ndarray, np.ndarray]:
    xs: list[list[float]] = []
    ys: list[int] = []
    for f in thresholds._tuning_subjects(p)[0]:  # never the validation sample
        dec = review.load_decisions(f)["decisions"]
        if not dec:
            continue
        feats = features(f)
        for eid, d in dec.items():
            if eid in feats and d in ("ok", "no"):
                xs.append(feats[eid])
                ys.append(1 if d == "ok" else 0)
    return np.array(xs, dtype=float).reshape(-1, len(NAMES)), np.array(ys, dtype=float)


def cross_validate(x: np.ndarray, y: np.ndarray, folds: int = 5) -> dict[str, float]:
    """Accuracy and coverage of the confident answers, over stratified folds."""
    idx_pos, idx_neg = np.where(y == 1)[0], np.where(y == 0)[0]
    rng = np.random.default_rng(0)
    rng.shuffle(idx_pos)
    rng.shuffle(idx_neg)
    fold = np.zeros(len(y), dtype=int)
    fold[idx_pos] = np.arange(len(idx_pos)) % folds
    fold[idx_neg] = np.arange(len(idx_neg)) % folds
    p = np.zeros(len(y))
    for k in range(folds):
        tr, te = fold != k, fold == k
        w, b, mu, sd = _fit(x[tr], y[tr])
        p[te] = _proba(x[te], w, b, mu, sd)
    sure = (p >= HI) | (p <= LO)
    right = ((p >= 0.5) == (y == 1)) & sure
    return {"accuracy_all": round(float(((p >= 0.5) == (y == 1)).mean()), 3),
            "coverage": round(float(sure.mean()), 3),
            "accuracy_sure": round(float(right.sum() / sure.sum()), 3) if sure.any() else 0.0}


def load(p: Project) -> Optional[dict[str, Any]]:
    try:
        d = json.loads((p.folder / MODEL_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and "w" in d else None


def status(p: Project) -> dict[str, Any]:
    x, y = training_set(p)
    pos, neg = int(y.sum()), int(len(y) - y.sum())
    m = load(p)
    return {"real": pos, "rejected": neg, "min_each": MIN_EACH, "need_real": max(0, MIN_EACH - pos),
            "need_rejected": max(0, MIN_EACH - neg), "model": ({k: m[k] for k in ("trained", "n", "cv", "active")} if m else None)}


def train(p: Project) -> dict[str, Any]:
    x, y = training_set(p)
    pos, neg = int(y.sum()), int(len(y) - y.sum())
    if pos < MIN_EACH or neg < MIN_EACH:
        raise ValueError(
            f"Még kevés a döntés a tanításhoz: kell még {max(0, MIN_EACH - pos)} valódi és {max(0, MIN_EACH - neg)} elvetett "
            f"esemény (testhelyzet-számítással). Most: {pos} valódi, {neg} elvetett."
        )
    cv = cross_validate(x, y)
    w, b, mu, sd = _fit(x, y)
    active = cv["accuracy_sure"] >= MIN_ACC and cv["coverage"] > 0
    data = {"w": w.tolist(), "b": b, "mu": mu.tolist(), "sd": sd.tolist(), "names": NAMES, "n": len(y), "cv": cv,
            "active": bool(active), "trained": dt.datetime.now().isoformat(timespec="seconds")}
    atomic_write_text(p.folder / MODEL_FILE, json.dumps(data, ensure_ascii=False, indent=2))
    return {**status(p), "active": bool(active)}


def predict(p: Project, folder: Path) -> dict[str, dict[str, Any]]:
    """{event id: {"verdict": ok|no|unsure, "confidence": 0..1}} from the active model; {} when there is none."""
    m = load(p)
    if not m or not m.get("active"):
        return {}
    feats = features(folder)
    if not feats:
        return {}
    ids = list(feats)
    pr = _proba(np.array([feats[i] for i in ids]), np.array(m["w"]), float(m["b"]), np.array(m["mu"]), np.array(m["sd"]))
    out: dict[str, dict[str, Any]] = {}
    for i, v in zip(ids, pr, strict=True):
        verdict = "ok" if v >= HI else "no" if v <= LO else "unsure"
        out[i] = {"verdict": verdict, "confidence": round(float(max(v, 1 - v)), 2), "seen": "", "note": "Helyi modell a korábbi döntéseid alapján.", "model": "helyi"}
    return out
