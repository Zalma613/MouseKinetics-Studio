#!/usr/bin/env python3
"""Runs an engine script with fixed seeds and deterministic PyTorch algorithms (``python run_deterministic.py <script> [args…]``).

The studio starts the analysis scripts through this file, so the same video gives the same events on the same
computer. It does what ``torch.use_deterministic_algorithms`` and a fixed seed allow; ``warn_only`` keeps an operation
without a deterministic version from stopping the analysis (PyTorch then prints a warning, which stays in the run log).

``python run_deterministic.py --probe`` prints, as one JSON line, the package versions and the device of this Python,
for the analysis record.

This file must stay independent of the studio package: it is run by the engine's Python, which may be another one.
"""

from __future__ import annotations

import json
import os
import platform
import random
import runpy
import sys

SEED = 2026


def seed_everything(seed: int) -> dict:
    """Fix every random generator in use and ask PyTorch for deterministic algorithms; says what could be set."""
    random.seed(seed)
    state: dict = {"seed": seed, "torch_deterministic": False}
    try:
        import numpy as np  # noqa: PLC0415

        np.random.seed(seed)
    except ImportError:
        pass
    try:
        import torch  # noqa: PLC0415
    except ImportError:
        return state
    torch.manual_seed(seed)
    try:
        torch.use_deterministic_algorithms(True, warn_only=True)
        state["torch_deterministic"] = True
    except (AttributeError, RuntimeError):
        pass
    backends = getattr(torch, "backends", None)
    cudnn = getattr(backends, "cudnn", None)
    if cudnn is not None:
        cudnn.deterministic = True
        cudnn.benchmark = False
    return state


def probe() -> dict:
    """Versions of the packages that decide the numbers, and the compute device."""
    out: dict = {"python": platform.python_version(), "platform": f"{platform.system()} {platform.machine()}"}
    for mod, key in (("torch", "torch"), ("torchvision", "torchvision"), ("ultralytics", "ultralytics"), ("cv2", "opencv"),
                     ("numpy", "numpy"), ("scipy", "scipy"), ("pandas", "pandas"), ("sklearn", "scikit-learn")):
        try:
            out[key] = __import__(mod).__version__
        except Exception:  # noqa: BLE001 - a missing or broken package is reported, never fatal
            out[key] = ""
    device, gpu = "cpu", ""
    try:
        import torch  # noqa: PLC0415

        if torch.cuda.is_available():
            device, gpu = "cuda", torch.cuda.get_device_name(0)
        elif getattr(getattr(torch, "backends", None), "mps", None) is not None and torch.backends.mps.is_available():
            device, gpu = "mps", "Apple Metal (MPS)"
    except Exception:  # noqa: BLE001 - no usable torch: the device stays "cpu"
        pass
    out["device"], out["gpu"] = device, gpu
    return out


def main(argv: list[str]) -> int:
    if argv and argv[0] == "--probe":
        print(json.dumps(probe()))
        return 0
    if not argv:
        print("usage: run_deterministic.py <script> [args...]  |  --probe", file=sys.stderr)
        return 2
    state = seed_everything(int(os.environ.get("MKS_SEED", SEED)))
    print(f"[deterministic] seed={state['seed']} torch_deterministic={state['torch_deterministic']}", flush=True)
    script = os.path.abspath(argv[0])
    sys.argv = [script, *argv[1:]]
    sys.path.insert(0, os.path.dirname(script))  # as when the script is started directly
    runpy.run_path(script, run_name="__main__")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
