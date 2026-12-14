"""App-data directory resolution (config/data/covers).

Resolution order:
1. Env overrides ``ANIME_TRACKER_CONFIG_DIR`` / ``ANIME_TRACKER_DATA_DIR``
   (schema-agnostic, used by tests and power users).
2. Windows: ``%APPDATA%\\personal-anime-tracker`` for both config and data
   (fallback ``~/AppData/Roaming/personal-anime-tracker`` when ``APPDATA``
   is unset).
3. Linux/other: ``$XDG_CONFIG_HOME`` / ``$XDG_DATA_HOME`` (or
   ``~/.config`` / ``~/.local/share``) + ``personal-anime-tracker``.

State never lives in the uv tool environment or inside library roots.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "personal-anime-tracker"

CONFIG_ENV = "ANIME_TRACKER_CONFIG_DIR"
DATA_ENV = "ANIME_TRACKER_DATA_DIR"


def _is_windows() -> bool:
    return sys.platform == "win32"


def _override(env_var: str) -> Path | None:
    value = os.environ.get(env_var)
    if value:
        return Path(value).expanduser()
    return None


def _windows_app_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / APP_NAME
    return Path.home() / "AppData" / "Roaming" / APP_NAME


def config_dir() -> Path:
    override = _override(CONFIG_ENV)
    if override is not None:
        return override
    if _is_windows():
        return _windows_app_dir()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / APP_NAME


def data_dir() -> Path:
    override = _override(DATA_ENV)
    if override is not None:
        return override
    if _is_windows():
        return _windows_app_dir()
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "share"
    return base / APP_NAME


def covers_dir() -> Path:
    """Downloaded cover images live under the data dir."""
    return data_dir() / "covers"


def ensure_app_dirs() -> tuple[Path, Path]:
    """Create config/data/covers dirs; return ``(config_dir, data_dir)``."""
    config = config_dir()
    data = data_dir()
    config.mkdir(parents=True, exist_ok=True)
    data.mkdir(parents=True, exist_ok=True)
    covers_dir().mkdir(parents=True, exist_ok=True)
    return config, data
