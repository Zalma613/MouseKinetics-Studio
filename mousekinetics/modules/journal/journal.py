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


# ------------------------------------------------------------------ animal-table columns that are Journal measures
def migratable_columns(p: Project) -> list[dict[str, Any]]:
    """Columns of the animal table that hold a Journal quantity (e.g. ``<Quantity>_<time>``): the Journal is the one place
    for such values. Nothing is changed here; the person says which date each column belongs to (``migrate_columns``)."""
    try:
        cols, rows = read_animals(p.folder / ANIMALS_FILE)
    except OSError:
        return []
    out = []
    for c in cols:
        key = slug(c)
        for q in load_quantities(p):
            names = {q["key"], slug(q.get("name", ""))} - {""}
            hit = next((n for n in names if key == n or key.startswith(n + "_")), None)
            if hit is None:
                continue
            filled = sum(1 for r in included(rows) if _num(r.get(c)) is not None)
            if filled:
                out.append({"column": c, "quantity": q["key"], "quantity_name": q.get("name", q["key"]),
                            "label": key[len(hit):].strip("_"), "filled": filled})
            break
    return out


def migrate_columns(p: Project, items: list[dict[str, str]], recorder: str = "") -> dict[str, Any]:
    """Copy the values of animal-table columns into the Journal, each column on the date given for it.

    Never overwrites a Journal value that already exists for that date, animal and quantity (counted as ``kept``); the
    animal table is left as it is, so nothing is lost; the columns can be deleted by hand afterwards.
    """
    cols, rows = read_animals(p.folder / ANIMALS_FILE)
    qs = {q["key"]: q for q in load_quantities(p)}
    known = {c["column"]: c for c in migratable_columns(p)}
    entries = read_entries(p)
    index = {(r["Datum"], r["Egyed_ID"], r["Mennyiseg"]): r for r in entries}
    now = dt.datetime.now().isoformat(timespec="seconds")
    written = kept = 0
    for it in items:
        col, qkey = it.get("column", ""), it.get("quantity", "")
        if col not in cols or col not in known:
            raise ValueError(f"Ez az oszlop nem mennyiség a Naplóban: {col}")
        if qkey not in qs:
            raise ValueError(f"Ismeretlen mennyiség: {qkey}")
        date = check_date(it.get("date", ""))
        for r in included(rows):
            animal, v = r.get("Egyed_ID", "").strip(), _num(r.get(col))
            if not animal or v is None:
                continue
            k = (date, animal, qkey)
            if k in index:
                kept += 1
                continue
            index[k] = {"Datum": date, "Egyed_ID": animal, "Mennyiseg": qkey, "Ertek": f"{v:g}",
                        "Mertekegyseg": qs[qkey]["unit"], "Rogzitette": recorder[:40], "Rogzitve": now}
            written += 1
    if written:
        _write_entries(p, list(index.values()))
    return {"written": written, "kept": kept}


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


# ------------------------------------------------------------------ dictation
_WEIGHT_WORDS = ("suly", "tomeg", "weight", "mass")
_ANIMAL_WORDS = {"allat", "egyed", "id", "azonosito", "szam", "animal", "mouse", "mice", "number"}


def fold(s: str) -> str:
    """Lower case without accents, so spoken and typed text compare equal."""
    return unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()


def _tokens(text: str) -> list[tuple[str, Optional[float]]]:
    """Words and numbers of a dictated text: ``(token, number or None)``; "13-as" is the number 13."""
    t = fold(text)
    t = re.sub(r"(\d+)\s*(?:egesz|pont|vesszo)\s*(\d+)", r"\1.\2", t)
    out: list[tuple[str, Optional[float]]] = []
    for m in re.finditer(r"[a-z0-9]+(?:[.,][0-9]+)?(?:-[a-z]+)?", t):
        tok = m.group(0)
        base = re.sub(r"-(?:as|es|os)$", "", tok)
        try:
            out.append((base, float(base.replace(",", "."))))
        except ValueError:
            out.append((tok.split("-")[0], None))
    return out


