"""Playback: player/file-manager presets, detection, launch argv.

Launches are always argv lists passed to ``subprocess.Popen`` — never
shell strings (Windows paths with spaces/unicode are a first-class
failure mode). All ``which``/platform/process behavior sits behind
injectable seams so Windows semantics are unit-testable on Linux.

Preset tables map a platform group ("windows"/"linux") to preset id ->
(display name, candidate executables). Candidates are:

- plain executable names, resolved via the injected ``which``;
- well-known absolute install paths (Windows), resolved by existence
  at launch time (never at import);
- ``"flatpak:<app-id>"`` candidates (Linux), expanded to
  ``[<flatpak>, "run", "<app-id>"]`` when ``flatpak`` resolves
  (mirrors the old app's mpv/haruna chain).

Dict order within a platform group is the auto-detection priority.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path, PureWindowsPath
from typing import Callable, Literal

from anime_tracker.settings import Settings

PlatformGroup = Literal["windows", "linux"]
Kind = Literal["player", "file_manager"]

_FLATPAK_PREFIX = "flatpak:"
_MPV_FLATPAK = "io.mpv.Mpv"

PLAYER_PRESETS: dict[str, dict[str, tuple[str, list[str]]]] = {
    "windows": {
        "mpv": (
            "mpv",
            [
                "mpv.exe",
                "mpv",
                r"C:\Program Files\mpv\mpv.exe",
                r"C:\Program Files (x86)\mpv\mpv.exe",
            ],
        ),
        "vlc": (
            "VLC media player",
            [
                "vlc.exe",
                "vlc",
                r"C:\Program Files\VideoLAN\VLC\vlc.exe",
                r"C:\Program Files (x86)\VideoLAN\VLC\vlc.exe",
            ],
        ),
        "mpc-hc": (
            "MPC-HC",
            [
                "mpc-hc64.exe",
                "mpc-hc.exe",
                r"C:\Program Files\MPC-HC\mpc-hc64.exe",
                r"C:\Program Files (x86)\MPC-HC\mpc-hc.exe",
            ],
        ),
        "mpc-be": (
            "MPC-BE",
            [
                "mpc-be64.exe",
                "mpc-be.exe",
                r"C:\Program Files\MPC-BE\mpc-be64.exe",
                r"C:\Program Files (x86)\MPC-BE\mpc-be.exe",
            ],
        ),
        "potplayer": (
            "PotPlayer",
            [
                "PotPlayerMini64.exe",
                "PotPlayerMini.exe",
                r"C:\Program Files\DAUM\PotPlayer\PotPlayerMini64.exe",
                r"C:\Program Files (x86)\DAUM\PotPlayer\PotPlayerMini.exe",
            ],
        ),
        "smplayer": (
            "SMPlayer",
            [
                "smplayer.exe",
                "smplayer",
                r"C:\Program Files\SMPlayer\smplayer.exe",
                r"C:\Program Files (x86)\SMPlayer\smplayer.exe",
            ],
        ),
    },
    "linux": {
        "mpv": ("mpv", ["mpv", f"{_FLATPAK_PREFIX}{_MPV_FLATPAK}"]),
        "vlc": ("VLC media player", ["vlc"]),
        "smplayer": ("SMPlayer", ["smplayer"]),
        "haruna": ("Haruna", ["haruna", f"{_FLATPAK_PREFIX}org.kde.haruna"]),
    },
}

FILE_MANAGER_PRESETS: dict[str, dict[str, tuple[str, list[str]]]] = {
    "windows": {
        "explorer": (
            "Windows Explorer",
            ["explorer.exe", r"C:\Windows\explorer.exe"],
        ),
    },
    "linux": {
        "dolphin": ("Dolphin", ["dolphin"]),
        "nautilus": ("Nautilus (Files)", ["nautilus"]),
        "thunar": ("Thunar", ["thunar"]),
        "nemo": ("Nemo", ["nemo"]),
        "xdg-open": ("xdg-open", ["xdg-open"]),
    },
}

_PRESETS_BY_KIND: dict[str, dict[str, dict[str, tuple[str, list[str]]]]] = {
    "player": PLAYER_PRESETS,
    "file_manager": FILE_MANAGER_PRESETS,
}

_KIND_LABEL = {"player": "player", "file_manager": "file manager"}


def _platform_group(platform: str | None) -> PlatformGroup:
    """Map a sys.platform-style value (or "windows"/"linux") to a group."""
    value = (sys.platform if platform is None else platform).lower()
    if value.startswith("win") or value == "windows":
        return "windows"
    return "linux"


def _is_path_candidate(candidate: str) -> bool:
    return "\\" in candidate or "/" in candidate or ":" in candidate


def _resolve_prefix(candidate: str, which: Callable) -> list[str] | None:
    """Resolve one candidate to an argv prefix, or None if unavailable."""
    if candidate.startswith(_FLATPAK_PREFIX):
        app_id = candidate[len(_FLATPAK_PREFIX):]
        flatpak = which("flatpak")
        if flatpak:
            return [flatpak, "run", app_id]
        return None
    resolved = which(candidate)
    if resolved:
        return [resolved]
    # Well-known install path: existence is checked at launch, not import.
    if _is_path_candidate(candidate) and Path(candidate).is_file():
        return [candidate]
    return None


def _resolve_preset(
    kind: str, preset_id: str, group: str, which: Callable
) -> list[str] | None:
    presets = _PRESETS_BY_KIND[kind][group]
    entry = presets.get(preset_id)
    if entry is None:
        return None
    for candidate in entry[1]:
        prefix = _resolve_prefix(candidate, which)
        if prefix is not None:
            return prefix
    return None


def detect_preset(
    kind: Kind, *, platform: str | None = None, which: Callable = shutil.which
) -> str:
    """Return the first preset on this platform with a resolvable candidate.

    Returns the ``"auto"`` sentinel when nothing resolves; the argv
    builders resolve again at launch (and raise if still unresolved).
    """
    if kind not in _PRESETS_BY_KIND:
        raise ValueError(f"unknown preset kind: {kind!r} (expected 'player' or 'file_manager')")
    group = _platform_group(platform)
    for preset_id in _PRESETS_BY_KIND[kind][group]:
        if _resolve_preset(kind, preset_id, group, which) is not None:
            return preset_id
    return "auto"


def _resolve_for_settings(
    kind: str, preset: str, custom_path: str | None, *, platform: str | None, which: Callable
) -> list[str]:
    """Resolve a settings preset choice to an argv prefix (no target yet)."""
    label = _KIND_LABEL[kind]
    if preset == "custom":
        if custom_path:
            return [custom_path]
        raise LookupError(
            f"No custom {label} executable is set. "
            "Choose Auto or a preset, "
            "or set a custom executable path in Settings."
        )
    group = _platform_group(platform)
    presets = _PRESETS_BY_KIND[kind][group]
    effective = preset
    if preset == "auto":
        effective = detect_preset(kind, platform=platform, which=which)  # type: ignore[arg-type]
        if effective == "auto":
            known = ", ".join(display for display, _ in presets.values())
            raise LookupError(
                f"No supported {label} was found on this system "
                f"(looked for: {known}). "
                "Install one of them, or set a custom executable path in Settings."
            )
    elif preset not in presets:
        raise LookupError(
            f"The {preset!r} {label} preset is not available on {group}. "
            "Choose a preset for this platform, Auto, or a custom executable path in Settings."
        )
    prefix = _resolve_preset(kind, effective, group, which)
    if prefix is None:
        display = presets[effective][0]
        raise LookupError(
            f"The {display} {label} ({effective!r}) was not found on this system. "
            "Install it, choose Auto/another preset, or set a custom executable path in Settings."
        )
    return prefix


def _is_mpv(prefix: list[str]) -> bool:
    program = prefix[-1]
    # PureWindowsPath splits on both kinds of slash.
    return program == _MPV_FLATPAK or PureWindowsPath(program).stem.lower() == "mpv"


def build_player_argv(
    settings: Settings,
    target: Path,
    *,
    platform: str | None = None,
    which: Callable = shutil.which,
) -> list[str]:
    """Build the player argv for *target* (episode file or BDMV disc folder).

    Disc targets are passed as the disc folder path itself. Pure: no
    process is launched and no filesystem state is read beyond
    well-known-path existence checks for Windows candidates.
    """
    prefix = _resolve_for_settings(
        "player", settings.player_preset, settings.player_custom_path, platform=platform, which=which
    )
    if settings.resume_playback and _is_mpv(prefix):
        prefix = [*prefix, "--save-position-on-quit"]
    return [*prefix, str(target)]


def build_file_manager_argv(
    settings: Settings,
    folder: Path,
    *,
    reveal: Path | None = None,
    platform: str | None = None,
    which: Callable = shutil.which,
) -> list[str]:
    """Build the file-manager argv for *folder* (or to reveal *reveal*).

    Only the Explorer preset supports reveal semantics
    (``explorer.exe /select, <file>`` as its own argv element); every
    other preset/custom opens *folder*.
    """
    prefix = _resolve_for_settings(
        "file_manager",
        settings.file_manager_preset,
        settings.file_manager_custom_path,
        platform=platform,
        which=which,
    )
    # Reveal semantics apply whenever the effective preset is Explorer:
    # named directly, or auto-detected (Explorer is the only Windows
    # file-manager preset, so auto on Windows always resolves to it).
    if reveal is not None and (
        settings.file_manager_preset == "explorer"
        or (settings.file_manager_preset == "auto" and _platform_group(platform) == "windows")
    ):
        return [*prefix, "/select,", str(reveal)]
    return [*prefix, str(folder)]


def launch_player(settings: Settings, target: Path, **kwargs) -> list[str]:
    """Build the player argv (kwargs: platform/which) and launch it detached."""
    argv = build_player_argv(settings, target, **kwargs)
    subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return argv


def launch_file_manager(
    settings: Settings, folder: Path, reveal: Path | None = None, **kwargs
) -> list[str]:
    """Build the file-manager argv (kwargs: platform/which) and launch it."""
    argv = build_file_manager_argv(settings, folder, reveal=reveal, **kwargs)
    subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return argv
