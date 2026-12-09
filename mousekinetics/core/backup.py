"""Automatic backup of the open project into a second folder.

Setting it up is optional: without a chosen folder the backup goes to the computer's Documents folder
(``Documents/MouseKinetics mentés``). Each project gets its own subfolder there (``<code>_<name>``), a mirror of the
project folder:

- results, review, statistics, journal, animal table, calibration and project log are always copied;
- raw recordings (``felvetelek/``) only when "videók is" is on (they are large; usually there is another copy);
- nothing is ever deleted from the backup; a file that changes after it settled (older than an hour in the backup)
  keeps its earlier copy under ``_korabbi/<date>/``, so a damaged or wrongly overwritten file can be got back.

The mirror is updated a few seconds after every change made in the studio, every minute while a project is open and
every 15 seconds while an analysis runs, so each video's results are in the backup soon after the video is done.
Only new or changed files are copied.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from . import settings
from .naming import clean_part
from .project import PROJECT_FILE

BACKUP_DIR_NAME = "MouseKinetics mentés"
OLD_DIR = "_korabbi"
INFO_FILE = "_mentes.json"
VIDEO_EXT = {".mp4", ".avi", ".mov", ".mkv", ".m4v", ".wmv", ".mpg", ".mpeg"}
SKIP_DIRS = {"_bemenet", "__pycache__", ".git", OLD_DIR}
SKIP_FILES = {".DS_Store", "Thumbs.db", "desktop.ini"}
RAW_DIRS = {"felvetelek"}
SETTLE_S = 3.0  # a file still being written is copied on the next pass
KEEP_OLD_AFTER_S = 3600.0


def documents_dir() -> Path:
    """The user's Documents folder (the real one, also when the system shows it under a translated name)."""
    if sys.platform == "win32":
        try:
            import ctypes  # noqa: PLC0415
            from ctypes import wintypes  # noqa: PLC0415

            buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:  # CSIDL_PERSONAL
                return Path(buf.value)
        except (AttributeError, OSError):
            pass
        return Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Documents"
    if sys.platform.startswith("linux"):
        try:
            import subprocess  # noqa: PLC0415

            out = subprocess.run(["xdg-user-dir", "DOCUMENTS"], capture_output=True, text=True, timeout=3).stdout.strip()
            if out and Path(out).is_dir() and Path(out) != Path.home():
                return Path(out)
        except (OSError, subprocess.SubprocessError):
            pass
    return Path.home() / "Documents"


def config() -> dict[str, Any]:
    s = settings.load()
    custom = str(s.get("backup_dir") or "").strip()
    return {"enabled": bool(s.get("backup_enabled", True)), "custom": custom, "videos": bool(s.get("backup_videos", False)),
            "root": str(Path(custom).expanduser() if custom else documents_dir() / BACKUP_DIR_NAME),
            "default_root": str(documents_dir() / BACKUP_DIR_NAME)}


def project_dir(root: Path, code: str, name: str) -> Path:
    return Path(root) / f"{clean_part(code)}_{clean_part(name) or 'projekt'}"


def _wanted(rel: Path, videos: bool) -> bool:
    if any(part in SKIP_DIRS or part.startswith(".") for part in rel.parts[:-1]):
        return False
    if rel.name in SKIP_FILES or rel.name.startswith("~$"):
        return False
    if not videos and rel.parts and rel.parts[0] in RAW_DIRS and rel.suffix.lower() in VIDEO_EXT:
        return False
    return True


def sync(folder: Path, dest: Path, videos: bool = False, now: Optional[float] = None) -> dict[str, Any]:
    """Copy new and changed files of ``folder`` into ``dest``; returns counts. Never deletes anything in ``dest``."""
    folder, dest = Path(folder), Path(dest)
    if dest.resolve() == folder.resolve() or folder.resolve() in dest.resolve().parents:
        raise ValueError("a mentés nem lehet a projektmappán belül")
    now = time.time() if now is None else now
    copied = kept_old = skipped_busy = 0
    nbytes = 0
    stamp = dt.date.fromtimestamp(now).isoformat()
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            src = Path(dirpath) / fn
            rel = src.relative_to(folder)
            if not _wanted(rel, videos) or src.is_symlink():
                continue
            try:
                st = src.stat()
            except OSError:
                continue
            if now - st.st_mtime < SETTLE_S:
                skipped_busy += 1
                continue
            dst = dest / rel
            try:
                dsts = dst.stat()
            except OSError:
                dsts = None
            if dsts is not None and dsts.st_size == st.st_size and int(dsts.st_mtime) == int(st.st_mtime):
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dsts is not None and now - dsts.st_mtime > KEEP_OLD_AFTER_S:
                old = dest / OLD_DIR / stamp / rel
                old.parent.mkdir(parents=True, exist_ok=True)
                if not old.exists():
                    shutil.move(str(dst), str(old))
                    kept_old += 1
            tmp = dst.with_name(dst.name + ".mentes_tmp")
            try:
                shutil.copy2(src, tmp)
                os.replace(tmp, dst)
            except OSError:
                tmp.unlink(missing_ok=True)
                raise
            copied += 1
            nbytes += st.st_size
    return {"copied": copied, "bytes": nbytes, "kept_old": kept_old, "busy": skipped_busy}


