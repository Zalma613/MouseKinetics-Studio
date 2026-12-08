"""Per-user settings of this computer (not of a project): e.g. where the analysis engine is.

Stored in ``~/.mousekinetics/settings.json`` (``MKS_SETTINGS_DIR`` overrides the folder, used by the tests).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def settings_file() -> Path:
    base = os.environ.get("MKS_SETTINGS_DIR")
    return Path(base) / "settings.json" if base else Path.home() / ".mousekinetics" / "settings.json"


def load() -> dict[str, Any]:
    try:
        data = json.loads(settings_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(values: dict[str, Any]) -> dict[str, Any]:
    data = load() | values
    f = settings_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data
