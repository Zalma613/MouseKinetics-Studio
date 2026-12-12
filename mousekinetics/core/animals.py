"""Animal table (``allatok.csv``): one row per animal with its group factors.

Columns: ``Egyed_ID`` (required) plus any group columns. ``Bevon`` (igen / nem) excludes an animal
from the analyses. The same file drives the ID cards, the file names and the statistics.

Life status (optional columns): ``Allapot`` (``el`` / ``elhullott`` / ``kiveve`` — taken out of the experiment),
``Allapot_datum`` (from when), ``Allapot_ok`` (why) and ``Bevetel_datum`` (an animal that joined later). An animal
that died stays in the analyses with the data recorded before its death; it simply has none afterwards.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

BASE_COLUMNS = ["Egyed_ID", "Csoport", "Bevon", "Megjegyzes"]
STATUS_COLUMNS = ["Allapot", "Allapot_datum", "Allapot_ok", "Bevetel_datum"]
STATUSES = {"el": "Él", "elhullott": "Elhullott", "kiveve": "Kivéve a kísérletből"}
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
    text = text.lstrip("\ufeff\r\n").replace("\t", ";")  # BOM / blank lines above the header; tabs: pasted from a spreadsheet
    # the header row decides the delimiter: notes like "fáradt, sovány" must not turn a ';' table into a ',' one
    header = next((ln for ln in text.splitlines() if ln.strip()), "")
    delim = ";" if header.count(";") >= header.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delim)
    cols = [c.strip() for c in (reader.fieldnames or [])]
    if "Egyed_ID" not in cols:
        raise ValueError("az állattáblában kell egy 'Egyed_ID' oszlop")
    rows = []
    seen: set[str] = set()
    for raw in reader:
        # cells beyond the header (e.g. a stray ';' in a note) come under the key None as a list: skip them
        row = {k.strip(): (v or "").strip() for k, v in raw.items() if k is not None and not isinstance(v, list)}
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


def status(row: dict[str, str]) -> str:
    s = (row.get("Allapot") or "").strip().lower()
    return s if s in STATUSES else "el"


def active_on(row: dict[str, str], date: str) -> bool:
    """Whether the animal was in the experiment on ``date`` (ISO); an empty date means today's state."""
    st = status(row)
    since = (row.get("Allapot_datum") or "").strip()
    joined = (row.get("Bevetel_datum") or "").strip()
    if date and joined and date < joined:
        return False
    if st == "el":
        return True
    return bool(date and since and date < since)


def status_text(row: dict[str, str]) -> str:
    st = status(row)
    if st == "el":
        return ""
    since = (row.get("Allapot_datum") or "").strip()
    return STATUSES[st] + (f" ({since})" if since else "")
