"""File-name scheme for recordings: ``<round>_<test>_<time point>_<animal ID>_p<trial>.<ext>``.

Example: ``K3_letra_t1_B14_p1.MOV``. Every part is restricted to letters, digits and ``-`` so the
name survives every file system and cloud sync, and parses back without ambiguity.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

_PART_RE = re.compile(r"[^A-Za-z0-9-]+")
_NAME_RE = re.compile(
    r"^(?P<round>[A-Za-z0-9-]+)_(?P<test>[A-Za-z0-9-]+)_(?P<time>[A-Za-z0-9-]+)_(?P<animal>[A-Za-z0-9-]+)_p(?P<trial>\d+)"
    r"(?:\.(?P<ext>[A-Za-z0-9]+))?$"
)


def clean_part(text: str) -> str:
    """'5. hét' -> '5-het': accents removed, anything else than letters / digits becomes '-'."""
    t = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode("ascii")
    t = _PART_RE.sub("-", t.strip()).strip("-")
    return re.sub(r"-{2,}", "-", t)


@dataclass(frozen=True)
class RecordingName:
    round: str
    test: str
    time: str
    animal: str
    trial: int = 1
    ext: str = "MOV"

    def filename(self) -> str:
        parts = [clean_part(self.round), clean_part(self.test), clean_part(self.time), clean_part(self.animal)]
        if any(not p for p in parts):
            raise ValueError("every part of the name must contain at least one letter or digit")
        ext = clean_part(self.ext).replace("-", "") or "MOV"
        return "_".join(parts) + f"_p{int(self.trial)}.{ext}"


def parse_filename(name: str) -> RecordingName | None:
    """Inverse of :meth:`RecordingName.filename`; ``None`` when the name does not follow the scheme."""
    base = name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    m = _NAME_RE.match(base)
    if not m:
        return None
    return RecordingName(m["round"], m["test"], m["time"], m["animal"], int(m["trial"]), m["ext"] or "")


def natural_key(name: str) -> list[Any]:
    """Sort key that reads digit runs as numbers: Egyed_2 before Egyed_10 (plain text order puts 10 before 2)."""
    return [(0, int(t), "") if t.isdigit() else (1, 0, t.lower()) for t in re.split(r"(\d+)", name) if t]
