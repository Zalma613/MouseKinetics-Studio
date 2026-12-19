"""Videos whose scale is a stand-in value: their cm and cm/s measures are not trustworthy.

When the analysis can measure the scale of no video (no markers, no calibration), it carries on with a fixed 40 px/cm and
marks that in ``_kalibracio/kalibracio.csv`` (``Skala_forras = tartalek_40``). Every length and speed of such a video is
then wrong by an unknown factor. The statistics therefore leave these values out unless the user approves them explicitly
(a setting of the analysis plan, recorded in the audit log). Counts, times and rates per step do not depend on the scale.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

FALLBACK_SCALE = "tartalek_40"
CAL_REPORT = Path("_kalibracio") / "kalibracio.csv"


def stems(session_dir: Path) -> set[str]:
    """Names (without extension) of the videos of one session folder whose scale is the stand-in value."""
    out: set[str] = set()
    try:
        with (session_dir / CAL_REPORT).open(encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh, delimiter=";"):
                if (r.get("Skala_forras") or "").strip() == FALLBACK_SCALE:
                    out.add(Path(r.get("Video") or "").stem)
    except (OSError, ValueError, csv.Error):
        pass
    return out


def is_length_or_speed_column(col: str, unit: str = "") -> bool:
    """A column in cm, mm, cm/s or mm/s: its value follows the scale."""
    return unit in ("cm", "mm", "cm/s", "mm/s") or "_cm" in col or col.endswith("_mm")


def blank_columns(row: dict[str, Any], cols: list[str]) -> int:
    """Empties the scale-dependent columns of one result row; returns how many held a value."""
    n = 0
    for c in cols:
        if c in row and str(row[c]).strip() != "":
            row[c] = ""
            n += 1
    return n
