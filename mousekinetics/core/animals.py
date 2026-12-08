"""Animal table (``allatok.csv``): one row per animal with its group factors.

Columns: ``Egyed_ID`` (required) plus any group columns. ``Bevon`` (igen / nem) excludes an animal
from the analyses. The same file drives the ID cards, the file names and the statistics.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

BASE_COLUMNS = ["Egyed_ID", "Csoport", "Bevon", "Megjegyzes"]
TEMPLATE_COLUMNS = ["Egyed_ID", "Csoport", "Dozis", "Bevon", "Megjegyzes"]


def template_rows(n_groups: int = 2, per_group: int = 5, prefixes: list[str] | None = None) -> list[dict[str, str]]:
    """A fill-in template: ``n_groups`` groups of ``per_group`` animals (IDs A1..A5, B1..B5, ...)."""
    prefixes = prefixes or [chr(ord("A") + i) for i in range(n_groups)]
    rows = []
    for g in prefixes[:n_groups]:
        for i in range(1, per_group + 1):
            rows.append({"Egyed_ID": f"{g}{i}", "Csoport": g, "Dozis": "", "Bevon": "igen", "Megjegyzes": ""})
    return rows


def read_animals(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    text = Path(path).read_text(encoding="utf-8-sig")
    return parse_animals(text)


def parse_animals(text: str) -> tuple[list[str], list[dict[str, str]]]:
    text = text.replace("\t", ";")  # pasted from a spreadsheet
    sample = text[:2048]
    delim = ";" if sample.count(";") >= sample.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delim)
    cols = [c.strip() for c in (reader.fieldnames or [])]
    if "Egyed_ID" not in cols:
        raise ValueError("az állattáblában kell egy 'Egyed_ID' oszlop")
    rows = []
    seen: set[str] = set()
    for raw in reader:
        row = {(k or "").strip(): (v or "").strip() for k, v in raw.items()}
        aid = row.get("Egyed_ID", "")
        if not aid:
            continue
        if aid.upper() in seen:
            raise ValueError(f"ismétlődő Egyed_ID: {aid}")
        seen.add(aid.upper())
        rows.append(row)
    return cols, rows


def write_animals(path: Path, columns: list[str], rows: list[dict[str, str]]) -> None:
    cols = list(dict.fromkeys(["Egyed_ID"] + list(columns)))
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, delimiter=";", extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({c: r.get(c, "") for c in cols})
    Path(path).write_text(buf.getvalue(), encoding="utf-8-sig")


def included(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    return [r for r in rows if r.get("Bevon", "igen").strip().lower() not in ("nem", "0", "false", "n", "no")]
