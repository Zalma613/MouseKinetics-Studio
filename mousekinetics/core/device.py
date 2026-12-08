"""Compute device for the analyses: Apple Metal (MPS), NVIDIA CUDA or CPU."""

from __future__ import annotations

import importlib.util


def detect_device() -> dict[str, str]:
    if importlib.util.find_spec("torch") is None:
        return {"device": "cpu", "label": "CPU (PyTorch nincs telepítve)"}
    import torch  # noqa: PLC0415

    if torch.cuda.is_available():
        return {"device": "cuda", "label": f"NVIDIA CUDA – {torch.cuda.get_device_name(0)}"}
    mps = getattr(torch.backends, "mps", None)
    if mps is not None and mps.is_available():
        return {"device": "mps", "label": "Apple Metal (MPS)"}
    return {"device": "cpu", "label": "CPU"}
