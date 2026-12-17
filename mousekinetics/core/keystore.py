"""Where API keys are kept: the system's secret store (macOS Keychain, Windows Credential Manager), not settings.json.

Without a usable secret store (no ``keyring`` backend, e.g. a bare Linux box) and in the tests (``MKS_SETTINGS_DIR`` is
set) the keys go to ``ai_keys.json`` next to the settings, readable by the owner only.
"""

from __future__ import annotations

import logging

import json
import os
from pathlib import Path

from . import settings as user_settings

log = logging.getLogger(__name__)

SERVICE = "MouseKinetics Studio"


def _file() -> Path:
    return user_settings.settings_file().parent / "ai_keys.json"


def _backend():
    """The keyring module when it has a real backend, else ``None`` (use the owner-only file)."""
    if os.environ.get("MKS_SETTINGS_DIR") or os.environ.get("MKS_KEYSTORE") == "file":
        return None
    try:
        import keyring  # noqa: PLC0415
        from keyring.backends import fail  # noqa: PLC0415

        if isinstance(keyring.get_keyring(), fail.Keyring):
            return None
        return keyring
    except Exception:  # noqa: BLE001 - missing package or broken backend
        return None


def _read_file() -> dict[str, str]:
    try:
        raw = json.loads(_file().read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_file(data: dict[str, str]) -> None:
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)  # a leftover file may have wider permissions, and O_TRUNC would keep them
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        os.chmod(tmp, 0o600)
        json.dump(data, fh)
    os.replace(tmp, f)


def get(name: str) -> str:
    kr = _backend()
    if kr is not None:
        try:
            return str(kr.get_password(SERVICE, name) or "")
        except Exception:
            log.warning("could not read secret %s from the system keyring", name, exc_info=True)
    return _read_file().get(name, "")


def set(name: str, value: str) -> None:
    kr = _backend()
    if kr is not None:
        try:
            kr.set_password(SERVICE, name, value)
            data = _read_file()
            if data.pop(name, None) is not None:
                _write_file(data)
            return
        except Exception:
            log.warning("could not store secret %s in the system keyring, using the key file", name, exc_info=True)
    data = _read_file()
    data[name] = value
    _write_file(data)


def delete(name: str) -> None:
    kr = _backend()
    if kr is not None:
        try:
            kr.delete_password(SERVICE, name)
        except Exception:
            log.warning("could not delete secret %s from the system keyring", name, exc_info=True)
    data = _read_file()
    if data.pop(name, None) is not None:
        _write_file(data)
