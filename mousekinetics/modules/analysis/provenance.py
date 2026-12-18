"""What an analysis ran on: model hashes, package versions, device and determinism, for the analysis record.

The record (``_jegyzokonyv_*.json`` next to the results and the jegyzokonyv.jsonl event) says which model weights,
which torch/ultralytics/opencv versions and which GPU produced the numbers, and whether the run was deterministic,
so a result can be reproduced or a difference between two runs explained.
"""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from ...core import settings

RUNNER = Path(__file__).with_name("run_deterministic.py")
SEED = 2026
MODEL_SUFFIXES = (".pt", ".joblib", ".npz", ".json")
_HASHES: dict[tuple[str, int, int], str] = {}
_PROBES: dict[str, dict[str, Any]] = {}


def deterministic() -> bool:
    """Deterministic analysis is on unless the user turned it off in the settings (``deterministic_analysis``)."""
    return bool(settings.load().get("deterministic_analysis", True))


def env(extra: Optional[dict[str, str]] = None) -> dict[str, str]:
    """Environment additions of a deterministic run (hash seed, fixed cuBLAS workspace, the seed)."""
    return {"PYTHONHASHSEED": "0", "CUBLAS_WORKSPACE_CONFIG": ":4096:8", "MKS_SEED": str(SEED), **(extra or {})}


def wrap(cmd: list[str]) -> list[str]:
    """``[python, script, …]`` -> ``[python, run_deterministic.py, script, …]``."""
    return [cmd[0], str(RUNNER), *cmd[1:]]


def file_sha256(path: Path) -> str:
    st = path.stat()
    key = (str(path), st.st_size, st.st_mtime_ns)
    if key not in _HASHES:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        _HASHES[key] = h.hexdigest()
    return _HASHES[key]


def model_hashes(engine_folder: Path) -> dict[str, str]:
    """SHA-256 of every model file in the engine's ``assets`` folder (pose weights, classifiers, ladder model)."""
    out: dict[str, str] = {}
    try:
        files = sorted((Path(engine_folder) / "assets").iterdir())
    except OSError:
        return out
    for f in files:
        if f.is_file() and f.suffix.lower() in MODEL_SUFFIXES:
            try:
                out[f.name] = file_sha256(f)
            except OSError:
                out[f.name] = ""
    return out


def runtime_probe(python: str) -> dict[str, Any]:
    """Package versions and device of the Python that runs the engine (asked once per Python)."""
    if python not in _PROBES:
        try:
            r = subprocess.run([python, str(RUNNER), "--probe"], capture_output=True, text=True, timeout=120, check=True)
            info = json.loads(r.stdout.strip().splitlines()[-1])
        except (OSError, subprocess.SubprocessError, ValueError, IndexError) as exc:
            info = {"error": f"{type(exc).__name__}: {exc}"[:200], "python": "", "platform": f"{platform.system()} {platform.machine()}"}
        _PROBES[python] = info
    return dict(_PROBES[python])


def lock_name() -> str:
    """Name of the pinned requirements file this platform installs from (``requirements/elemzes-*.txt``), or ''."""
    mach = platform.machine().lower()
    if sys.platform == "darwin" and mach in ("arm64", "aarch64"):
        return "elemzes-macos-arm64.txt"
    if sys.platform.startswith("win"):
        return "elemzes-windows.txt"
    return ""


def record(engine_folder: Path, python: str, on: Optional[bool] = None) -> dict[str, Any]:
    """The ``runtime`` block of an analysis record."""
    det = deterministic() if on is None else on
    return {**runtime_probe(python), "models": model_hashes(engine_folder), "deterministic": det,
            "seed": SEED if det else None, "lock": lock_name()}
