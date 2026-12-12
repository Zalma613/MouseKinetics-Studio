"""The Export page: settings, the run (``run_export.py`` with the engine's Python) and the files it made."""

from __future__ import annotations

import collections
import json
import os
import subprocess
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Optional

from ...core.project import Project

OUT_DIR = "export"
RUNNER = Path(__file__).with_name("run_export.py")
PACKAGES = {"openpyxl": "openpyxl", "matplotlib": "matplotlib"}
FORMATS = ("excel", "origin", "figures")
ORIGIN_PLOTS = ("line_err", "bar_err", "box_jitter", "before_after", "raw_wide")
ORIGIN_SUMMARY = ("mean_sem", "mean_sd", "median_iqr")
ORIGIN_STATS = ("auto", "parametric", "nonparametric", "none")


def clean_origin_settings(raw: Any) -> dict[str, Any]:
    d = raw if isinstance(raw, dict) else {}
    plots = list(dict.fromkeys(p for p in d.get("plots", []) if p in ORIGIN_PLOTS)) or ["line_err"]
    summary = d.get("summary") if d.get("summary") in ORIGIN_SUMMARY else "mean_sem"
    stat_test = d.get("stat_test") if d.get("stat_test") in ORIGIN_STATS else "auto"
    return {
        "plots": plots,
        "summary": summary,
        "stat_test": stat_test,
        "include_individual": bool(d.get("include_individual", True)),
        "include_stats_table": bool(d.get("include_stats_table", True)),
        "include_script": bool(d.get("include_script", True)),
    }


def clean_settings(s: dict[str, Any]) -> dict[str, Any]:
    fmts = [f for f in s.get("formats", []) if f in FORMATS]
    figs = [f for f in s.get("figure_formats", []) if f in ("svg", "pdf", "png")] or ["svg", "pdf", "png"]
    out: dict[str, Any] = {
        "formats": fmts,
        "figure_formats": figs,
        "use_review": bool(s.get("use_review", True)),
        "width_mm": 180.0 if float(s.get("width_mm", 85)) > 120 else 85.0,
        "font_pt": max(6.0, min(12.0, float(s.get("font_pt", 8)))),
    }
    if s.get("origin") is not None:
        out["origin"] = clean_origin_settings(s.get("origin"))
    return out


def files(p: Project) -> dict[str, Any]:
    d = p.folder / OUT_DIR
    meta = d / "export.json"
    if not meta.is_file():
        return {"ready": False}
    try:
        m = json.loads(meta.read_text(encoding="utf-8"))
    except ValueError:
        return {"ready": False}
    items = []
    for rel in m.get("files", []):
        f = d / rel
        if f.is_file():
            items.append({"name": rel, "size_kb": round(f.stat().st_size / 1024, 1)})
    return {"ready": True, "folder": str(d), "files": items,
            "updated": time.strftime("%Y-%m-%d %H:%M", time.localtime(meta.stat().st_mtime))}


def bundle(p: Project) -> Path:
    """One ZIP for archiving or submission: every export file, the methods paragraph (HU / EN) and the audit log.

    Returns a temporary file; the caller removes it after sending.
    """
    from ...core import audit  # noqa: PLC0415

    info = files(p)
    if not info.get("ready") or not info.get("files"):
        raise ValueError("Még nincs elkészült export")
    d = p.folder / OUT_DIR
    fd, tmp = tempfile.mkstemp(suffix=".zip", prefix="mks_bundle_")
    os.close(fd)
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
        for item in info["files"]:
            zf.write(d / item["name"], item["name"])
        for lang in ("hu", "en"):
            try:
                zf.writestr(f"modszertan_{lang}.txt", audit.methods_text(p.folder, lang))
            except (OSError, ValueError):
                pass
        log = p.folder / audit.LOG_FILE
        if log.is_file():
            zf.write(log, audit.LOG_FILE)
    return Path(tmp)


def export_file(p: Project, name: str) -> Path:
    d = (p.folder / OUT_DIR).resolve()
    f = (d / name).resolve()
    if d not in f.parents or not f.is_file():
        raise ValueError("Nincs ilyen exportfájl")
    return f


class ExportRunner:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.state = ""
        self.message = ""
        self.log: collections.deque = collections.deque(maxlen=200)
        self._thread: Optional[threading.Thread] = None
        self._project: Optional[Project] = None
        self._settings: dict[str, Any] = {}

    def start(self, python: str, p: Project, s: dict[str, Any]) -> None:
        with self.lock:
            if self.state == "fut":
                raise RuntimeError("Az export már fut")
            self.state, self.message = "fut", "Készül…"
            self.log.clear()
        out = p.folder / OUT_DIR
        out.mkdir(parents=True, exist_ok=True)
        job = {"project": str(p.folder), "code": p.code, "sessions": [{"key": x.key, "name": x.name} for x in p.sessions], **s}
        jf = out / "_feladat.json"
        jf.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        self._project, self._settings = p, s
        self._thread = threading.Thread(target=self._run, args=([python, str(RUNNER), str(jf)],), daemon=True)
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
            self.message = "Kész." if rc == 0 else f"Az export hibával állt le (kód {rc}). A részletek a naplóban."
        from ...core import audit  # noqa: PLC0415

        try:
            n = len(files(self._project).get("files", [])) if rc == 0 else 0
            audit.log(self._project.folder, "export", {**self._settings, "files": n, "state": self.state})
        except OSError:
            pass

    def wait(self, timeout: float = 120) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def status(self) -> dict[str, Any]:
        with self.lock:
            return {"state": self.state, "message": self.message, "log": list(self.log)[-60:]}
