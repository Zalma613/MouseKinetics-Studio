"""Fail if a built package contains a path into the build machine's home folder.

    python packaging/check_paths.py <package folder> <home folder> [<allowed prefix> ...]

Paths that point into one of the allowed prefixes (the build output itself) are fine; anything else under the home
folder (e.g. a developer's project folder recorded in a model file or in pip metadata) would be published with the
download, so the build stops.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

NUL = bytes(1)


def main() -> int:
    root, home = Path(sys.argv[1]), sys.argv[2].rstrip("/").encode()
    allowed = [a.rstrip("/").encode() for a in sys.argv[3:]]
    bad: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in ("__pycache__", "bin")]
        for name in filenames:
            f = Path(dirpath) / name
            try:
                data = f.read_bytes()
            except OSError:
                continue
            start = 0
            while (i := data.find(home + b"/", start)) != -1:
                start = i + 1
                if not any(data.startswith(a, i) for a in allowed):
                    snippet = data[i:i + 80].split(NUL)[0].decode(errors="replace")
                    bad.append(f"{f.relative_to(root)}: {snippet}")
                    break
    for b in bad[:20]:
        print("saját útvonal a csomagban:", b, file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
