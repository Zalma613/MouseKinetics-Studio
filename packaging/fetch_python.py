"""Download a relocatable CPython build (astral-sh/python-build-standalone) for the installers.

    python packaging/fetch_python.py <triple> <dest folder>     e.g. aarch64-apple-darwin, x86_64-pc-windows-msvc

Extracts the ``install_only`` archive of the newest CPython 3.11 build into ``<dest>/python``.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tarfile
import urllib.request
from pathlib import Path

API = "https://api.github.com/repos/astral-sh/python-build-standalone/releases?per_page=5"


def main() -> int:
    triple, dest = sys.argv[1], Path(sys.argv[2])
    req = urllib.request.Request(API, headers={"Accept": "application/vnd.github+json"})
    tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if tok:
        req.add_header("Authorization", f"Bearer {tok}")
    with urllib.request.urlopen(req) as r:  # noqa: S310 - fixed https URL
        releases = json.load(r)
    pat = re.compile(rf"^cpython-3\.11\.\d+\+\d+-{re.escape(triple)}-install_only\.tar\.gz$")
    for rel in releases:
        for a in rel.get("assets", []):
            if pat.match(a["name"]):
                print("letöltés:", a["name"], flush=True)
                arc = dest / a["name"]
                dest.mkdir(parents=True, exist_ok=True)
                urllib.request.urlretrieve(a["browser_download_url"], arc)  # noqa: S310
                with tarfile.open(arc) as t:
                    t.extractall(dest, filter="data") if sys.version_info >= (3, 12) else t.extractall(dest)  # noqa: S202
                arc.unlink()
                return 0
    print("nem található megfelelő Python-csomag", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
