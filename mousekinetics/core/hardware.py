"""How strong this computer is, to size the analysis to it."""
from __future__ import annotations

import ctypes
import os
import sys


def ram_gb() -> float:
    """Installed memory in GB, or 0 when it cannot be found out."""
    try:
        if sys.platform == "win32":
            class _Mem(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("avail", ctypes.c_ulonglong), ("tpf", ctypes.c_ulonglong), ("apf", ctypes.c_ulonglong),
                            ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("ext", ctypes.c_ulonglong)]
            m = _Mem()
            m.length = ctypes.sizeof(_Mem)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))  # type: ignore[attr-defined]
            return m.total / 1024 ** 3
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3
    except (OSError, ValueError, AttributeError):
        return 0.0


def auto_workers(cores: int | None = None, ram: float | None = None) -> int:
    """Videos analysed side by side: about one per two cores and one per 3 GB, 1 to 6."""
    cores = cores or os.cpu_count() or 2
    ram = ram_gb() if ram is None else ram
    n = max(1, cores // 2)
    if ram > 0:
        n = min(n, max(1, int(ram // 3)))
    return max(1, min(6, n))