def _aliases(qs: list[dict[str, Any]]) -> dict[str, set[str]]:
    """Spoken names of every quantity: the words of its name (those shared by two quantities are dropped)."""
    words: dict[str, set[str]] = {}
    for q in qs:
        w = {x for x in re.findall(r"[a-z]+", fold(q["name"])) if len(x) > 2}
        w |= {x for x in re.findall(r"[a-z]+", fold(q["key"])) if len(x) > 2}
        if any(x.startswith(k) or k in x for x in w for k in _WEIGHT_WORDS):
            w |= {"suly", "tomeg", "testsuly", "testtomeg", "weight", "mass", "bodyweight"}
        words[q["key"]] = w
    count: dict[str, int] = {}
    for w in words.values():
        for x in w:
            count[x] = count.get(x, 0) + 1
    out = {k: {x for x in w if count[x] == 1} for k, w in words.items()}
    # "value" / "measured value" means the quantity that is not the weight, when that is unambiguous
    other = [q["key"] for q in qs if not (words[q["key"]] & set(_WEIGHT_WORDS))]
    if len(other) == 1:
        out[other[0]] |= {"ertek", "mert", "value", "measured"}
    return out


def _is_label(word: str, alias: set[str]) -> bool:
    return any(word == a or (len(word) >= 4 and len(a) >= 4 and word.startswith(a[:4])) for a in alias)


def parse_dictation(p: Project, text: str) -> dict[str, Any]:
    """Splits "13-as állat 14,34 érték, 20 tömeg" into an animal and the values of the quantities.

    Numbers may come before or after their name ("14,34 érték" or "érték 14,34"). Anything not understood is listed
    in ``problems`` so the person can fix it before saving; nothing is saved here."""
    qs = load_quantities(p)
    alias = _aliases(qs)
    ids = {fold(a["id"]): a["id"] for a in animals(p)}
    toks = _tokens(text)
    used = [False] * len(toks)
    problems: list[str] = []
    animal: Optional[str] = None

    def ident(i: int) -> tuple[Optional[str], int]:
        """A known animal id at token ``i`` (one token, or a letter and a number spoken apart): (id, tokens)."""
        tok, num = toks[i]
        cands = [(tok, 1)]
        if num is not None and num == int(num):
            cands.append((str(int(num)), 1))
        if i + 1 < len(toks) and re.fullmatch(r"[a-z]{1,3}", tok) and toks[i + 1][1] is not None:
            cands.append((tok + toks[i + 1][0], 2))
        for c, n in cands:
            if c in ids:
                return ids[c], n
        return None, 0

    for i, (tok, _) in enumerate(toks):  # "13 animal" or "animal 13"
        if tok not in _ANIMAL_WORDS:
            continue
        for j in (i - 1, i + 1):
            if 0 <= j < len(toks) and not used[j]:
                found, n = ident(j)
                if found:
                    animal = found
                    used[i] = True
                    for k in range(j, j + n):
                        used[k] = True
                    break
        if animal is None:
            j = next((j for j in (i - 1, i + 1) if 0 <= j < len(toks) and toks[j][1] is not None and not used[j]), None)
            if j is not None:
                problems.append(f"Ismeretlen állat: {toks[j][0]}")
                used[i] = used[j] = True
        if animal or problems:
            break
    if animal is None and not problems and toks:  # no marker word: the first token may be the animal
        found, n = ident(0)
        if found:
            animal = found
            for k in range(n):
                used[k] = True
    if animal is None and not problems:
        problems.append("Melyik állat? Mondd: „13-as állat …”")

    items: list[tuple[str, Any]] = []  # ("num", value) / ("q", key) in spoken order
    for i, (tok, num) in enumerate(toks):
        if used[i]:
            continue
        if num is not None:
            items.append(("num", num))
            continue
        key = next((k for k, a in alias.items() if _is_label(tok, a)), None)
        if key and items[-1:] != [("q", key)]:  # "mért érték" is one label, not two
            items.append(("q", key))

    values: dict[str, float] = {}
    labels = [x for x in items if x[0] == "q"]
    nums = [x for x in items if x[0] == "num"]
    if not labels and nums and len(nums) == len(qs):  # only numbers: in the order of the columns
        values = {q["key"]: n[1] for q, n in zip(qs, nums, strict=True)}
    elif items:
        value_first = items[0][0] == "num"
        pending: Optional[Any] = None
        for kind, v in items:
            if kind == ("num" if value_first else "q"):
                if pending is not None:
                    problems.append("Egy szám vagy név mellől hiányzik a párja")
                pending = v
            else:
                if pending is None:
                    problems.append("Egy szám vagy név mellől hiányzik a párja")
                    continue
                if value_first:
                    key, num = v, pending
                else:
                    key, num = pending, v
                if key in values:
                    problems.append(f"{next(q['name'] for q in qs if q['key'] == key)} kétszer szerepel")
                values[key] = num
                pending = None
        if pending is not None:
            problems.append("Egy szám vagy név mellől hiányzik a párja")
    elif animal:
        problems.append("Nem hallottam mérési értéket")
    return {"text": text, "animal": animal, "values": values, "problems": list(dict.fromkeys(problems))}
