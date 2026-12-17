"""Is a file a usable recording? Clips that are only a moment long (a failed start, a stopped transfer) or cannot be read
are marked and left out of the analysis, so they never pass as a recording of an animal."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Optional

MIN_CLIP_S = 3.0
# A real recording of this length is far bigger; only small files are opened, which keeps a long list quick to scan.
PROBE_BELOW_BYTES = 30 * 1024 * 1024
# Tests that use placeholder bytes as a "video" switch this on; the real app never does.
LENIENT_UNREADABLE = False


@lru_cache(maxsize=2048)
def _duration(path: str, size: int, mtime_ns: int) -> Optional[float]:
    import cv2  # noqa: PLC0415

    from ...core.videocount import frame_count  # noqa: PLC0415

    cap = cv2.VideoCapture(path)
    try:
        if not cap.isOpened():
            return None
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        n = frame_count(path)
    finally:
        cap.release()
    if n <= 0:
        return None
    return n / fps if 1.0 <= fps <= 1000.0 else n / 30.0  # an unreadable fps: assume a normal phone clip


def problem(path: Path, min_s: float = MIN_CLIP_S) -> str:
    """Why the file is not a usable recording (``""`` when it is, or when it is too big to be a stub)."""
    try:
        st = path.stat()
    except OSError:
        return ""
    if st.st_size >= PROBE_BELOW_BYTES:
        return ""
    d = _duration(str(path), st.st_size, st.st_mtime_ns)
    if d is None and LENIENT_UNREADABLE:
        return ""
    if d is None:  # a small file that cannot be opened is a stub or a broken transfer, not a recording
        return "a videó nem olvasható vagy üres"
    if d < min_s:
        return f"csak {d:.1f} s hosszú (legalább {min_s:g} s kell)"
    return ""
