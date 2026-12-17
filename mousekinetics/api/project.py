"""Project endpoints: open, create, quick analysis, home page summary, settings and the animal table."""

from __future__ import annotations

import datetime as dt
import io
from pathlib import Path
from typing import Any, Callable

from fastapi import HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..core import audit, integrity
from ..core.animals import (
    BASE_COLUMNS,
    TEMPLATE_COLUMNS,
    active_on,
    included,
    parse_animals,
    template_rows,
    write_animals,
)
from ..core.animals import status as animal_status
from ..core.naming import clean_part
from ..core.project import (
    ANIMALS_FILE,
    CALIB_DIR,
    Project,
    create_project,
    create_quick_project,
    discover_projects,
    init_existing_project,
    open_project,
    promote_quick,
    remember_project,
    update_settings,
)
from ..modules.analysis import inventory as ana_inv
from ..modules.review import review
from .analysis import AnalysisApi
from .base import ApiArea
from .context import AppContext
from .record import RecordApi


class SessionIn(BaseModel):
    name: str = ""
    date: str = ""


class OpenReq(BaseModel):
    folder: str


class SettingsReq(BaseModel):
    name: str = Field(default="", max_length=120)
    code: str = Field(default="", max_length=24)
    tests: list[str] = Field(default_factory=list)
    sessions: list[SessionIn] = Field(default_factory=list)


class CreateReq(SettingsReq):
    folder: str


class PromoteReq(BaseModel):
    name: str = Field(default="", max_length=120)
    code: str = Field(default="", max_length=24)


class AnimalsReq(BaseModel):
    csv_text: str


