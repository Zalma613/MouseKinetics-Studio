"""The Statisztika step: what data the project has, the settings of the comparisons, the run and its results."""

from __future__ import annotations

import collections
import csv
import hashlib
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Optional

from ...core.animals import BASE_COLUMNS, STATUS_COLUMNS, included, status, status_text
from ...core.project import Project
from ..journal import journal as jr
from ..review import review

SETTINGS_FILE = "statisztika_beallitas.json"
OUT_DIR = "statisztika"
RUNNER = Path(__file__).with_name("run_stats.py")
PACKAGES = ("pandas", "scipy", "matplotlib")  # statsmodels is used when installed


def animal_columns(p: Project) -> list[dict[str, Any]]:
    """Columns of the animal table that can group the animals, with their values."""
    f = p.folder / "allatok.csv"
    try:
        with f.open(encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh, delimiter=";"))
    except OSError:
        return []
    cols = list(rows[0].keys()) if rows else []
    out = []
    for c in cols:
        if c in ("Egyed_ID", "Bevon", "Megjegyzes") or c in STATUS_COLUMNS or c is None:
            continue
        vals = sorted({(r.get(c) or "").strip() for r in rows if (r.get(c) or "").strip()})
        numeric = bool(vals) and all(_is_num(v) for v in vals)
        out.append({"name": c, "values": vals[:30], "n_values": len(vals), "numeric": numeric, "base": c in BASE_COLUMNS})
    return out


def _is_num(v: str) -> bool:
    try:
        float(v.replace(",", "."))
        return True
    except ValueError:
        return False


def primary_options() -> list[dict[str, str]]:
    """Endpoints that can be fixed as the primary one before a run (the engine's ladder measures, the pose-track ones, the hot plate)."""
    from ..review import kinematics  # noqa: PLC0415

    opts = [("Hibas_Lepes_Db", "Létra: hibaarány (hibás lépések / lépés)"), ("Mancs_Labhiba_Db", "Létra: lábhibák / futás"),
            ("Teljes_Athaladasi_Ido_mp", "Létra: teljes áthaladási idő"), ("Netto_Mozgasi_Ido_mp", "Létra: nettó mozgási idő"),
            ("Megallasok_OsszIdeje_mp", "Létra: megállások összideje"), ("Orr_Lenezes_Db", "Létra: orr-lenézések"),
            ("Atlagsebesseg_cm_mp", "Létra: átlagsebesség")]
    seen = {c for c, _ in opts}
    for col, label, _unit, _trans in kinematics.LADDER_POSE_METRICS:
        if col not in seen:
            opts.append((col, f"Létra: {label}"))
    opts.append(("hotpad", "Hotpad: lapon töltött idő (Kaplan–Meier, Cox)"))
    return [{"value": c, "label": l} for c, l in opts]


def default_settings(p: Project) -> dict[str, Any]:
    cols = animal_columns(p)
    names = [c["name"] for c in cols if c["n_values"] >= 2]
    color = "Csoport" if "Csoport" in names else (names[0] if names else "")
    return {"sessions": [s.key for s in p.sessions], "color": color, "facet": "", "use_review": True, "covariate": "", "primary": "",
            "include_undecided_hotpad": False, "approve_fallback_scale": False,
            "comparisons": [{"factor": color, "type": "categorical"}] if color else []}


