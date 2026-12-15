"""Marker places from a few measured distances.

Instead of typing every marker's (x, y) the user is asked, on the picture, for the distance (mm) between some pairs of
points: the markers and two reference points on the rung line (the start and the end of the ladder). From the picture the
program knows roughly where everything is; the measured distances fix the real places. The ladder frame is set by the
reference points: the start is (0, 0), the end is (x, 0), y grows downward like in the picture.

``suggest_pairs`` picks which pairs to ask (short ones, only as many as the layout needs to be rigid);
``solve_layout`` turns the answers into places (least squares, with the residuals so a mistyped number shows).
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

START = "S"
END = "E"


def _jacobian(pos: np.ndarray, pairs: list[tuple[int, int]]) -> np.ndarray:
    """Rigidity matrix: d(distance)/d(coordinates) for every pair, columns x0 y0 x1 y1 ..."""
    J = np.zeros((len(pairs), 2 * len(pos)))
    for k, (a, b) in enumerate(pairs):
        d = pos[a] - pos[b]
        n = float(np.hypot(*d)) or 1e-9
        u = d / n
        J[k, 2 * a: 2 * a + 2] = u
        J[k, 2 * b: 2 * b + 2] = -u
    return J


def suggest_pairs(points: dict[str, tuple[float, float]], known: tuple[str, str] | None = (START, END)) -> list[tuple[str, str]]:
    """The pairs to measure, shortest first, as few as keep the layout rigid (2n - 3 independent distances for n points).
    ``known`` is a pair whose distance is already given (the ladder length) and counts as one of them."""
    keys = list(points)
    pos = np.array([points[k] for k in keys], float)
    idx = {k: i for i, k in enumerate(keys)}
    cand = sorted(((float(np.hypot(*(pos[i] - pos[j]))), i, j) for i in range(len(keys)) for j in range(i + 1, len(keys))))
    chosen: list[tuple[int, int]] = []
    if known and known[0] in idx and known[1] in idx:
        chosen.append((idx[known[0]], idx[known[1]]))
    need = 2 * len(keys) - 3
    rank = int(np.linalg.matrix_rank(_jacobian(pos, chosen), tol=2e-2)) if chosen else 0
    for _, i, j in cand:
        if rank >= need:
            break
        if (i, j) in chosen:
            continue
        r = int(np.linalg.matrix_rank(_jacobian(pos, chosen + [(i, j)]), tol=2e-2))
        if r > rank:
            chosen.append((i, j))
            rank = r
    # a few more short pairs: every point gets at least three distances. With only the bare minimum a wrong number can
    # not be noticed (it still fits), and a layout can fit in two different ways
    deg = [0] * len(keys)
    for i, j in chosen:
        deg[i] += 1
        deg[j] += 1
    for _, i, j in cand:
        if min(deg) >= 3:
            break
        if (i, j) in chosen or (deg[i] >= 3 and deg[j] >= 3):
            continue
        chosen.append((i, j))
        deg[i] += 1
        deg[j] += 1
    if known and known[0] in idx and known[1] in idx:
        chosen = [c for c in chosen if c != (idx[known[0]], idx[known[1]])]
    return [(keys[i], keys[j]) for i, j in chosen]


def solve_layout(points: dict[str, tuple[float, float]], measures: list[tuple[str, str, float]]) -> dict[str, Any]:
    """Places (mm) of all points from the picture positions (rough guess) and the measured distances.
    Needs the points ``S`` and ``E``. Returns {positions, rms_mm, max_mm, residuals, rigid}."""
    if START not in points or END not in points:
        raise ValueError("kell a létra eleje és vége a fokok vonalán")
    if not measures:
        raise ValueError("nincs megadott távolság")
    keys = list(points)
    idx = {k: i for i, k in enumerate(keys)}
    for a, b, mm in measures:
        if a not in idx or b not in idx or a == b:
            raise ValueError("ismeretlen pont a távolságok között")
        if not mm > 0:
            raise ValueError("a távolságnak pozitívnak kell lennie")
    img = np.array([points[k] for k in keys], float)
    # first guess: the picture, turned so that start -> end is horizontal, scaled by the measured/seen distances
    s0, e0 = img[idx[START]], img[idx[END]]
    th = math.atan2(*(e0 - s0)[::-1])
    R = np.array([[math.cos(-th), -math.sin(-th)], [math.sin(-th), math.cos(-th)]])
    ratios = [mm / max(1e-9, float(np.hypot(*(img[idx[a]] - img[idx[b]])))) for a, b, mm in measures]
    pos = ((img - s0) @ R.T) * float(np.median(ratios))
    pairs = [(idx[a], idx[b]) for a, b, _ in measures]
    target = np.array([mm for _, _, mm in measures], float)
    si, ei = idx[START], idx[END]
    free = [c for c in range(2 * len(keys)) if c not in (2 * si, 2 * si + 1, 2 * ei + 1)]
    pos[si] = (0.0, 0.0)
    pos[ei, 1] = 0.0
    lam = 1e-3
    for _ in range(200):
        d = np.array([float(np.hypot(*(pos[a] - pos[b]))) for a, b in pairs])
        r = d - target
        J = _jacobian(pos, pairs)[:, free]
        step = np.linalg.solve(J.T @ J + lam * np.eye(len(free)), -J.T @ r)
        new = pos.copy().reshape(-1)
        new[free] += step
        new = new.reshape(-1, 2)
        nd = np.array([float(np.hypot(*(new[a] - new[b]))) for a, b in pairs])
        if float(np.sum((nd - target) ** 2)) < float(np.sum(r ** 2)):
            pos, lam = new, max(1e-9, lam / 3)
            if float(np.max(np.abs(step))) < 1e-7:
                break
        else:
            lam *= 4
            if lam > 1e9:
                break
    d = np.array([float(np.hypot(*(pos[a] - pos[b]))) for a, b in pairs])
    res = d - target
    rigid = int(np.linalg.matrix_rank(_jacobian(pos, pairs)[:, free], tol=2e-2)) >= len(free)
    return {"positions": {k: [round(float(pos[i, 0]), 1), round(float(pos[i, 1]), 1)] for k, i in idx.items()},
            "rms_mm": round(float(np.sqrt(np.mean(res ** 2))), 2), "max_mm": round(float(np.max(np.abs(res))), 2),
            "residuals": [round(float(x), 2) for x in res], "rigid": rigid}


def marker_rotation(corners_px: Any, start_px: tuple[float, float], end_px: tuple[float, float]) -> int:
    """How a marker is turned (0, 90, 180, 270 clockwise) relative to the ladder: from its detected top edge
    (first corner -> second) against the direction start -> end."""
    c = np.asarray(corners_px, float).reshape(4, 2)
    a = math.degrees(math.atan2(*(c[1] - c[0])[::-1]) - math.atan2(end_px[1] - start_px[1], end_px[0] - start_px[0]))
    return int(round(a / 90.0)) % 4 * 90
