"""In-app release checker, downloader, and one-click installer for MouseKinetics Studio."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

from .. import __version__
from . import settings

DEFAULT_REPO = "Zalma613/MouseKinetics-Studio"
CACHE_TTL_S = 1800.0
_ALLOWED_DOWNLOAD_PREFIX = "https://github.com/"
_CHUNK_BYTES = 128 * 1024
_VERSION_RE = re.compile(r"\d+")


def _ps_quote(value: str) -> str:
    """Wrap a literal value in single quotes for PowerShell."""
    return "'" + str(value).replace("'", "''") + "'"


def _build_windows_updater(
    upd_dir: Path,
    installer_path: Path,
    relaunch_exe: str,
    pid: int,
    powershell_exe: Optional[str] = None,
) -> tuple[list[str], int, Path]:
    """Build a hidden Windows updater script (PowerShell preferred, bounded CMD fallback)."""
    upd_dir.mkdir(parents=True, exist_ok=True)
    create_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    flags = create_group | create_no_window

    if powershell_exe is not None:
        ps_exe = powershell_exe
    else:
        ps_exe = shutil.which("powershell.exe") or ""
        if not ps_exe:
            cand = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
            if cand.is_file():
                ps_exe = str(cand)

    if ps_exe:
        script = upd_dir / "apply_update.ps1"
        ps_body = (
            "$ErrorActionPreference = 'SilentlyContinue'\r\n"
            f"$targetPid = {int(pid)}\r\n"
            "for ($i = 0; $i -lt 30; $i++) {\r\n"
            "  if (-not (Get-Process -Id $targetPid)) { break }\r\n"
            "  Start-Sleep -Milliseconds 500\r\n"
            "}\r\n"
            "if (Get-Process -Id $targetPid) {\r\n"
            "  Stop-Process -Id $targetPid -Force\r\n"
            "  Start-Sleep -Milliseconds 500\r\n"
            "}\r\n"
            f"Start-Process -FilePath {_ps_quote(str(installer_path))} "
            "-ArgumentList '/SILENT /SP- /CLOSEAPPLICATIONS /FORCECLOSEAPPLICATIONS /NORESTART' -Wait\r\n"
            f"Start-Process -FilePath {_ps_quote(str(relaunch_exe))} -ArgumentList '-m mousekinetics'\r\n"
        )
        script.write_text(ps_body, encoding="utf-8-sig")
        cmd = [
            ps_exe,
            "-NoProfile",
            "-NonInteractive",
            "-WindowStyle",
            "Hidden",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
        ]
        return cmd, flags, script

    script = upd_dir / "apply_update.cmd"
    cmd_body = (
        "@echo off\r\n"
        "setlocal\r\n"
        f"set PID={int(pid)}\r\n"
        "for /L %%i in (1,1,20) do (\r\n"
        "  tasklist /FI \"PID eq %PID%\" 2>NUL | findstr /B /R /C:\"[^ ]*  *%PID% \" >NUL || goto doinst\r\n"
        "  ping -n 2 127.0.0.1 >NUL\r\n"
        ")\r\n"
        "taskkill /PID %PID% /F >NUL 2>&1\r\n"
        "ping -n 2 127.0.0.1 >NUL\r\n"
        ":doinst\r\n"
        f"\"{installer_path}\" /SILENT /SP- /CLOSEAPPLICATIONS /FORCECLOSEAPPLICATIONS /NORESTART\r\n"
        f"start \"\" \"{relaunch_exe}\" -m mousekinetics\r\n"
    )
    script.write_text(cmd_body, encoding="utf-8")
    return ["cmd.exe", "/c", str(script)], flags, script


def parse_version(text: str) -> tuple[int, ...]:
    """Parse ``v1.9.0`` or ``1.9.0`` into a numeric comparison tuple."""
    clean = str(text or "").strip().lstrip("vV")
    nums = [int(n) for n in _VERSION_RE.findall(clean)]
    return tuple(nums) if nums else (0,)


def is_newer(latest: str, current: str) -> bool:
    """True when ``latest`` represents a strictly higher semantic version than ``current``."""
    a = parse_version(latest)
    b = parse_version(current)
    width = max(len(a), len(b))
    return a + (0,) * (width - len(a)) > b + (0,) * (width - len(b))


def detect_install_mode(
    executable: Optional[str] = None,
    platform_name: Optional[str] = None,
) -> tuple[str, Optional[Path]]:
    """Determine how this installation should apply downloaded updates."""
    plat = platform_name or sys.platform
    exe = Path(executable or sys.executable).resolve()
    if plat == "darwin":
        for par in (exe, *exe.parents):
            if par.suffix == ".app" and (par / "Contents" / "Info.plist").is_file():
                return "macos_app", par
        return "macos_dmg", None
    if plat == "win32":
        return "windows_setup", exe
    return "manual", None


def pick_asset(assets: list[dict[str, Any]], platform_name: Optional[str] = None) -> Optional[dict[str, Any]]:
    """Select the matching installer asset (``.dmg`` on macOS, ``.exe`` on Windows)."""
    plat = platform_name or sys.platform
    if plat == "darwin":
        ext = ".dmg"
    elif plat == "win32":
        ext = ".exe"
    else:
        return None
    for item in assets or []:
        name = str(item.get("name") or "")
        url = str(item.get("browser_download_url") or "")
        if name.lower().endswith(ext) and url:
            return item
    return None


def has_sha256(digest: str) -> bool:
    algo, _, want = str(digest or "").partition(":")
    return algo.lower() == "sha256" and bool(want.strip())


def verify_digest(path: Path, digest: str, required: bool = False) -> None:
    """Check the download against the release asset's ``sha256:<hex>`` digest (GitHub lists one per asset).

    With ``required`` a missing digest is an error: the file is deleted and nothing is installed.
    """
    algo, _, want = str(digest or "").partition(":")
    if not has_sha256(digest):
        if required:
            Path(path).unlink(missing_ok=True)
            raise RuntimeError("A kiadáshoz nincs ellenőrző összeg (SHA-256), ezért nem telepíthető automatikusan. Töltsd le kézzel a kiadás oldaláról")
        return
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    if h.hexdigest().lower() != want.strip().lower():
        Path(path).unlink(missing_ok=True)
        raise RuntimeError("A letöltött fájl ellenőrző összege nem egyezik (sérült vagy módosított letöltés)")


def _updates_dir() -> Path:
    return settings.settings_file().parent / "updates"


def _validate_download_url(url: str) -> None:
    if not str(url or "").startswith(_ALLOWED_DOWNLOAD_PREFIX):
        raise ValueError("Csak hivatalos GitHub kiadásból tölthető le frissítés")


class UpdateManager:
    """Thread-safe release check, streaming download, and OS-native installer launcher."""

    def __init__(
        self,
        current_version: str = __version__,
        repo: Optional[str] = None,
        on_shutdown: Optional[Callable[[], None]] = None,
        _fetch_release: Optional[Callable[[], dict[str, Any]]] = None,
        _download_fn: Optional[Callable[[str, str, int], Path]] = None,
        _install_fn: Optional[Callable[[Path], dict[str, Any]]] = None,
    ) -> None:
        self._lock = threading.Lock()
        self._current_version = current_version
        self._repo = repo or os.environ.get("MKS_UPDATE_REPO") or DEFAULT_REPO
        self._on_shutdown = on_shutdown
        self._fetch_release_fn = _fetch_release
        self._download_fn = _download_fn
        self._install_fn = _install_fn
        self._checked_mono = 0.0
        mode, _ = detect_install_mode()
        self._state: dict[str, Any] = {
            "current_version": current_version,
            "latest_version": "",
            "available": False,
            "state": "idle",
            "release_url": f"https://github.com/{self._repo}/releases/latest",
            "release_notes": "",
            "asset_name": "",
            "asset_url": "",
            "asset_size_mb": 0.0,
            "asset_bytes": 0,
            "asset_digest": "",
            "install_mode": mode,
            "can_auto_install": False,
            "progress_pct": 0,
            "downloaded_mb": 0.0,
            "total_mb": 0.0,
            "message": "",
            "error": "",
            "checked_at": "",
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            out = dict(self._state)
        out.pop("asset_bytes", None)
        return out

    def _fetch_latest_github(self) -> dict[str, Any]:
        api_url = f"https://api.github.com/repos/{self._repo}/releases/latest"
        req = urllib.request.Request(
            api_url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": f"MouseKinetics-Studio/{self._current_version}",
            },
        )
        with urllib.request.urlopen(req, timeout=8.0) as resp:  # noqa: S310 - fixed https api.github.com endpoint
            return json.loads(resp.read().decode("utf-8"))

    def check(self, force: bool = False) -> dict[str, Any]:
        with self._lock:
            if self._state["state"] in ("downloading", "installing", "restarting"):
                return dict(self._state)
            if not force and self._checked_mono > 0.0 and (time.monotonic() - self._checked_mono) < CACHE_TTL_S:
                return {k: v for k, v in self._state.items() if k != "asset_bytes"}
            self._state["state"] = "checking"
            self._state["error"] = ""

        try:
            rel = self._fetch_release_fn() if self._fetch_release_fn is not None else self._fetch_latest_github()
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            with self._lock:
                self._state["state"] = "offline"
                self._state["message"] = "Nem érhető el a frissítési szerver (offline?)"
                self._state["error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
                self._checked_mono = time.monotonic()
                return {k: v for k, v in self._state.items() if k != "asset_bytes"}

        tag = str(rel.get("tag_name") or rel.get("name") or "").strip()
        latest_clean = tag.lstrip("vV")
        html_url = str(rel.get("html_url") or f"https://github.com/{self._repo}/releases/latest")
        notes = str(rel.get("body") or "").strip()[:4000]
        asset = pick_asset(list(rel.get("assets") or []))
        asset_name = str(asset.get("name") or "") if asset else ""
        asset_url = str(asset.get("browser_download_url") or "") if asset else ""
        asset_bytes = int(asset.get("size") or 0) if asset else 0
        asset_digest = str(asset.get("digest") or "") if asset else ""
        newer = bool(latest_clean) and is_newer(latest_clean, self._current_version)
        mode, _ = detect_install_mode()

        with self._lock:
            self._checked_mono = time.monotonic()
            self._state.update({
                "latest_version": tag or self._current_version,
                "available": newer,
                "state": "available" if newer else "up_to_date",
                "release_url": html_url,
                "release_notes": notes,
                "asset_name": asset_name,
                "asset_url": asset_url,
                "asset_size_mb": round(asset_bytes / 1e6, 1) if asset_bytes else 0.0,
                "asset_bytes": asset_bytes,
                "asset_digest": asset_digest,
                "install_mode": mode,
                "can_auto_install": bool(asset_url) and mode != "manual" and has_sha256(asset_digest),
                "message": f"Új verzió érhető el: {tag}" if newer else "A legfrissebb verziót használod.",
                "error": "",
                "checked_at": dt.datetime.now().isoformat(timespec="seconds"),
            })
            return {k: v for k, v in self._state.items() if k != "asset_bytes"}

    def start_install(self) -> dict[str, Any]:
        with self._lock:
            if self._state["state"] in ("downloading", "installing", "restarting"):
                raise RuntimeError("A frissítés már folyamatban van")
            if not self._state["available"]:
                raise RuntimeError("Nincs elérhető újabb frissítés")
            url = str(self._state["asset_url"] or "")
            name = str(self._state["asset_name"] or "")
            expected = int(self._state.get("asset_bytes") or 0)
            digest = str(self._state.get("asset_digest") or "")
            _validate_download_url(url)
            self._state.update({
                "state": "downloading",
                "progress_pct": 0,
                "downloaded_mb": 0.0,
                "total_mb": round(expected / 1e6, 1) if expected else 0.0,
                "message": f"Letöltés: {name}…",
                "error": "",
            })
            snapshot = {k: v for k, v in self._state.items() if k != "asset_bytes"}

        threading.Thread(target=self._run_install, args=(url, name, expected, digest), daemon=True).start()
        return snapshot

    def _run_install(self, url: str, name: str, expected_bytes: int, digest: str = "") -> None:
        try:
            path = self._download_fn(url, name, expected_bytes) if self._download_fn else self._download_asset(url, name, expected_bytes)
            verify_digest(path, digest, required=True)
            with self._lock:
                self._state.update({"state": "installing", "progress_pct": 100, "message": "Telepítés előkészítése…"})
            res = self._install_fn(path) if self._install_fn else self._install_downloaded(path)
            with self._lock:
                self._state.update({
                    "state": str(res.get("state") or "opened"),
                    "message": str(res.get("message") or ""),
                    "error": "",
                })
            if res.get("restart") and self._on_shutdown is not None:
                threading.Timer(1.2, self._on_shutdown).start()
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._state.update({
                    "state": "error",
                    "error": str(exc)[:180],
                    "message": f"A frissítés nem sikerült: {exc}",
                })

    def _download_asset(self, url: str, name: str, expected_bytes: int) -> Path:
        _validate_download_url(url)
        safe_name = Path(name or "update.bin").name
        upd_dir = _updates_dir()
        upd_dir.mkdir(parents=True, exist_ok=True)
        dest = upd_dir / safe_name
        part = upd_dir / f".{safe_name}.{os.getpid()}.part"

        req = urllib.request.Request(url, headers={"User-Agent": f"MouseKinetics-Studio/{self._current_version}"})
        try:
            with urllib.request.urlopen(req, timeout=60.0) as resp, part.open("wb") as fh:  # noqa: S310 - validated GitHub URL
                header_len = int(resp.headers.get("Content-Length") or 0)
                total = header_len or expected_bytes
                done = 0
                while True:
                    chunk = resp.read(_CHUNK_BYTES)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    pct = min(99, int(done * 100 / total)) if total > 0 else 0
                    with self._lock:
                        self._state["downloaded_mb"] = round(done / 1e6, 1)
                        self._state["total_mb"] = round(total / 1e6, 1) if total > 0 else 0.0
                        self._state["progress_pct"] = pct
            if part.stat().st_size == 0:
                raise RuntimeError("A letöltött fájl üres")
            if expected_bytes > 0 and part.stat().st_size != expected_bytes:
                raise RuntimeError("A letöltött fájl mérete nem egyezik a várt mérettel")
            part.replace(dest)
            return dest
        except Exception:
            part.unlink(missing_ok=True)
            raise

    def _install_downloaded(self, file_path: Path) -> dict[str, Any]:
        mode, app_dir = detect_install_mode()
        pid = os.getpid()
        upd_dir = _updates_dir()
        upd_dir.mkdir(parents=True, exist_ok=True)

        if mode == "macos_app" and app_dir is not None and os.access(app_dir.parent, os.W_OK):
            script = upd_dir / "apply_update.sh"
            mount_dir = upd_dir / "mnt"
            bak_dir = Path(f"{app_dir}.bak")
            script.write_text(
                "#!/bin/bash\n"
                "set -euo pipefail\n"
                f"PID={pid}\n"
                f"DMG={json.dumps(str(file_path))}\n"
                f"APP={json.dumps(str(app_dir))}\n"
                f"BAK={json.dumps(str(bak_dir))}\n"
                f"MNT={json.dumps(str(mount_dir))}\n"
                "for _ in $(seq 1 60); do kill -0 \"$PID\" 2>/dev/null || break; sleep 0.5; done\n"
                "mkdir -p \"$MNT\"\n"
                "cleanup() { hdiutil detach \"$MNT\" -force >/dev/null 2>&1 || true; }\n"
                "trap cleanup EXIT\n"
                "hdiutil attach -nobrowse -readonly -mountpoint \"$MNT\" \"$DMG\" >/dev/null\n"
                "NEW_APP=$(find \"$MNT\" -maxdepth 2 -name '*.app' -print -quit)\n"
                "[ -n \"$NEW_APP\" ]\n"
                "rm -rf \"$BAK\"\n"
                "mv \"$APP\" \"$BAK\"\n"
                "if ditto \"$NEW_APP\" \"$APP\"; then\n"
                "  xattr -dr com.apple.quarantine \"$APP\" >/dev/null 2>&1 || true\n"
                "  rm -rf \"$BAK\"\n"
                "else\n"
                "  mv \"$BAK\" \"$APP\" || true\n"
                "  exit 1\n"
                "fi\n"
                "cleanup\n"
                "open \"$APP\"\n",
                encoding="utf-8",
            )
            script.chmod(0o755)
            subprocess.Popen(
                ["/bin/bash", str(script)],
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return {"state": "restarting", "message": "Frissítés telepítése és újraindítás…", "restart": True}

        if mode in ("macos_app", "macos_dmg"):
            subprocess.Popen(["open", str(file_path)], start_new_session=True)
            return {
                "state": "opened",
                "message": "A letöltött .dmg megnyílt — húzd a programot az Applications mappába.",
                "restart": False,
            }

        if mode == "windows_setup":
            default_pyw = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "MouseKinetics Studio" / "python" / "pythonw.exe"
            relaunch_exe = str(default_pyw if default_pyw.is_file() else Path(sys.executable))
            cmd, flags, _ = _build_windows_updater(upd_dir, file_path, relaunch_exe, pid)
            popen_kwargs: dict[str, Any] = {
                "creationflags": flags,
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
                "close_fds": True,
            }
            if hasattr(subprocess, "STARTUPINFO"):
                si = subprocess.STARTUPINFO()
                si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
                si.wShowWindow = 0
                popen_kwargs["startupinfo"] = si
            subprocess.Popen(cmd, **popen_kwargs)
            return {"state": "restarting", "message": "Telepítő elindítva — a program frissül és újraindul…", "restart": True}

        return {"state": "opened", "message": "Letöltve — nyisd meg a kiadási oldalt a telepítéshez.", "restart": False}
