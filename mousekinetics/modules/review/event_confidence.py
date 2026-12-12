"""A confidence value for ladder events, worked out by the studio from the body-position (pose) track.

The ladder engine does not report how sure it is about a fault, but the pose track holds, for every frame, how sure the
pose model was about each paw. The confidence of a ladder event is the mean of the two paws' confidence in the frames
around it: a paw that was not found counts as 0, one corrected by hand as 1, one that was only bridged across a gap counts with its low bridge
confidence, so an event decided on shaky tracking gets a low value. Events of a recording without a computed pose get
none. The value is on the same 0–1 scale as the hot plate engine's own ``Megbizhatosag``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import pose

PAWS = (3, 6)  # fore and hind paw in the ladder pose schema
HALF_WINDOW_S = 0.15


def for_events(folder: Path, events: list[dict[str, Any]]) -> dict[str, float]:
    data = pose.read_pose(folder)
    frames = (data or {}).get("frames") or []
    if not frames:
        return {}
    times = [float(f[0]) for f in frames]
    out: dict[str, float] = {}
    lo = 0
    for e in sorted(events, key=lambda x: x["t"]):
        t = float(e["t"])
        while lo < len(times) and times[lo] < t - HALF_WINDOW_S:
            lo += 1
        vals: list[float] = []
        i = lo
        while i < len(times) and times[i] <= t + HALF_WINDOW_S:
            f = frames[i]
            for k in PAWS:
                if 3 + 3 * k < len(f):
                    c = f[3 + 3 * k]
                    vals.append(0.0 if f[1 + 3 * k] is None or c is None else (1.0 if float(c) < 0 else min(1.0, float(c))))  # -1 = set by hand
            i += 1
        if vals:
            out[e["id"]] = round(sum(vals) / len(vals), 3)
    return out
