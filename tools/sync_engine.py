#!/usr/bin/env python3
"""Pin the analysis engine: copy a released MouseAnalyzer into ``mousekinetics/engine``, or verify the pin.

The bundled engine is a *pinned dependency*, not a place to edit: only committed files are taken
(``git show HEAD:<path>``), the checkout must be clean and its commit must already be on MouseAnalyzer's ``main`` (so an
unreleased experiment can never be bundled). ``engine_version.json`` records the version, the exact commit, the release
tag (when the commit has one) and the SHA-256 of every file; ``--check`` recomputes those and fails when a bundled file
was edited by hand or only partly updated.

    python tools/sync_engine.py ../MouseAnalyzer      # take the checkout's HEAD as the new pin
    python tools/sync_engine.py --check               # verify the bundled copy against its pin
"""

from __future__ import annotations

import argparse
import hashlib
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


TEXT_SUFFIXES = (".py", ".md", ".json", ".txt")


def digest(rel: str, data: bytes) -> str:
    """SHA-256 of a file; text files are hashed with LF line ends so a Windows checkout (CRLF) still matches."""
    if rel.endswith(TEXT_SUFFIXES) or Path(rel).name == "LICENSE":
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def verify(dest: Path = DEST) -> list[str]:
    """Differences between the bundled files and the pin in ``engine_version.json`` (empty list = identical)."""
    info = json.loads((dest / "engine_version.json").read_text(encoding="utf-8"))
    pinned = info.get("sha256") or {}
    problems = []
    for rel in info.get("files", []):
        f = dest / rel
        if not f.is_file():
            problems.append(f"missing: {rel}")
        elif rel not in pinned:
            problems.append(f"not pinned: {rel}")
        elif digest(rel, f.read_bytes()) != pinned[rel]:
            problems.append(f"changed: {rel}")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("source", nargs="?", help="MouseAnalyzer git checkout")
    ap.add_argument("--check", action="store_true", help="verify the bundled copy against its pin and exit")
    ap.add_argument("--allow-unmerged", action="store_true",
                    help="development only: allow a commit that is not on origin/main yet")
    a = ap.parse_args()
    if a.check:
        problems = verify()
        for p in problems:
            print(p)
        print("Bundled engine matches its pin." if not problems else "Bundled engine differs from its pin.")
        return 1 if problems else 0
    if not a.source:
        ap.error("source (MouseAnalyzer checkout) is required unless --check is given")
    src = Path(a.source).expanduser().resolve()
    if git(src, "status", "--porcelain", "--untracked-files=no").strip():
        print("The MouseAnalyzer checkout has uncommitted changes; commit or stash them first.", file=sys.stderr)
        return 1
    commit = git(src, "rev-parse", "HEAD").decode().strip()
    on_main = bool(git(src, "branch", "-r", "--contains", commit, "--list", "origin/main").strip())
    if not on_main and not a.allow_unmerged:
        print(f"Commit {commit[:7]} is not on origin/main (git fetch? merge the PR first).", file=sys.stderr)
        return 1
    tag = subprocess.run(["git", "-C", str(src), "describe", "--exact-match", "--tags", commit],
                         capture_output=True, text=True).stdout.strip()
    hashes = {}
    for rel in FILES:
        data = git(src, "show", f"HEAD:{rel}")
        out = DEST / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        hashes[rel] = digest(rel, data)
    (DEST / "scripts" / "__init__.py").touch()
    ver = version((DEST / "CHANGELOG.md").read_text(encoding="utf-8"))
    (DEST / "engine_version.json").write_text(
        json.dumps({"name": "MouseAnalyzer", "version": ver, "commit": commit, "tag": tag, "files": FILES,
                    "sha256": hashes}, indent=2) + "\n", encoding="utf-8")
    print(f"Motor frissítve: MouseAnalyzer {ver} ({commit[:7]}{', ' + tag if tag else ''}), {len(FILES)} fájl -> {DEST}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
