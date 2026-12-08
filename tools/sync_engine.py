#!/usr/bin/env python3
"""Copy the analysis engine from a MouseAnalyzer git checkout into ``mousekinetics/engine``.

Only committed files are taken (``git show HEAD:<path>``), so local, unreleased edits in the checkout never end up
here: the bundled engine is exactly the released MouseAnalyzer. The version is read from its CHANGELOG.

    python tools/sync_engine.py ../MouseAnalyzer
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

DEST = Path(__file__).resolve().parents[1] / "mousekinetics" / "engine"
FILES = [
    "MouseTracker.py", "hotpad_engine.py", "moving_camera_engine.py", "ladder_geometry.py", "stats_engine.py",
    "scripts/batch_analyze.py", "scripts/analyze_hotpad_batch.py", "scripts/statisztika_jelentes.py",
    "assets/ladder_model.json", "assets/mouse_pose_ai.pt", "assets/hotpad_pose_ai.pt",
    "assets/hotpad_behavior_clf.joblib", "assets/hotpad_behavior_clf.npz", "LICENSE", "CHANGELOG.md",
]


def git(src: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(src), *args], check=True, capture_output=True).stdout


def version(changelog: str) -> str:
    for line in changelog.splitlines():
        s = line.strip().lstrip("#").strip()
        if line.startswith("#") and s[:1].lower() == "v" and s[1:2].isdigit():
            return s.split()[0]
    return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("source", help="MouseAnalyzer git checkout")
    a = ap.parse_args()
    src = Path(a.source).expanduser().resolve()
    commit = git(src, "rev-parse", "HEAD").decode().strip()
    for rel in FILES:
        data = git(src, "show", f"HEAD:{rel}")
        out = DEST / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
    (DEST / "scripts" / "__init__.py").touch()
    ver = version((DEST / "CHANGELOG.md").read_text(encoding="utf-8"))
    (DEST / "engine_version.json").write_text(json.dumps({"name": "MouseAnalyzer", "version": ver, "commit": commit,
                                                           "files": FILES}, indent=2) + "\n", encoding="utf-8")
    print(f"Motor frissítve: MouseAnalyzer {ver} ({commit[:7]}), {len(FILES)} fájl -> {DEST}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
