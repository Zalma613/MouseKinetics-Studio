"""The analysis engine: MouseAnalyzer's ladder and hot-plate analyses, bundled in ``mousekinetics/engine``.

The bundled copy is a pinned MouseAnalyzer release, file for file (``tools/sync_engine.py`` refreshes it and checks
its SHA-256 pin; edit MouseAnalyzer, never this copy). Its batch
scripts run as separate processes with the same Python as the studio, so they use the GPU exactly as MouseAnalyzer
does. A different MouseAnalyzer folder can still be set (e.g. a newer development version); that is optional.
"""

from __future__ import annotations

import collections
import json
import os
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from ...core import settings

PKG_DIR = Path(__file__).resolve().parents[2]
BUNDLED_DIR = PKG_DIR / "engine"
REPO_DIR = PKG_DIR.parent
REQUIRED = ("MouseTracker.py", "hotpad_engine.py", "scripts/batch_analyze.py", "scripts/analyze_hotpad_batch.py")
REQUIREMENTS_FILE = REPO_DIR / "requirements-elemzes.txt"
# import name -> pip package the analyses need beyond the studio itself
PACKAGES = {"scipy": "scipy", "pandas": "pandas", "sklearn": "scikit-learn", "joblib": "joblib", "numba": "numba",
            "torch": "torch", "torchvision": "torchvision", "ultralytics": "ultralytics"}
# also installed by the one-click install: statistics, figures and the Excel export
EXTRA_PACKAGES = {"matplotlib": "matplotlib", "statsmodels": "statsmodels", "openpyxl": "openpyxl"}


def locked_requirements() -> Optional[Path]:
    """The pinned package list of this platform (``requirements/elemzes-*.txt``), when there is one."""
    from . import provenance  # noqa: PLC0415

    name = provenance.lock_name()
    f = REPO_DIR / "requirements" / name if name else None
    return f if f is not None and f.is_file() else None


@dataclass
class Engine:
    folder: Path
    python: str
    version: str = ""
    bundled: bool = True

    def script(self, name: str) -> Path:
        return self.folder / "scripts" / name

    def to_json(self) -> dict[str, Any]:
        return {"folder": str(self.folder), "python": self.python, "version": self.version, "bundled": self.bundled}


def missing_files(folder: Path) -> list[str]:
    return [r for r in REQUIRED if not (folder / r).is_file()]


def _version(folder: Path) -> str:
    try:
        v = json.loads((folder / "engine_version.json").read_text(encoding="utf-8")).get("version", "")
        if v:
            return v
    except (OSError, ValueError):
        pass
    for name in ("CHANGELOG.md", "README.md"):
        try:
            for line in (folder / name).read_text(encoding="utf-8").splitlines():
                s = line.strip().lstrip("#").strip()
                if line.startswith("#") and s[:1].lower() == "v" and s[1:2].isdigit():
                    return s.split()[0]
        except OSError:
            continue
    return ""


def _python() -> str:
    return settings.load().get("engine_python") or sys.executable


def find_engine() -> Optional[Engine]:
    """The external folder when one is set and valid, otherwise the bundled engine."""
    ext = settings.load().get("engine_dir")
    if ext:
        p = Path(ext).expanduser()
        if p.is_dir() and not missing_files(p):
            return Engine(p.resolve(), _python(), _version(p), bundled=False)
    if BUNDLED_DIR.is_dir() and not missing_files(BUNDLED_DIR):
        return Engine(BUNDLED_DIR, _python(), _version(BUNDLED_DIR), bundled=True)
    return None


def set_engine_folder(folder: str) -> Engine:
    p = Path(folder).expanduser()
    if not p.is_dir():
        raise ValueError("A mappa nem létezik")
    miss = missing_files(p)
    if miss:
        raise ValueError("Ebben a mappában nincs MouseAnalyzer (hiányzik: " + ", ".join(miss) + ")")
    settings.save({"engine_dir": str(p.resolve())})
    return Engine(p.resolve(), _python(), _version(p), bundled=False)


def use_bundled() -> None:
    settings.save({"engine_dir": ""})


def missing_packages(python: Optional[str] = None, packages: Optional[dict[str, str]] = None) -> list[str]:
    """pip names of the packages (import name -> pip name; default: the analysis packages) the Python cannot import."""
    pk = packages or PACKAGES
    code = ("import importlib.util as u, json; "
            f"print(json.dumps([m for m in {list(pk)!r} if u.find_spec(m) is None]))")
    try:
        out = subprocess.run([python or _python(), "-c", code], capture_output=True, text=True, timeout=60, check=True)
        return [pk[m] for m in json.loads(out.stdout.strip() or "[]")]
    except (OSError, subprocess.SubprocessError, ValueError):
        return list(pk.values())


class Installer:
    """Installs the missing analysis packages with pip, in the background, with a visible log."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.state = ""  # "" / fut / kész / hiba
        self.generation = 0  # +1 after every install run: cached package checks are stale from then on
        self.log: collections.deque = collections.deque(maxlen=300)
        self._thread: Optional[threading.Thread] = None

    def start(self, python: str, packages: list[str]) -> None:
        with self.lock:
            if self.state == "fut":
                return
            self.state = "fut"
            self.log.clear()
        self._thread = threading.Thread(target=self._run, args=(python, packages), daemon=True)
        self._thread.start()

    def _run(self, python: str, packages: list[str]) -> None:
        cmd = [python, "-m", "pip", "install", "--disable-pip-version-check"]
        if os.environ.get("MKS_PIP_USER"):  # the macOS app: packages go to the user's folder, not into the signed bundle
            cmd.append("--user")
        lock = locked_requirements()
        cmd += ["-r", str(lock or REQUIREMENTS_FILE)] if (lock or REQUIREMENTS_FILE.is_file()) else packages
        with self.lock:
            self.log.append(" ".join(cmd))
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                    errors="replace", bufsize=1, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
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
            self.generation += 1

    def wait(self, timeout: float = 60) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def status(self) -> dict[str, Any]:
        with self.lock:
            return {"state": self.state, "log": list(self.log)[-60:]}


def open_folder(path: Path) -> None:
    """Show a folder in Finder / Explorer / the file manager."""
    if sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    elif os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]  # noqa: S606
    else:
        subprocess.Popen(["xdg-open", str(path)])
