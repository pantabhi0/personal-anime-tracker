"""Settings: registered library roots + user preferences.

Persisted as JSON (via ``state.atomic_write_json``). ``load_settings``
returns defaults for a missing file and tolerates partial JSON so new
preference keys can be added without breaking older settings files.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from anime_tracker import state

RootKind = Literal["completed", "ongoing", "later"]


def _normalize_absolute(path: str) -> str:
    expanded = os.path.expanduser(str(path))
    return os.path.normpath(os.path.abspath(expanded))


@dataclass(frozen=True)
class Root:
    """A registered library root; ``path`` is normalized-absolute."""

    path: str
    kind: RootKind

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", _normalize_absolute(self.path))


@dataclass
class Settings:
    roots: list[Root] = field(default_factory=list)
    player_preset: str = "auto"
    player_custom_path: str | None = None
    file_manager_preset: str = "auto"
    file_manager_custom_path: str | None = None
    open_browser: bool = True
    resume_playback: bool = True  # mpv only
    name_mode: str = "folder"


def _root_from_dict(data: dict) -> Root:
    return Root(path=str(data["path"]), kind=data["kind"])


def load_settings(path: Path) -> Settings:
    """Load settings from *path*; defaults when missing/partial."""
    raw = state.read_json(Path(path), None)
    if not isinstance(raw, dict):
        return Settings()
    roots = []
    for entry in raw.get("roots") or []:
        if isinstance(entry, dict) and "path" in entry and "kind" in entry:
            roots.append(_root_from_dict(entry))
    return Settings(
        roots=roots,
        player_preset=str(raw.get("player_preset", "auto")),
        player_custom_path=raw.get("player_custom_path"),
        file_manager_preset=str(raw.get("file_manager_preset", "auto")),
        file_manager_custom_path=raw.get("file_manager_custom_path"),
        open_browser=bool(raw.get("open_browser", True)),
        resume_playback=bool(raw.get("resume_playback", True)),
        name_mode=str(raw.get("name_mode", "folder")),
    )


def save_settings(path: Path, settings: Settings) -> None:
    """Persist *settings* to *path* atomically as JSON."""
    payload = {
        "roots": [{"path": r.path, "kind": r.kind} for r in settings.roots],
        "player_preset": settings.player_preset,
        "player_custom_path": settings.player_custom_path,
        "file_manager_preset": settings.file_manager_preset,
        "file_manager_custom_path": settings.file_manager_custom_path,
        "open_browser": settings.open_browser,
        "resume_playback": settings.resume_playback,
        "name_mode": settings.name_mode,
    }
    state.atomic_write_json(Path(path), payload)
