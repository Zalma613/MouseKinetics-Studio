"""Resuming an analysis that was cut short (app closed, crash, power cut, engine error).

When a job starts it writes ``_folyamatban.json`` into its results folder with the videos it was given; the file is
removed when the job finishes. A marker left behind therefore means an interrupted run. The engine opens one
``Egyed_<ID>…`` folder per video, so every folder with a table in it, except the newest one (which may have been
cut off in the middle), counts as finished; resuming runs only the videos without one.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ...core.fsutil import atomic_write_text
from .inventory import RESULTS_DIR, staged_stem

MARKER = "_folyamatban.json"


def write_marker(out_dir: Path, kind: str, test: str, session: str, options: dict[str, Any], videos: list[dict[str, Any]]) -> None:
    data = {"kind": kind, "test": test, "session": session, "options": options,
            "videos": [{"path": str(v["path"]), "animal": v["animal"], "trial": int(v.get("trial", 1))} for v in videos]}
    atomic_write_text(out_dir / MARKER, json.dumps(data, ensure_ascii=False, indent=2))


def clear_marker(out_dir: Path) -> None:
    try:
        (out_dir / MARKER).unlink()
    except OSError:
        pass


def _finished_stems(out_dir: Path) -> set[str]:
    folders = [f for f in out_dir.iterdir() if f.is_dir() and f.name.startswith("Egyed_")] if out_dir.is_dir() else []
    folders.sort(key=lambda f: f.stat().st_mtime)
    done = set()
    for f in folders[:-1]:  # the newest folder may be incomplete
        if any(f.glob("*.csv")):
            name = f.name[len("Egyed_"):]
            for suffix in ("_eredmenyek", "_hotpad"):
                if name.endswith(suffix):
                    done.add(name[: -len(suffix)])
    return done


def interrupted(project_folder: Path, active_dirs: set[Path]) -> list[dict[str, Any]]:
    """Runs with a marker that no queued or running job is working on, with the videos still to do."""
    base = project_folder / RESULTS_DIR
    out: list[dict[str, Any]] = []
    for marker in sorted(base.glob(f"*/*/{MARKER}")) if base.is_dir() else []:
        out_dir = marker.parent
        if out_dir in active_dirs:
            continue
        try:
            data = json.loads(marker.read_text(encoding="utf-8"))
            videos = list(data["videos"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        done = _finished_stems(out_dir)
        left = [v for v in videos if staged_stem(v["animal"], int(v.get("trial", 1))) not in done and Path(v["path"]).is_file()]
        out.append({"out_dir": str(out_dir), "test": data.get("test", ""), "session": data.get("session", ""),
                    "kind": data.get("kind", ""), "options": data.get("options") or {}, "total": len(videos),
                    "done": len(videos) - len([v for v in videos if staged_stem(v["animal"], int(v.get("trial", 1))) not in done]),
                    "videos": left})
    return out