class AddAnimalReq(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    group: str = ""
    joined: str = ""


class ProjectApi(ApiArea):
    def __init__(self, ctx: AppContext, analysis: AnalysisApi, record: RecordApi, start_backup: Callable[[], None]) -> None:
        self._analysis = analysis
        self._record = record
        self._start_backup = start_backup
        super().__init__(ctx)

    def register(self) -> None:
        self.route("/api/projects/discover", self.projects_discover, "GET")
        self.route("/api/project/open", self.project_open, "POST")
        self.route("/api/project/adopt", self.project_adopt, "POST")
        self.route("/api/project/create", self.project_create, "POST")
        self.route("/api/quick/start", self.quick_start, "POST")
        self.route("/api/quick/promote", self.quick_promote, "POST")
        self.route("/api/project", self.project_get, "GET")
        self.route("/api/project/current", self.project_current, "GET")
        self.route("/api/project/integrity", self.project_integrity, "GET")
        self.route("/api/home/summary", self.home_summary, "GET")
        self.route("/api/home/matrix", self.home_matrix, "GET")
        self.route("/api/project/settings", self.project_settings, "PUT")
        self.route("/api/project/animals", self.animals_put, "PUT")
        self.route("/api/project/animals/add", self.animals_add, "POST")
        self.route("/api/templates/animals.csv", self.animals_template, "GET")

    def projects_discover(self) -> dict[str, Any]:
        return {"projects": discover_projects()}

    def project_open(self, req: OpenReq) -> dict[str, Any]:
        try:
            p = open_project(Path(req.folder))
        except (FileNotFoundError, ValueError) as exc:
            raise self.ctx.bad(exc) from exc
        self._record.release_camera()  # a running camera records into the previous project's folder
        with self.ctx.lock:
            self.ctx.state["project"] = p
            self._record.selection.update({"animal": "", "test": "", "session": ""})
        remember_project(p.folder)
        self._start_backup()
        return self.ctx.project_json(p)

    def project_adopt(self, req: OpenReq) -> dict[str, Any]:
        try:
            p = init_existing_project(Path(req.folder))
        except (FileNotFoundError, FileExistsError, OSError, ValueError) as exc:
            raise self.ctx.bad(exc) from exc
        self._record.release_camera()
        with self.ctx.lock:
            self.ctx.state["project"] = p
            self._record.selection.update({"animal": "", "test": "", "session": ""})
        remember_project(p.folder)
        self._start_backup()
        audit.log(p.folder, "projekt", {"name": p.name, "code": p.code, "tests": list(p.tests),
                                        "sessions": [s.key for s in p.sessions], "environment": audit.environment()})
        return self.ctx.project_json(p)

    def project_create(self, req: CreateReq) -> dict[str, Any]:
        if not req.folder.strip():
            raise HTTPException(status_code=400, detail="Add meg a mappát")
        try:
            p = create_project(Path(req.folder.strip()), req.name, req.code, req.tests, [s.model_dump() for s in req.sessions])
        except (FileExistsError, OSError, ValueError) as exc:
            raise self.ctx.bad(exc) from exc
        self._record.release_camera()  # a running camera records into the previous project's folder
        with self.ctx.lock:
            self.ctx.state["project"] = p
            self._record.selection.update({"animal": "", "test": "", "session": ""})
        remember_project(p.folder)
        self._start_backup()
        audit.log(p.folder, "projekt", {"name": p.name, "code": p.code, "tests": list(p.tests),
                                        "sessions": [s.key for s in p.sessions], "environment": audit.environment()})
        return self.ctx.project_json(p)

    def quick_start(self) -> dict[str, Any]:
        """Analyse one video without a project: a hidden, throw-away project folder is made on the spot."""
        with self.ctx.lock:
            cur = self.ctx.state["project"]
        if cur is not None:
            if cur.quick:
                return self.ctx.project_json(cur)
            raise HTTPException(status_code=409, detail="Már meg van nyitva egy projekt")
        try:
            p = create_quick_project()
        except (FileExistsError, OSError, ValueError) as exc:
            raise self.ctx.bad(exc) from exc
        self._record.release_camera()
        with self.ctx.lock:
            self.ctx.state["project"] = p
            self._record.selection.update({"animal": "", "test": "", "session": ""})
        return self.ctx.project_json(p)  # not remembered, not backed up: it is not a project unless the user keeps it

    def quick_promote(self, req: PromoteReq) -> dict[str, Any]:
        """The user decided to keep the quick analysis as a project (it stays in its folder)."""
        p = self.ctx.project()
        if not p.quick:
            raise HTTPException(status_code=409, detail="Ez már egy projekt")
        old = p.code
        code = clean_part(req.code or req.name)[:8].upper() or "EXP1"
        try:
            promote_quick(p, req.name or p.name, code)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        state = ana_inv.load_state(p)  # videos identified under the quick code now belong to the new code
        for entry in state["identified"].values():
            if str(entry.get("code", "")).upper() == old.upper():
                entry["code"] = p.code
        ana_inv.save_state(p, state)
        remember_project(p.folder)
        self._start_backup()
        audit.log(p.folder, "projekt", {"name": p.name, "code": p.code, "tests": list(p.tests),
                                        "sessions": [s.key for s in p.sessions], "environment": audit.environment()})
        return self.ctx.project_json(p)

    def project_get(self) -> dict[str, Any]:
        return self.ctx.project_json(self.ctx.project())

    def project_current(self) -> dict[str, Any]:
        """Like project_get, but 200 with open=false when no project is open (the page asks this on every load)."""
        p = self.ctx.current_project()
        return {"open": p is not None, "project": self.ctx.project_json(p) if p is not None else None}

    def _subject_is_reviewed(self, s: dict[str, Any]) -> bool:
        if s.get("open", 0) > 0:
            return False
        if (s.get("confirmed", 0) + s.get("rejected", 0) + s.get("added", 0)) > 0:
            return True
        if s.get("found", 0) > 0:
            return True
        folder = s.get("folder")
        return bool(folder and (Path(folder) / review.REVIEW_FILE).is_file())

    def project_integrity(self) -> dict[str, Any]:
        return {"issues": integrity.check(self.ctx.project())}

    def home_summary(self) -> dict[str, Any]:
        with self.ctx.lock:
            p = self.ctx.state["project"]
        if p is None:
            return {
                "open": False, "animals": 0, "recordings": 0, "analyzed": 0,
                "reviewed": 0, "unreviewed": 0, "calibrations": 0, "active_jobs": 0, "steps": {},
            }
        _, rows = p.animals()
        animals_n = len(included(rows))
        items = ana_inv.scan(p)
        counts = ana_inv.status_counts(items)
        rec_n = counts["total"]
        ana_n = counts["analysed"]
        cal_dir = p.folder / CALIB_DIR
        calibs = len(list(cal_dir.glob("*.json"))) if cal_dir.is_dir() else 0
        rev_subs = review.subjects(p)
        rev_n = sum(1 for s in rev_subs if self._subject_is_reviewed(s))
        active_jobs = sum(1 for j in self._analysis.jobs.status()["jobs"] if j["state"] in ("sorban", "fut"))
        stats_ready = (p.folder / "statisztika" / "osszefoglalo.json").is_file()
        export_ready = (p.folder / "export" / "export.json").is_file()
        journal_ready = (p.folder / "naplo.csv").is_file()
        audit_ready = (p.folder / "jegyzokonyv.jsonl").is_file()
        steps = {
            "projekt": "done" if animals_n > 0 else "",
            "elokeszites": "done" if (rec_n > 0 or calibs > 0 or ana_n > 0) else "",
            "felvetel": "done" if (rec_n > 0 or ana_n > 0) else "",
            "kalibracio": "done" if calibs > 0 else "optional",
            "elemzes": self._step_state(ana_n, rec_n),
            "atnezes": self._step_state(rev_n, len(rev_subs)),
            "statisztika": "done" if stats_ready else "",
            "naplo": "done" if journal_ready else "",
            "export": "done" if export_ready else "",
            "jegyzokonyv": "done" if audit_ready else "",
        }
        return {
            "open": True,
            "animals": animals_n,
            "recordings": rec_n,
            "analyzed": ana_n,
            "reviewed": rev_n,
            "unreviewed": len(rev_subs) - rev_n,
            "review_total": len(rev_subs),
            "counts": counts,
            "calibrations": calibs,
            "active_jobs": active_jobs,
            "steps": steps,
        }

    @staticmethod
    def _step_state(done: int, total: int) -> str:
        """A step is done only when everything expected is; otherwise it is partial."""
        if total > 0 and done >= total:
            return "done"
        return "partial" if done > 0 else ""

    def progress_matrix(self, p: Project) -> dict[str, Any]:
        _, raw_rows = p.animals()
        rows = included(raw_rows)
        items = ana_inv.scan(p)
        rev_subs = review.subjects(p)

        def _sess_key(val: str) -> str:
            s = p.session(val)
            return s.key if s is not None else clean_part(val)

        rec_status: dict[tuple[str, str, str], str] = {}
        for it in items:
            aid = str(it.get("animal") or "").upper()
            test = str(it.get("test") or "")
            skey = _sess_key(str(it.get("session") or ""))
            if not (aid and test and skey):
                continue
            k = (aid, test, skey)
            cur = rec_status.get(k)
            stt = it.get("status")
            if stt == "nem állat":
                continue
            # a result whose source video is unknown or different is not counted as analysed
            st = ("analyzed" if stt == "elemezve"
                  else "source" if stt in ("forrás ismeretlen", "eltérő forrás") else "recorded")
            rank = {"": 0, "recorded": 1, "source": 2, "analyzed": 3}
            if rank[st] > rank.get(cur or "", 0):
                rec_status[k] = st

        rev_info: dict[tuple[str, str, str], tuple[bool, str]] = {}
        for sub in rev_subs:
            k = (str(sub["animal"]).upper(), str(sub["test"]), _sess_key(str(sub["session"])))
            prev_done, prev_folder = rev_info.get(k, (False, ""))
            done = prev_done or self._subject_is_reviewed(sub)
            folder = prev_folder or str(sub.get("folder") or "")
            rev_info[k] = (done, folder)

        animals_out: list[dict[str, Any]] = []
        totals: dict[str, dict[str, int]] = {
            t: {"total": 0, "recorded": 0, "analyzed": 0, "reviewed": 0, "source": 0}
            for t in p.tests
        }
        for r in rows:
            aid = r["Egyed_ID"]
            cells: dict[str, dict[str, dict[str, str]]] = {}
            for test in p.tests:
                test_cells: dict[str, dict[str, str]] = {}
                for s in p.sessions:
                    if s.date and not active_on(r, s.date):
                        test_cells[s.key] = {"state": "inactive", "folder": ""}
                        continue
                    k = (aid.upper(), test, s.key)
                    rev_done, folder = rev_info.get(k, (False, ""))
                    r_st = rec_status.get(k, "")
                    if rev_done:
                        cell_state = "reviewed"
                    elif r_st == "analyzed":
                        cell_state = "analyzed"
                    elif r_st == "source" or folder:
                        cell_state = "source"  # a result exists, but not from a checked video
                    elif r_st == "recorded":
                        cell_state = "recorded"
                    else:
                        cell_state = "missing"
                    test_cells[s.key] = {"state": cell_state, "folder": folder}
                    totals[test]["total"] += 1
                    if cell_state == "source":
                        totals[test]["source"] += 1
                    if cell_state in ("recorded", "analyzed", "reviewed", "source"):
                        totals[test]["recorded"] += 1
                    if cell_state in ("analyzed", "reviewed"):
                        totals[test]["analyzed"] += 1
                    if cell_state == "reviewed":
                        totals[test]["reviewed"] += 1
                cells[test] = test_cells
            animals_out.append({"id": aid, "group": r.get("Csoport", ""), "cells": cells})

        return {
            "tests": list(p.tests),
            "sessions": [{"key": s.key, "name": s.name, "date": s.date} for s in p.sessions],
            "animals": animals_out,
            "totals": totals,
        }

    def home_matrix(self) -> dict[str, Any]:
        return self.progress_matrix(self.ctx.project())

    def project_settings(self, req: SettingsReq) -> dict[str, Any]:
        p = self.ctx.project()
        try:
            update_settings(p, req.name, req.code, req.tests, [s.model_dump() for s in req.sessions])
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        return self.ctx.project_json(p)

    def animals_put(self, req: AnimalsReq) -> dict[str, Any]:
        p = self.ctx.project()
        try:
            cols, rows = parse_animals(req.csv_text)
        except ValueError as exc:
            raise self.ctx.bad(exc) from exc
        old = {r["Egyed_ID"]: r for r in p.animals()[1]} if (p.folder / ANIMALS_FILE).is_file() else {}
        write_animals(p.folder / ANIMALS_FILE, cols, rows)
        for r in rows:  # life events go into the project log
            before = old.get(r["Egyed_ID"])
            key = (animal_status(r), r.get("Allapot_datum", ""), r.get("Allapot_ok", ""))
            if before is None and old:
                audit.log(p.folder, "allat", {"animal": r["Egyed_ID"], "event": "uj", "group": r.get("Csoport", ""),
                                              "date": r.get("Bevetel_datum", "")}, key=f"uj-{r['Egyed_ID']}")
            elif before is not None and key != (animal_status(before), before.get("Allapot_datum", ""), before.get("Allapot_ok", "")):
                audit.log(p.folder, "allat", {"animal": r["Egyed_ID"], "event": key[0], "date": key[1], "reason": key[2]},
                          key=f"st-{r['Egyed_ID']}")
        return self.ctx.project_json(p)

    def animals_add(self, req: AddAnimalReq) -> dict[str, Any]:
        """Add one animal (e.g. its card was shown during recording but it is not in the table yet)."""
        p = self.ctx.project()
        cols, rows = p.animals() if (p.folder / ANIMALS_FILE).is_file() else (list(BASE_COLUMNS), [])
        aid = clean_part(req.id)
        if not aid:
            raise HTTPException(status_code=400, detail="Érvénytelen azonosító")
        if any(r["Egyed_ID"].upper() == aid.upper() for r in rows):
            raise HTTPException(status_code=409, detail=f"{aid} már szerepel az állattáblában")
        row = {c: "" for c in cols}
        row.update({"Egyed_ID": aid, "Csoport": req.group.strip(), "Bevon": "igen",
                    "Bevetel_datum": req.joined or dt.date.today().isoformat()})
        cols = list(dict.fromkeys(list(cols) + ["Csoport", "Bevon", "Bevetel_datum"]))
        write_animals(p.folder / ANIMALS_FILE, cols, rows + [row])
        audit.log(p.folder, "allat", {"animal": aid, "event": "uj", "group": row["Csoport"], "date": row["Bevetel_datum"]})
        return self.ctx.project_json(p)

    def animals_template(self, groups: int = 2, per_group: int = 5) -> Response:
        groups = max(1, min(groups, 26))
        per_group = max(1, min(per_group, 200))
        buf = io.StringIO()
        buf.write(";".join(TEMPLATE_COLUMNS) + "\n")
        for r in template_rows(groups, per_group):
            buf.write(";".join(r[c] for c in TEMPLATE_COLUMNS) + "\n")
        return Response(content=("﻿" + buf.getvalue()).encode("utf-8"), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="allatok_minta.csv"'})
