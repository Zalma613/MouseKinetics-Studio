"""The analysis engine: a MouseAnalyzer checkout whose batch scripts do the ladder and hot-plate analyses.

The scripts run as separate processes with the same Python as the studio (or the one set in the settings),
so they use the computer's GPU exactly as the MouseAnalyzer app does.
"""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from ...core import settings

PKG_DIR = Path(__file__).resolve().parents[2]
REQUIRED = ("MouseTracker.py", "hotpad_engine.py", "scripts/batch_analyze.py", "scripts/analyze_hotpad_batch.py")


@dataclass
class Engine:
    folder: Path
    python: str
    version: str = ""

    def script(self, name: str) -> Path:
        return self.folder / "scripts" / name

    def to_json(self) -> dict[str, Any]:
        return {"folder": str(self.folder), "python": self.python, "version": self.version}


def missing_files(folder: Path) -> list[str]:
    return [r for r in REQUIRED if not (folder / r).is_file()]


def _version(folder: Path) -> str:
    """Engine version from its changelog's first release heading (``## v1.6.12``)."""
    for name in ("CHANGELOG.md", "README.md"):
        try:
            for line in (folder / name).read_text(encoding="utf-8").splitlines():
                s = line.strip().lstrip("#").strip()
                if line.startswith("#") and s[:1].lower() == "v" and s[1:2].isdigit():
                    return s.split()[0]
        except OSError:
            continue
    return ""


def candidates() -> list[Path]:
    out: list[Path] = []
    saved = settings.load().get("engine_dir")
    if saved:
        out.append(Path(saved))
    if os.environ.get("MOUSEANALYZER_DIR"):
        out.append(Path(os.environ["MOUSEANALYZER_DIR"]))
    for base in (PKG_DIR.parent.parent, Path.cwd().parent, Path.cwd()):
        out.append(base / "MouseAnalyzer")
    return out


def find_engine() -> Optional[Engine]:
    py = settings.load().get("engine_python") or sys.executable
    for c in candidates():
        c = c.expanduser()
        if c.is_dir() and not missing_files(c):
            return Engine(c.resolve(), py, _version(c))
    return None


def set_engine_folder(folder: str) -> Engine:
    p = Path(folder).expanduser()
    if not p.is_dir():
        raise ValueError("A mappa nem létezik")
    miss = missing_files(p)
    if miss:
        raise ValueError("Ebben a mappában nincs MouseAnalyzer (hiányzik: " + ", ".join(miss) + ")")
    settings.save({"engine_dir": str(p.resolve())})
    return Engine(p.resolve(), settings.load().get("engine_python") or sys.executable, _version(p))


def open_folder(path: Path) -> None:
    """Show a folder in Finder / Explorer / the file manager."""
    if sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    elif os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]  # noqa: S606
    else:
        subprocess.Popen(["xdg-open", str(path)])
