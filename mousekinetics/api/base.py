"""Base class of the API areas."""

from __future__ import annotations

from fastapi import APIRouter

from .context import AppContext


class ApiArea:
    """One area of the HTTP API (journal, audit, ...). Subclasses fill ``self.router`` in ``register``."""

    def __init__(self, ctx: AppContext) -> None:
        self.ctx = ctx
        self.router = APIRouter()
        self.register()

    def register(self) -> None:  # pragma: no cover - overridden
        raise NotImplementedError

    def route(self, path: str, handler, *methods: str) -> None:
        self.router.add_api_route(path, handler, methods=list(methods))
