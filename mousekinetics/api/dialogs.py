"""Native file/folder picker endpoint."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from ..core import dialogs
from .base import ApiArea


class DialogReq(BaseModel):
    kind: str = "folder"  # folder | file
    title: str = ""
    extensions: list[str] = Field(default_factory=list)


class DialogApi(ApiArea):
    def register(self) -> None:
        self.route("/api/dialog", self.choose, "POST")

    def choose(self, req: DialogReq) -> dict[str, Any]:
        """Native folder / file picker (the browser cannot hand over a full local path)."""
        try:
            path = dialogs.choose(req.kind, req.title, req.extensions)
        except (ValueError, RuntimeError, OSError) as exc:
            raise self.ctx.bad(exc) from exc
        return {"path": path}
