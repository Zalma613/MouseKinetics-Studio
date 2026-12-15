"""Real frame count of a video.

Some files (a recording cut short, a transfer that went wrong) carry a wrong length in the container: the player or
OpenCV then reports hours and millions of frames for a video of a minute. Seeking by that number lands behind the real end
and every read fails. ``frame_count`` trusts the reported number only when its last frame can be read, otherwise it
finds the last readable frame by bisection (a few dozen seeks) and remembers the answer for the file.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import cv2


def _readable(cap: "cv2.VideoCapture", i: int) -> bool:
    cap.set(cv2.CAP_PROP_POS_FRAMES, i)
    ok, _ = cap.read()
    return bool(ok)


def count_frames(cap: "cv2.VideoCapture") -> int:
    """Frames actually in an opened capture (0 when none can be read)."""
    reported = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if reported > 0 and _readable(cap, reported - 1):
        return reported
    lo = 0  # last index known readable
    if not _readable(cap, 0):
        return 0
    hi = reported  # an index known to be unreadable
    if reported <= 0:  # no count at all: search upwards
        hi = 1
        while hi < (1 << 26) and _readable(cap, hi):
            lo, hi = hi, hi * 2
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if _readable(cap, mid):
            lo = mid
        else:
            hi = mid
    return lo + 1


@lru_cache(maxsize=64)
def _cached(path: str, size: int, mtime_ns: int) -> int:
    cap = cv2.VideoCapture(path)
    try:
        return count_frames(cap) if cap.isOpened() else 0
    finally:
        cap.release()


def frame_count(path: str | Path) -> int:
    p = Path(path)
    try:
        st = p.stat()
    except OSError:
        return 0
    return _cached(str(p), st.st_size, st.st_mtime_ns)
