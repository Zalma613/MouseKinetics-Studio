"""Backup endpoints: state, settings, copy now and restore."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import HTTPException
from pydantic import BaseModel

from ..core import audit
from ..core import backup as bk
from ..core import settings as ana_settings
from ..core.project import (
    open_project,
)
from .base import ApiArea
from .context import AppContext
from .record import RecordApi


class BackupSettingsReq(BaseModel):
    folder: Optional[str] = None  # "" = back to the default (Documents)
    enabled: Optional[bool] = None
    videos: Optional[bool] = None


class RestoreReq(BaseModel):
    backup: str
    target: str


class BackupApi(ApiArea):
    def __init__(self, ctx: AppContext, backup: bk.BackupService, record: RecordApi, start_backup: Callable[[], None]) -> None:
        self._backup = backup
        self._record = record
        self._start_backup = start_backup
        super().__init__(ctx)

    def register(self) -> None:
        self.route("/api/backup", self.backup_state, "GET")
        self.route("/api/backup/settings", self.backup_settings, "PUT")
        self.route("/api/backup/run", self.backup_run, "POST")
        self.route("/api/backup/restore", self.backup_restore, "POST")

    def backup_state(self) -> dict[str, Any]:
        st = self._backup.status()
        p = self.ctx.current_project()
        st["this_project"] = str(bk.project_dir(Path(st["root"]), p.code, p.name)) if p else ""
        st["backups"] = bk.list_backups(Path(st["root"]))
        return st

    def backup_settings(self, req: BackupSettingsReq) -> dict[str, Any]:
        vals: dict[str, Any] = {}
        if req.folder is not None:
            f = req.folder.strip()
            if f:
                path = Path(f).expanduser()
                p = self.ctx.current_project()
                if p is not None and (path.resolve() == p.folder or p.folder in path.resolve().parents):
                    raise HTTPException(status_code=400, detail="A mentés nem lehet a projektmappán belül")
                if not path.is_absolute():
                    raise HTTPException(status_code=400, detail="Teljes elérési utat adj meg")
            vals["backup_dir"] = f
        if req.enabled is not None:
            vals["backup_enabled"] = req.enabled
        if req.videos is not None:
            vals["backup_videos"] = req.videos
        ana_settings.save(vals)
        self._backup.touch()
        return self.backup_state()

    def backup_run(self) -> dict[str, Any]:
        self.ctx.project()
        try:
            self._backup.run_now()
        except (OSError, ValueError) as exc:
            raise self.ctx.bad(exc) from exc
        return self.backup_state()

    def backup_restore(self, req: RestoreReq) -> dict[str, Any]:
        """Copy a backup into a new folder and open it there (the original folder is not touched)."""
        if not req.target.strip():
            raise HTTPException(status_code=400, detail="Add meg, hova kerüljön a visszaállított projekt")
        target = Path(req.target.strip()).expanduser()
        try:
            n = bk.restore(Path(req.backup), target)
            p = open_project(target)
        except (OSError, ValueError, FileNotFoundError) as exc:
            raise self.ctx.bad(exc) from exc
        self._record.release_camera()
        with self.ctx.lock:
            self.ctx.state["project"] = p
            self._record.selection.update({"animal": "", "test": "", "session": ""})
        audit.log(p.folder, "visszaallitas", {"from": Path(req.backup).name, "files": n})
        self._start_backup()
        return {"project": self.ctx.project_json(p), "files": n}
