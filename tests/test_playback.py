"""Playback: preset detection + argv builders + launchers.

All platform/process behavior is injected (fake ``which``, monkeypatched
``Popen``) so Windows semantics are testable on Linux. No real player is
ever launched.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from anime_tracker import playback
from anime_tracker.settings import Settings


def which_for(*names):
    """Fake shutil.which: resolves *names* to /usr/bin/<name>, else None."""

    def _which(name, path=None):
        return f"/usr/bin/{name}" if name in names else None

    return _which


def which_none(name, path=None):
    return None


# --- detect_preset -------------------------------------------------------


def test_detect_player_auto_picks_mpv_when_present():
    assert playback.detect_preset("player", platform="linux", which=which_for("mpv", "vlc")) == "mpv"


def test_detect_player_auto_picks_vlc_when_only_vlc():
    assert playback.detect_preset("player", platform="linux", which=which_for("vlc")) == "vlc"


def test_detect_preset_falls_back_to_auto_sentinel():
    assert playback.detect_preset("player", platform="linux", which=which_none) == "auto"
    assert playback.detect_preset("file_manager", platform="linux", which=which_none) == "auto"


def test_detect_file_manager_linux_order():
    assert playback.detect_preset("file_manager", platform="linux", which=which_for("nautilus")) == "nautilus"
    assert playback.detect_preset("file_manager", platform="linux", which=which_for("dolphin", "nautilus")) == "dolphin"
    assert playback.detect_preset("file_manager", platform="linux", which=which_for("xdg-open")) == "xdg-open"


def test_detect_file_manager_windows_explorer():
    def _which(name, path=None):
        return "explorer.exe" if name == "explorer.exe" else None

    assert playback.detect_preset("file_manager", platform="windows", which=_which) == "explorer"


def test_detect_rejects_unknown_kind():
    with pytest.raises(ValueError):
        playback.detect_preset("browser", platform="linux", which=which_for("mpv"))


def test_preset_tables_shape_and_windows_candidates():
    for group in ("windows", "linux"):
        for preset_id, (display, candidates) in playback.PLAYER_PRESETS[group].items():
            assert isinstance(display, str) and display
            assert candidates and all(isinstance(c, str) for c in candidates)
    assert set(playback.PLAYER_PRESETS["windows"]) == {"mpv", "vlc", "mpc-hc", "mpc-be", "potplayer", "smplayer"}
    assert set(playback.PLAYER_PRESETS["linux"]) == {"mpv", "vlc", "smplayer", "haruna"}
    assert set(playback.FILE_MANAGER_PRESETS["windows"]) == {"explorer"}
    assert set(playback.FILE_MANAGER_PRESETS["linux"]) == {"dolphin", "nautilus", "thunar", "nemo", "xdg-open"}
    # Windows VLC must carry a well-known install-path candidate.
    vlc_candidates = playback.PLAYER_PRESETS["windows"]["vlc"][1]
    assert any("VideoLAN" in c and "vlc.exe" in c for c in vlc_candidates)
    # Linux mpv/haruna must carry flatpak candidates.
    assert any("io.mpv.Mpv" in c for c in playback.PLAYER_PRESETS["linux"]["mpv"][1])
    assert any("org.kde.haruna" in c for c in playback.PLAYER_PRESETS["linux"]["haruna"][1])


# --- build_player_argv ---------------------------------------------------

RESUME = "--save-position-on-quit"


@pytest.mark.parametrize("custom,is_mpv", [
    (r"C:\Tools\MPV\mpv.com", True),
    ("/opt/my tools/mpv", True),
    ("/opt/mpv/vlc", False),
    (r"C:\Tools\notmpv.exe", False),
])
def test_resume_option_goes_to_mpv_only(tmp_path, custom, is_mpv):
    target = tmp_path / "ep.mkv"
    settings = Settings(player_preset="custom", player_custom_path=custom)
    assert (RESUME in playback.build_player_argv(settings, target)) is is_mpv
    settings.resume_playback = False
    assert playback.build_player_argv(settings, target) == [custom, str(target)]


def test_custom_player_path_with_spaces_stays_one_element(tmp_path):
    target = tmp_path / "Episode 01.mkv"
    target.touch()
    custom = r"C:\Program Files\My Player\player.exe"
    settings = Settings(player_preset="custom", player_custom_path=custom)
    argv = playback.build_player_argv(settings, target, platform="windows", which=which_none)
    assert argv == [custom, str(target)]


def test_custom_player_without_path_raises(tmp_path):
    settings = Settings(player_preset="custom", player_custom_path=None)
    with pytest.raises(LookupError):
        playback.build_player_argv(settings, tmp_path / "ep.mkv", platform="linux", which=which_for("mpv"))


def test_auto_player_resolves_first_found(tmp_path):
    target = tmp_path / "ep.mkv"
    argv = playback.build_player_argv(Settings(), target, platform="linux", which=which_for("mpv", "vlc"))
    assert argv == ["/usr/bin/mpv", RESUME, str(target)]


def test_named_preset_resolves_its_executable(tmp_path):
    target = tmp_path / "ep.mkv"
    settings = Settings(player_preset="vlc")
    argv = playback.build_player_argv(settings, target, platform="linux", which=which_for("vlc"))
    assert argv == ["/usr/bin/vlc", str(target)]


def test_linux_mpv_flatpak_fallback(tmp_path):
    target = tmp_path / "ep.mkv"
    argv = playback.build_player_argv(Settings(player_preset="mpv"), target, platform="linux", which=which_for("flatpak"))
    assert argv == ["/usr/bin/flatpak", "run", "io.mpv.Mpv", RESUME, str(target)]


def test_disc_target_passes_folder_path(tmp_path):
    disc = tmp_path / "Movie Disc"
    (disc / "BDMV" / "STREAM").mkdir(parents=True)
    argv = playback.build_player_argv(Settings(), disc, platform="linux", which=which_for("mpv"))
    assert argv == ["/usr/bin/mpv", RESUME, str(disc)]
    assert argv[-1] == str(disc)  # folder, not a .m2ts inside it


def test_unresolved_named_preset_raises_lookup_error(tmp_path):
    with pytest.raises(LookupError, match="vlc"):
        playback.build_player_argv(Settings(player_preset="vlc"), tmp_path / "ep.mkv", platform="linux", which=which_none)


def test_unresolved_auto_raises_lookup_error(tmp_path):
    with pytest.raises(LookupError):
        playback.build_player_argv(Settings(), tmp_path / "ep.mkv", platform="linux", which=which_none)


def test_preset_from_other_platform_raises_lookup_error(tmp_path):
    # mpc-hc is a Windows-only preset; on Linux it cannot resolve.
    with pytest.raises(LookupError):
        playback.build_player_argv(Settings(player_preset="mpc-hc"), tmp_path / "ep.mkv", platform="linux", which=which_for("mpc-hc"))


def test_windows_player_via_which_name(tmp_path):
    target = tmp_path / "ep.mkv"

    def _which(name, path=None):
        return "C:\\Program Files\\mpv\\mpv.exe" if name == "mpv.exe" else None

    argv = playback.build_player_argv(Settings(player_preset="mpv"), target, platform="windows", which=_which)
    assert argv == ["C:\\Program Files\\mpv\\mpv.exe", RESUME, str(target)]


# --- build_file_manager_argv ---------------------------------------------


def test_explorer_reveal_argv_exact(tmp_path):
    target = tmp_path / "Episode 01.mkv"
    folder = tmp_path / "Show"

    def _which(name, path=None):
        return "explorer.exe" if name == "explorer.exe" else None

    argv = playback.build_file_manager_argv(
        Settings(file_manager_preset="explorer"), folder, reveal=target, platform="windows", which=_which
    )
    assert argv == ["explorer.exe", "/select,", str(target)]


def test_explorer_folder_argv(tmp_path):
    folder = tmp_path / "Show"

    def _which(name, path=None):
        return "explorer.exe" if name == "explorer.exe" else None

    argv = playback.build_file_manager_argv(
        Settings(file_manager_preset="explorer"), folder, platform="windows", which=_which
    )
    assert argv == ["explorer.exe", str(folder)]


def test_auto_file_manager_windows_reveal_uses_select(tmp_path):
    folder = tmp_path / "Show"
    target = folder / "ep.mkv"

    def _which(name, path=None):
        return "explorer.exe" if name == "explorer.exe" else None

    argv = playback.build_file_manager_argv(Settings(), folder, reveal=target, platform="windows", which=_which)
    assert argv == ["explorer.exe", "/select,", str(target)]


def test_linux_file_manager_argv_ignores_reveal(tmp_path):
    folder = tmp_path / "Show"
    target = folder / "ep.mkv"
    argv = playback.build_file_manager_argv(
        Settings(file_manager_preset="dolphin"), folder, reveal=target, platform="linux", which=which_for("dolphin")
    )
    assert argv == ["/usr/bin/dolphin", str(folder)]


def test_custom_file_manager_argv(tmp_path):
    folder = tmp_path / "Show"
    custom = "/opt/My Files/fm"
    settings = Settings(file_manager_preset="custom", file_manager_custom_path=custom)
    argv = playback.build_file_manager_argv(settings, folder, platform="linux", which=which_none)
    assert argv == [custom, str(folder)]


def test_unresolved_file_manager_raises(tmp_path):
    with pytest.raises(LookupError):
        playback.build_file_manager_argv(Settings(file_manager_preset="dolphin"), tmp_path, platform="linux", which=which_none)


# --- launchers ------------------------------------------------------------


class FakePopen:
    def __init__(self, record):
        self.record = record

    def __call__(self, argv, **kwargs):
        self.record.append((argv, kwargs))
        return object()


def test_launch_player_uses_argv_list_no_shell(tmp_path, monkeypatch):
    record = []
    monkeypatch.setattr(playback.subprocess, "Popen", FakePopen(record))
    target = tmp_path / "ep.mkv"
    argv = playback.launch_player(Settings(), target, platform="linux", which=which_for("mpv"))
    assert argv == ["/usr/bin/mpv", RESUME, str(target)]
    assert len(record) == 1
    called_argv, kwargs = record[0]
    assert called_argv == argv
    assert isinstance(called_argv, list) and all(isinstance(a, str) for a in called_argv)
    assert kwargs.get("shell", False) is False
    assert kwargs["stdout"] is playback.subprocess.DEVNULL
    assert kwargs["stderr"] is playback.subprocess.DEVNULL


def test_launch_file_manager_explorer_reveal(tmp_path, monkeypatch):
    record = []
    monkeypatch.setattr(playback.subprocess, "Popen", FakePopen(record))

    def _which(name, path=None):
        return "explorer.exe" if name == "explorer.exe" else None

    folder = tmp_path / "Show"
    target = folder / "ep.mkv"
    argv = playback.launch_file_manager(
        Settings(file_manager_preset="explorer"), folder, reveal=target, platform="windows", which=_which
    )
    assert argv == ["explorer.exe", "/select,", str(target)]
    called_argv, kwargs = record[0]
    assert called_argv == argv and kwargs.get("shell", False) is False


def test_launch_player_unresolved_does_not_launch(tmp_path, monkeypatch):
    record = []
    monkeypatch.setattr(playback.subprocess, "Popen", FakePopen(record))
    with pytest.raises(LookupError):
        playback.launch_player(Settings(player_preset="vlc"), tmp_path / "ep.mkv", platform="linux", which=which_none)
    assert record == []
