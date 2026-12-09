"""Napló: regular measurements of the animals (e.g. weekly body weight), kept by the assistants.

- ``naplo_mennyisegek.json``: what is measured — name, unit, optional normal range, and how large a change from the
  previous value is flagged (percent);
- ``naplo.csv``: one row per date, animal and quantity (long format, the easiest to read anywhere).

The statistics can use a quantity as a covariate: for every session the value measured closest to its date.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import re
import unicodedata
from typing import Any, Optional

from ...core.animals import active_on, included, read_animals, status_text
from ...core.project import ANIMALS_FILE, Project

QUANTITIES_FILE = "naplo_mennyisegek.json"
ENTRIES_FILE = "naplo.csv"
COLUMNS = ["Datum", "Egyed_ID", "Mennyiseg", "Ertek", "Mertekegyseg", "Rogzitette", "Rogzitve"]
DEFAULT_QUANTITIES = [{"key": "testsuly", "name": "Testsúly", "unit": "g", "min": None, "max": None, "change_pct": 15.0}]


def slug(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_") or "mennyiseg"


def _num(v: Any) -> Optional[float]:
    if v is None:
        return None
    s = str(v).strip().replace(",", ".").replace(" ", "")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def check_date(d: str) -> str:
    try:
        return dt.date.fromisoformat(str(d)).isoformat()
    except ValueError as exc:
        raise ValueError("A dátum formája: ÉÉÉÉ-HH-NN") from exc


# ------------------------------------------------------------------ quantities
def load_quantities(p: Project) -> list[dict[str, Any]]:
    try:
        q = json.loads((p.folder / QUANTITIES_FILE).read_text(encoding="utf-8"))
        if isinstance(q, list) and q:
            return q
    except (OSError, ValueError):
        pass
    return [dict(x) for x in DEFAULT_QUANTITIES]


def save_quantities(p: Project, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    keys: set[str] = set()
    for it in items:
        name = str(it.get("name") or "").strip()[:40]
        if not name:
            continue
        key = str(it.get("key") or "") or slug(name)
        base, n = key, 2
        while key in keys:
            key, n = f"{base}_{n}", n + 1
        keys.add(key)
        lo, hi = _num(it.get("min")), _num(it.get("max"))
        if lo is not None and hi is not None and lo > hi:
            raise ValueError(f"{name}: a normál tartomány alja nagyobb, mint a teteje")
        pct = _num(it.get("change_pct"))
        out.append({"key": key, "name": name, "unit": str(it.get("unit") or "").strip()[:12], "min": lo, "max": hi,
                    "change_pct": pct if pct is not None and pct > 0 else None})
    if not out:
        raise ValueError("Legalább egy mennyiség kell")
    (p.folder / QUANTITIES_FILE).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


# ------------------------------------------------------------------ entries
def read_entries(p: Project) -> list[dict[str, str]]:
    f = p.folder / ENTRIES_FILE
    if not f.is_file():
        return []
    with f.open(encoding="utf-8-sig", newline="") as fh:
        return [r for r in csv.DictReader(fh, delimiter=";")]


def _write_entries(p: Project, rows: list[dict[str, str]]) -> None:
    rows.sort(key=lambda r: (r["Datum"], r["Mennyiseg"], r["Egyed_ID"]))
    tmp = p.folder / (ENTRIES_FILE + ".tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(p.folder / ENTRIES_FILE)


def animals(p: Project, date: str = "") -> list[dict[str, Any]]:
    """Animals of the experiment; with ``date``, whether each was in it on that day (alive, already joined)."""
    try:
        _, rows = read_animals(p.folder / ANIMALS_FILE)
    except OSError:
        return []
    return [{"id": r["Egyed_ID"].strip(), "group": (r.get("Csoport") or "").strip(), "active": active_on(r, date),
             "status": status_text(r)} for r in included(rows) if r.get("Egyed_ID", "").strip()]


def dates(p: Project) -> list[str]:
    return sorted({r["Datum"] for r in read_entries(p) if r.get("Datum")}, reverse=True)


def day(p: Project, date: str) -> dict[str, Any]:
    """The values of one measuring day, and for every animal and quantity the last value before it."""
    date = check_date(date)
    qs = {q["key"]: q for q in load_quantities(p)}
    values: dict[str, dict[str, float]] = {}
    previous: dict[str, dict[str, dict[str, Any]]] = {}
    for r in read_entries(p):
        q, a, d, v = r.get("Mennyiseg", ""), r.get("Egyed_ID", ""), r.get("Datum", ""), _num(r.get("Ertek"))
        if q not in qs or v is None:
            continue
        if d == date:
            values.setdefault(a, {})[q] = v
        elif d < date:
            cur = previous.setdefault(a, {}).get(q)
            if cur is None or d > cur["date"]:
                previous[a][q] = {"date": d, "value": v}
    return {"date": date, "values": values, "previous": previous,
            "inactive": {a["id"]: a["status"] or "még nem volt a kísérletben" for a in animals(p, date) if not a["active"]}}


def save_day(p: Project, date: str, values: dict[str, dict[str, Any]], recorder: str = "") -> dict[str, Any]:
    """Replace the given cells of one day (an empty value deletes the cell)."""
    date = check_date(date)
    qs = {q["key"]: q for q in load_quantities(p)}
    known = {a["id"] for a in animals(p)}
    rows = read_entries(p)
    index = {(r["Datum"], r["Egyed_ID"], r["Mennyiseg"]): r for r in rows}
    now = dt.datetime.now().isoformat(timespec="seconds")
    for animal, cells in values.items():
        if animal not in known:
            raise ValueError(f"Ismeretlen állat: {animal}")
        for qkey, raw in cells.items():
            if qkey not in qs:
                raise ValueError(f"Ismeretlen mennyiség: {qkey}")
            k = (date, animal, qkey)
            v = _num(raw)
            if raw not in (None, "") and v is None:
                raise ValueError(f"{animal}, {qs[qkey]['name']}: nem szám ({raw})")
            if v is None:
                index.pop(k, None)
                continue
            old = index.get(k)
            if old is not None and _num(old.get("Ertek")) == v:
                continue
            index[k] = {"Datum": date, "Egyed_ID": animal, "Mennyiseg": qkey, "Ertek": f"{v:g}",
                        "Mertekegyseg": qs[qkey]["unit"], "Rogzitette": recorder[:40], "Rogzitve": now}
    _write_entries(p, list(index.values()))
    return day(p, date)


def flags(q: dict[str, Any], value: Optional[float], prev: Optional[float]) -> list[str]:
    out = []
    if value is None:
        return out
    if q.get("min") is not None and value < q["min"]:
        out.append("a normál tartomány alatt")
    if q.get("max") is not None and value > q["max"]:
        out.append("a normál tartomány fölött")
    if prev and q.get("change_pct") and abs(value - prev) / abs(prev) * 100 > q["change_pct"]:
        out.append(f"{(value - prev) / abs(prev) * 100:+.0f}% az előzőhöz képest")
    return out


def series(p: Project, qkey: str) -> dict[str, Any]:
    qs = {q["key"]: q for q in load_quantities(p)}
    if qkey not in qs:
        raise ValueError("Ismeretlen mennyiség")
    groups = {a["id"]: a["group"] for a in animals(p)}
    out: dict[str, list[list[Any]]] = {}
    for r in read_entries(p):
        v = _num(r.get("Ertek"))
        if r.get("Mennyiseg") == qkey and v is not None and r.get("Egyed_ID") in groups:
            out.setdefault(r["Egyed_ID"], []).append([r["Datum"], v])
    for v in out.values():
        v.sort()
    return {"quantity": qs[qkey], "series": out, "groups": groups}


def nearest_values(p: Project, qkey: str, when: str, max_days: int = 7) -> dict[str, float]:
    """For every animal the value of ``qkey`` measured closest to the date ``when`` (within ``max_days``)."""
    try:
        target = dt.date.fromisoformat(when)
    except ValueError:
        return {}
    best: dict[str, tuple[int, float]] = {}
    for r in read_entries(p):
        v = _num(r.get("Ertek"))
        if r.get("Mennyiseg") != qkey or v is None:
            continue
        try:
            gap = abs((dt.date.fromisoformat(r["Datum"]) - target).days)
        except ValueError:
            continue
        a = r["Egyed_ID"]
        if gap <= max_days and (a not in best or gap < best[a][0]):
            best[a] = (gap, v)
    return {a: v for a, (_, v) in best.items()}


def export_wide(p: Project) -> str:
    """One row per date and animal, one column per quantity (for Excel / OriginPro)."""
    qs = load_quantities(p)
    groups = {a["id"]: a["group"] for a in animals(p)}
    cells: dict[tuple[str, str], dict[str, str]] = {}
    for r in read_entries(p):
        cells.setdefault((r["Datum"], r["Egyed_ID"]), {})[r["Mennyiseg"]] = r["Ertek"].replace(".", ",")
    head = ["Datum", "Egyed_ID", "Csoport"] + [f"{q['name']} ({q['unit']})" if q["unit"] else q["name"] for q in qs]
    lines = [";".join(head)]
    for (d, a), vals in sorted(cells.items()):
        lines.append(";".join([d, a, groups.get(a, "")] + [vals.get(q["key"], "") for q in qs]))
    return "﻿" + "\n".join(lines) + "\n"