def load_settings(p: Project) -> dict[str, Any]:
    d = default_settings(p)
    try:
        d.update(json.loads((p.folder / SETTINGS_FILE).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    if not isinstance(d.get("locked"), dict):
        d.pop("locked", None)
    return d


def save_settings(p: Project, s: dict[str, Any]) -> dict[str, Any]:
    keys = {x.key for x in p.sessions}
    cols = {c["name"] for c in animal_columns(p)}
    clean = {
        "sessions": [k for k in s.get("sessions", []) if k in keys],
        "color": s.get("color") if s.get("color") in cols else "",
        "facet": s.get("facet") if s.get("facet") in cols else "",
        "use_review": bool(s.get("use_review", True)),
        "include_undecided_hotpad": bool(s.get("include_undecided_hotpad", False)),
        "approve_fallback_scale": bool(s.get("approve_fallback_scale", False)),
        "covariate": s.get("covariate") if s.get("covariate") in {q["key"] for q in jr.load_quantities(p)} else "",
        "primary": s.get("primary") if s.get("primary") in {o["value"] for o in primary_options()} else "",
        "comparisons": [{"factor": c["factor"], "type": "numeric" if c.get("type") == "numeric" else "categorical"}
                        for c in s.get("comparisons", []) if c.get("factor") in cols],
    }
    lock = _read_settings_file(p).get("locked")
    if lock:
        if plan_hash(clean) != lock.get("hash"):
            raise PlanLocked("Az elemzési terv zárolva van; a beállítások nem módosíthatók. Előbb oldd fel a zárolást (a feloldás az auditnaplóba kerül).")
        clean["locked"] = lock
    (p.folder / SETTINGS_FILE).write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    return clean


class PlanLocked(ValueError):
    """The settings belong to a locked analysis plan and may not change."""


def _read_settings_file(p: Project) -> dict[str, Any]:
    try:
        d = json.loads((p.folder / SETTINGS_FILE).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def plan_hash(s: dict[str, Any]) -> str:
    """Fingerprint of everything that decides the analysis (not of the lock record itself)."""
    core = {k: s.get(k) for k in ("sessions", "color", "facet", "use_review", "covariate", "comparisons")}
    if s.get("include_undecided_hotpad"):  # the default (left out) keeps the fingerprint of plans locked before the setting existed
        core["include_undecided_hotpad"] = True
    if s.get("approve_fallback_scale"):  # same: the default (cm values of stand-in-scale videos left out) keeps old fingerprints
        core["approve_fallback_scale"] = True
    if s.get("primary"):  # added later: plans locked before the primary endpoint existed keep their fingerprint
        core["primary"] = s["primary"]
    return hashlib.sha256(json.dumps(core, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def lock_plan(p: Project, who: str = "") -> dict[str, Any]:
    """Lock the saved settings as the analysis plan: date, fingerprint and an audit-log entry."""
    from ...core import audit  # noqa: PLC0415

    s = load_settings(p)
    if s.get("locked"):
        return s["locked"]
    clean = {k: v for k, v in s.items() if k != "locked"}
    lock = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "hash": plan_hash(clean)}
    (p.folder / SETTINGS_FILE).write_text(json.dumps({**clean, "locked": lock}, ensure_ascii=False, indent=2), encoding="utf-8")
    audit.log(p.folder, "statisztika_terv_zarolas", {"hash": lock["hash"], "plan": clean}, who=who)
    return lock


def unlock_plan(p: Project, reason: str, who: str = "") -> None:
    from ...core import audit  # noqa: PLC0415

    s = load_settings(p)
    lock = s.pop("locked", None)
    if not lock:
        return
    if not reason.strip():
        raise ValueError("A feloldáshoz indoklás kell")
    (p.folder / SETTINGS_FILE).write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    audit.log(p.folder, "statisztika_terv_feloldas", {"hash": lock.get("hash"), "locked_at": lock.get("at"), "reason": reason.strip()}, who=who)


def plan_state(p: Project, used: dict[str, Any]) -> dict[str, Any]:
    """How a run relates to the locked plan: ``locked`` (made from it), ``deviates`` or ``none``."""
    lock = _read_settings_file(p).get("locked")
    if not lock:
        return {"state": "none", "text": "Nincs zárolt elemzési terv: az eredmény felderítő jellegű."}
    if plan_hash(used) == lock.get("hash"):
        return {"state": "locked", "at": lock.get("at"), "hash": lock.get("hash"),
                "text": f"A zárolt tervből készült ({lock.get('at')})."}
    return {"state": "deviates", "at": lock.get("at"), "hash": lock.get("hash"),
            "text": "FIGYELEM: az eredmény NEM a zárolt tervből készült; felderítő jellegű."}


def life_events(p: Project) -> list[dict[str, str]]:
    """Animals that died or were taken out, or joined later: shown with the statistics."""
    try:
        rows = p.animals()[1]
    except (OSError, ValueError):
        return []
    out = []
    for r in included(rows):
        if status(r) != "el" or (r.get("Bevetel_datum") or "").strip():
            out.append({"animal": r["Egyed_ID"], "group": r.get("Csoport", ""), "status": status_text(r),
                        "joined": (r.get("Bevetel_datum") or "").strip()})
    return out


def overview(p: Project) -> list[dict[str, Any]]:
    """Per session: animals with ladder / hot-plate results and how much of the review is still open."""
    subs = review.subjects(p)
    out = []
    for s in p.sessions:
        row = {"session": s.key, "name": s.name, "letra": 0, "hotpad": 0, "open_events": 0, "reviewed": 0}
        animals = {"letra": set(), "hotpad": set()}
        for x in subs:
            if x["session"].lower() != s.key.lower():
                continue
            kind = "hotpad" if x["kind"] == "hotpad" else "letra"
            animals[kind].add(re.sub(r"_p\d+$", "", x["animal"]))
            row["open_events"] += x["open"]
            row["reviewed"] += int(x["open"] == 0 and (x["confirmed"] + x["rejected"] + x["added"]) > 0)
        summ = p.folder / "eredmenyek" / "hotpad" / s.key / "Hotpad_Osszesito.csv"
        if summ.is_file():  # the statistics read the session's summary table
            try:
                with summ.open(encoding="utf-8-sig", newline="") as fh:
                    animals["hotpad"] |= {re.sub(r"_p\d+$", "", (r.get("Egyed_ID") or "").strip())
                                          for r in csv.DictReader(fh, delimiter=";") if (r.get("Egyed_ID") or "").strip()}
            except OSError:
                pass
        row["letra"], row["hotpad"] = len(animals["letra"]), len(animals["hotpad"])
        out.append(row)
    return out


def results(p: Project) -> dict[str, Any]:
    d = p.folder / OUT_DIR
    summ = d / "osszefoglalo.json"
    if not summ.is_file():
        return {"ready": False}
    try:
        summary = json.loads(summ.read_text(encoding="utf-8"))
    except ValueError:
        summary = {}
    tests: list[dict[str, Any]] = []
    tf = d / "statisztika.csv"
    if tf.is_file():
        with tf.open(encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh, delimiter=";"):
                tests.append({k: r.get(k, "") for k in ("teszt", "osszehasonlitas", "mutato", "n_allat", "n_futas", "modszer",
                                                         "p", "q", "valtozas_median", "hatasmeret_szoveg")})
    plan: dict[str, Any] = {}
    try:
        plan = json.loads((d / "jegyzokonyv.json").read_text(encoding="utf-8")).get("plan") or {}
    except (OSError, ValueError):
        pass
    figs = sorted(x.name for x in (d / "abrak").glob("*.png")) if (d / "abrak").is_dir() else []
    pdfs = sorted(x.name for x in d.glob("jelentes_*.pdf"))
    files = sorted(x.name for x in d.glob("*.csv"))
    return {"ready": True, "folder": str(d), "summary": summary, "tests": tests, "figures": figs,
            "report": pdfs[0] if pdfs else None, "plan": plan, "files": files, "updated": time.strftime("%Y-%m-%d %H:%M", time.localtime(summ.stat().st_mtime))}


def result_file(p: Project, name: str) -> Path:
    d = (p.folder / OUT_DIR).resolve()
    f = (d / name).resolve()
    if d not in f.parents or not f.is_file() or "_bemenet" in f.parts:
        raise ValueError("Nincs ilyen eredményfájl")
    return f


class StatsRunner:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.state = ""  # "" / fut / kész / hiba
        self.message = ""
        self.log: collections.deque = collections.deque(maxlen=300)
        self.started = 0.0
        self._thread: Optional[threading.Thread] = None
        self._project: Optional[Project] = None
        self._settings: dict[str, Any] = {}
        self._plan: dict[str, Any] = {}

    def start(self, python: str, p: Project, s: dict[str, Any]) -> None:
        with self.lock:
            if self.state == "fut":
                raise RuntimeError("A statisztika már fut")
            self.state, self.message, self.started = "fut", "Számítás…", time.time()
            self.log.clear()
        comps = []
        for c in s["comparisons"]:
            comps.append({"name": c["factor"], "factor": c["factor"], "type": c["type"]})
        job = {"project": str(p.folder), "name": p.name, "sessions": s["sessions"], "color": s["color"], "facet": s["facet"],
               "use_review": s["use_review"], "comparisons": comps, "primary": s.get("primary", ""),
               "include_undecided_hotpad": bool(s.get("include_undecided_hotpad", False)),
               "approve_fallback_scale": bool(s.get("approve_fallback_scale", False))}
        if s.get("covariate"):  # journal value of every animal measured closest to each session's date
            q = next(x for x in jr.load_quantities(p) if x["key"] == s["covariate"])
            cov = {}
            for sess in p.sessions:
                if sess.key in s["sessions"] and sess.date:
                    vals = jr.nearest_values(p, q["key"], sess.date)
                    if vals:
                        cov[sess.key] = vals
            job["covariate"] = {"name": q["name"] + (f" ({q['unit']})" if q["unit"] else ""), "values": cov}
        out = p.folder / OUT_DIR
        out.mkdir(parents=True, exist_ok=True)
        self._plan = plan_state(p, s)
        note = out / "_terv_jegyzet.txt"
        if self._plan["state"] == "none":
            note.unlink(missing_ok=True)
        else:
            note.write_text(self._plan["text"], encoding="utf-8")
        job_file = out / "_feladat.json"
        job_file.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        self._project, self._settings = p, s
        self._thread = threading.Thread(target=self._run, args=([python, str(RUNNER), str(job_file)],), daemon=True)
        self._thread.start()

    def _run(self, cmd: list[str]) -> None:
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                    errors="replace", bufsize=1, env=dict(os.environ, PYTHONIOENCODING="utf-8",
                                                                          PYTHONUNBUFFERED="1", MPLBACKEND="Agg"))
            for line in proc.stdout:  # type: ignore[union-attr]
                with self.lock:
                    self.log.append(line.rstrip())
            proc.stdout.close()  # type: ignore[union-attr]
            rc = proc.wait()
        except OSError as exc:
            with self.lock:
                self.log.append(str(exc))
            rc = 1
        with self.lock:
            self.state = "kész" if rc == 0 else "hiba"
            self.message = "Kész." if rc == 0 else f"A statisztika hibával állt le (kód {rc}). A részletek a naplóban."
        self._audit(rc)

    def _audit(self, rc: int) -> None:
        from ...core import audit  # noqa: PLC0415

        p = self._project
        summ: dict[str, Any] = {}
        try:
            summ = json.loads((p.folder / OUT_DIR / "osszefoglalo.json").read_text(encoding="utf-8")) if rc == 0 else {}
        except (OSError, ValueError):
            pass
        rec = {**self._settings, "plan": self._plan, "summary": summ, "state": "kész" if rc == 0 else "hiba", "environment": audit.environment()}
        try:
            if rc == 0:
                (p.folder / OUT_DIR / "jegyzokonyv.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
            audit.log(p.folder, "statisztika", rec)
        except OSError:
            pass

    def wait(self, timeout: float = 120) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def status(self) -> dict[str, Any]:
        with self.lock:
            return {"state": self.state, "message": self.message, "log": list(self.log)[-80:],
                    "elapsed_s": round(time.time() - self.started) if self.started else 0}
