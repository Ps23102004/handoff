"""Platform-specific directory resolution for the handoff application.

All paths are resolved using only the Python standard library. The module
supports environment overrides and an ephemeral mode that redirects storage
to disposable locations so that no persistent state is written.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from typing import Optional

_APP_NAME = "handoff"
_EPHEMERAL_DIR: Optional[Path] = None


def _is_macos() -> bool:
    return sys.platform == "darwin"


def _is_windows() -> bool:
    return sys.platform == "win32"


def _user_home() -> Path:
    return Path.home()


def _default_data_dir() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return Path(xdg) / _APP_NAME
    if _is_macos():
        return _user_home() / "Library" / "Application Support" / _APP_NAME
    if _is_windows():
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / _APP_NAME
        return _user_home() / "AppData" / "Roaming" / _APP_NAME
    return _user_home() / ".local" / "share" / _APP_NAME


def _default_config_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / _APP_NAME
    if _is_macos():
        return _user_home() / "Library" / "Application Support" / _APP_NAME
    if _is_windows():
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / _APP_NAME
        return _user_home() / "AppData" / "Roaming" / _APP_NAME
    return _user_home() / ".config" / _APP_NAME


def _default_cache_dir() -> Path:
    xdg = os.environ.get("XDG_CACHE_HOME")
    if xdg:
        return Path(xdg) / _APP_NAME
    if _is_macos():
        return _user_home() / "Library" / "Caches" / _APP_NAME
    if _is_windows():
        localappdata = os.environ.get("LOCALAPPDATA")
        if localappdata:
            return Path(localappdata) / _APP_NAME
        return _user_home() / "AppData" / "Local" / _APP_NAME
    return _user_home() / ".cache" / _APP_NAME


def is_ephemeral() -> bool:
    """Return True when the application is running in ephemeral mode."""
    return bool(os.environ.get("HANDOFF_EPHEMERAL"))


def _get_ephemeral_dir() -> Path:
    global _EPHEMERAL_DIR
    if _EPHEMERAL_DIR is None or not _EPHEMERAL_DIR.is_dir():
        _EPHEMERAL_DIR = Path(tempfile.mkdtemp(prefix="handoff-ephemeral-"))
    return _EPHEMERAL_DIR


def data_dir() -> Path:
    """Return the directory used for persistent application data."""
    override = os.environ.get("HANDOFF_DATA_DIR")
    if override:
        return Path(override)
    if is_ephemeral():
        return _get_ephemeral_dir() / "data"
    return _default_data_dir()


def config_dir() -> Path:
    """Return the directory used for application configuration."""
    override = os.environ.get("HANDOFF_CONFIG_DIR")
    if override:
        return Path(override)
    if is_ephemeral():
        return _get_ephemeral_dir() / "config"
    return _default_config_dir()


def cache_dir() -> Path:
    """Return the directory used for transient cached data."""
    override = os.environ.get("HANDOFF_CACHE_DIR")
    if override:
        return Path(override)
    if is_ephemeral():
        return _get_ephemeral_dir() / "cache"
    return _default_cache_dir()


def ensure_dir(path: Path, mode: int = 0o700) -> Path:
    """Create ``path`` (and parents) if missing and return it."""
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p, mode)
    except OSError:
        pass
    return p
