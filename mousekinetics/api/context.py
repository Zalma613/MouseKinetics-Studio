"""State shared by the API classes: the open project and the helpers every area needs."""

from __future__ import annotations

import threading
from typing import Any, Optional

from fastapi import HTTPException

from ..core.animals import included
from ..core.project import Project, Session

REC_DIR = "felvetelek"  # recordings folder inside a project


class AppContext:
    """The open project (one per process) behind a lock, plus small request helpers."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.state: dict[str, Any] = {"project": None}
        self.device: dict[str, str] = {}

    def current_project(self) -> Optional[Project]:
        with self.lock:
            return self.state["project"]

    def project(self) -> Project:
        """The open project, or HTTP 409 when none is open."""
        p = self.current_project()
        if p is None:
            raise HTTPException(status_code=409, detail="Nincs megnyitott projekt")
        return p

    @staticmethod
    def bad(exc: Exception) -> HTTPException:
        """A 400 with the exception text (first letter capitalised)."""
        msg = str(exc)
        return HTTPException(status_code=400, detail=msg[:1].upper() + msg[1:])

    @staticmethod
    def session_or_400(p: Project, key: str) -> Session:
        s = p.session(key)
        if s is None:
            raise HTTPException(status_code=400, detail=f"Nincs ilyen mérési alkalom: {key}")
        return s

    @staticmethod
    def project_json(p: Project) -> dict[str, Any]:
        """The project as the page gets it: settings plus the animal table."""
        cols, rows = p.animals()
        return {**p.to_json(), "folder": str(p.folder), "animal_columns": cols, "animals": rows, "included": len(included(rows))}