def write_info(dest: Path, folder: Path, name: str, code: str, result: dict[str, Any]) -> None:
    info = {"project": name, "code": code, "source": str(folder), "last": dt.datetime.now().isoformat(timespec="seconds"),
            "last_copied": result.get("copied", 0)}
    (Path(dest) / INFO_FILE).write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")


def read_info(dest: Path) -> dict[str, Any]:
    try:
        data = json.loads((Path(dest) / INFO_FILE).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def list_backups(root: Path) -> list[dict[str, Any]]:
    root = Path(root)
    out = []
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir()):
        if d.is_dir() and (d / PROJECT_FILE).is_file():
            info = read_info(d)
            out.append({"folder": str(d), "name": info.get("project", d.name), "code": info.get("code", ""),
                        "last": info.get("last", ""), "source": info.get("source", ""),
                        "old_versions": sorted(p.name for p in (d / OLD_DIR).iterdir()) if (d / OLD_DIR).is_dir() else []})
    return out


def restore(backup: Path, target: Path) -> int:
    """Copy a backup (without its earlier versions) into a new, empty folder; returns the number of files."""
    backup, target = Path(backup), Path(target)
    if not (backup / PROJECT_FILE).is_file():
        raise ValueError("ebben a mappában nincs mentett projekt")
    if target.exists() and any(target.iterdir()):
        raise ValueError("a visszaállítás egy új, üres mappába történik – ez a mappa nem üres")
    n = 0
    for dirpath, dirnames, filenames in os.walk(backup):
        dirnames[:] = [d for d in dirnames if d != OLD_DIR]
        for fn in filenames:
            if fn == INFO_FILE or fn.endswith(".mentes_tmp"):
                continue
            src = Path(dirpath) / fn
            dst = target / src.relative_to(backup)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            n += 1
    return n


class BackupService:
    """Keeps the open project's backup up to date in a background thread."""

    PERIOD_S = 60.0
    BUSY_PERIOD_S = 15.0
    QUIET_S = 3.0

    def __init__(self, get_project: Callable[[], Any], busy: Callable[[], bool] = lambda: False) -> None:
        self.get_project = get_project
        self.busy = busy
        self.lock = threading.Lock()
        self.dirty_at: Optional[float] = None
        self.last: dict[str, Any] = {}
        self.last_t = 0.0
        self.error = ""
        self.running = False
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._sync_lock = threading.Lock()  # one copy pass at a time (timer and button)

    def start(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="mks-backup", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def touch(self) -> None:
        with self.lock:
            self.dirty_at = time.monotonic()

    def run_now(self) -> dict[str, Any]:
        p = self.get_project()
        if p is None:
            raise ValueError("nincs megnyitott projekt")
        cfg = config()
        dest = project_dir(Path(cfg["root"]), p.code, p.name)
        with self._sync_lock:
            return self._run(p, cfg, dest)

    def _run(self, p: Any, cfg: dict[str, Any], dest: Path) -> dict[str, Any]:
        with self.lock:
            self.running = True
        try:
            dest.mkdir(parents=True, exist_ok=True)
            res = sync(p.folder, dest, cfg["videos"])
            write_info(dest, p.folder, p.name, p.code, res)
            with self.lock:
                self.last = {**res, "time": dt.datetime.now().isoformat(timespec="seconds"), "folder": str(dest),
                             "project": str(p.folder)}
                self.last_t, self.error = time.monotonic(), ""
            return self.last
        except (OSError, ValueError) as exc:
            with self.lock:
                self.error = str(exc)
                self.last_t = time.monotonic()
            raise
        finally:
            with self.lock:
                self.running = False

    def status(self) -> dict[str, Any]:
        with self.lock:
            return {"last": dict(self.last), "error": self.error, "running": self.running, **config()}

    def _due(self) -> bool:
        now = time.monotonic()
        with self.lock:
            dirty = self.dirty_at is not None and now - self.dirty_at >= self.QUIET_S
            if dirty:
                self.dirty_at = None
            since = now - self.last_t
        period = self.BUSY_PERIOD_S if self.busy() else self.PERIOD_S
        return dirty or since >= period

    def _loop(self) -> None:
        while not self._stop.wait(1.0):
            try:
                if not config()["enabled"] or self.get_project() is None or not self._due():
                    continue
                self.run_now()
            except (OSError, ValueError):
                continue  # the error is shown on the page; the next pass tries again
