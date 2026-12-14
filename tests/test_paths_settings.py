"""Task 1: paths, settings, and state helpers."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from anime_tracker import paths, settings, state


# ---------------------------------------------------------------- paths

def test_env_overrides_return_override_dirs(app_dirs):
    assert paths.config_dir() == app_dirs["config"]
    assert paths.data_dir() == app_dirs["data"]
    assert paths.covers_dir() == app_dirs["covers"]


def test_linux_xdg_fallback_composition(tmp_path, monkeypatch):
    if sys.platform == "win32":
        pytest.skip("Linux XDG composition")
    monkeypatch.delenv("ANIME_TRACKER_CONFIG_DIR", raising=False)
    monkeypatch.delenv("ANIME_TRACKER_DATA_DIR", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))
    assert paths.config_dir() == tmp_path / "xdg-config" / "personal-anime-tracker"
    assert paths.data_dir() == tmp_path / "xdg-data" / "personal-anime-tracker"
    assert paths.covers_dir() == (
        tmp_path / "xdg-data" / "personal-anime-tracker" / "covers"
    )


def test_linux_home_fallback_when_xdg_unset(tmp_path, monkeypatch):
    if sys.platform == "win32":
        pytest.skip("Linux home fallback")
    for var in (
        "ANIME_TRACKER_CONFIG_DIR",
        "ANIME_TRACKER_DATA_DIR",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert paths.config_dir() == tmp_path / ".config" / "personal-anime-tracker"
    assert paths.data_dir() == tmp_path / ".local" / "share" / "personal-anime-tracker"


def test_ensure_app_dirs_creates_dirs(app_dirs):
    config, data = paths.ensure_app_dirs()
    assert (config, data) == (app_dirs["config"], app_dirs["data"])
    assert config.is_dir() and data.is_dir()
    assert paths.covers_dir().is_dir()
    # idempotent
    assert paths.ensure_app_dirs() == (config, data)


# ------------------------------------------------------------- settings

def test_missing_settings_file_yields_defaults(tmp_path):
    s = settings.load_settings(tmp_path / "settings.json")
    assert s.roots == []
    assert s.open_browser is True
    assert s.player_preset == "auto"
    assert s.player_custom_path is None
    assert s.file_manager_preset == "auto"
    assert s.file_manager_custom_path is None
    assert s.name_mode == "folder"


def test_save_load_round_trip_including_roots(tmp_path):
    path = tmp_path / "sub" / "settings.json"
    original = settings.Settings(
        roots=[
            settings.Root(path=str(tmp_path / "shows"), kind="ongoing"),
            settings.Root(path=str(tmp_path / "done"), kind="completed"),
        ],
        player_preset="vlc",
        player_custom_path=None,
        file_manager_preset="custom",
        file_manager_custom_path="/usr/bin/myfm",
        open_browser=False,
        name_mode="romaji",
    )
    settings.save_settings(path, original)
    loaded = settings.load_settings(path)
    assert loaded == original
    # On-disk shape is plain JSON with a roots list.
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["roots"][0]["kind"] == "ongoing"
    assert raw["open_browser"] is False


def test_root_path_stored_normalized_absolute(tmp_path):
    root = settings.Root(path=str(tmp_path / "a" / ".." / "shows"), kind="ongoing")
    assert Path(root.path).is_absolute()
    assert ".." not in Path(root.path).parts
    assert root.path.endswith("shows")


def test_root_is_frozen(tmp_path):
    root = settings.Root(path=str(tmp_path), kind="ongoing")
    with pytest.raises(Exception):
        root.kind = "completed"  # type: ignore[misc]


def test_load_settings_tolerates_partial_json(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"open_browser": False}), encoding="utf-8")
    s = settings.load_settings(path)
    assert s.open_browser is False
    assert s.roots == []
    assert s.player_preset == "auto"


# ---------------------------------------------------------------- state

def test_read_json_missing_returns_default(tmp_path):
    assert state.read_json(tmp_path / "nope.json", {"a": 1}) == {"a": 1}
    assert state.read_json(tmp_path / "nope.json", None) is None


def test_atomic_write_json_no_temp_left_and_overwrites(tmp_path):
    path = tmp_path / "data.json"
    state.atomic_write_json(path, {"v": 1})
    state.atomic_write_json(path, {"v": 2})
    assert json.loads(path.read_text(encoding="utf-8")) == {"v": 2}
    leftovers = [p.name for p in tmp_path.iterdir() if p.name != path.name]
    assert leftovers == []


def test_atomic_write_json_creates_parent_dirs(tmp_path):
    path = tmp_path / "deep" / "nested" / "data.json"
    state.atomic_write_json(path, [1, 2, 3])
    assert state.read_json(path, None) == [1, 2, 3]


def test_jsonl_append_and_read(tmp_path):
    path = tmp_path / "log.jsonl"
    assert state.read_jsonl(path) == []
    state.append_jsonl(path, {"event": "a", "n": 1})
    state.append_jsonl(path, {"event": "b", "n": 2})
    assert state.read_jsonl(path) == [
        {"event": "a", "n": 1},
        {"event": "b", "n": 2},
    ]


def test_read_jsonl_skips_corrupt_and_non_dict_lines(tmp_path):
    path = tmp_path / "log.jsonl"
    path.write_text(
        '{"event": "a", "n": 1}\n'
        '{"event": "b", "n"\n'  # torn middle line
        "not json at all\n"
        "[1, 2, 3]\n"  # valid JSON, not a dict
        '"a string"\n'
        "42\n"
        "\n"
        '{"event": "c", "n": 3}\n'
        "trailing garbage",
        encoding="utf-8",
    )
    assert state.read_jsonl(path) == [
        {"event": "a", "n": 1},
        {"event": "c", "n": 3},
    ]


def test_migrate_entry_key_renames_in_meta_and_favorites(tmp_path):
    meta_path = tmp_path / "meta.json"
    fav_path = tmp_path / "favorites.json"
    state.atomic_write_json(
        meta_path,
        {
            "old-key": {"title": "Old"},
            "other": {"title": "Other"},
        },
    )
    state.atomic_write_json(fav_path, ["old-key", "other"])

    state.migrate_entry_key(
        {"meta": meta_path, "favorites": fav_path}, "old-key", "new-key"
    )

    assert state.read_json(meta_path, None) == {
        "new-key": {"title": "Old"},
        "other": {"title": "Other"},
    }
    assert state.read_json(fav_path, None) == ["new-key", "other"]


def test_migrate_entry_key_missing_files_are_fine(tmp_path):
    # Should not raise when neither file exists.
    state.migrate_entry_key(
        {"meta": tmp_path / "no-meta.json", "favorites": tmp_path / "no-fav.json"},
        "old",
        "new",
    )
    assert not (tmp_path / "no-meta.json").exists()
    assert not (tmp_path / "no-fav.json").exists()


def test_migrate_entry_key_noop_when_key_absent(tmp_path):
    meta_path = tmp_path / "meta.json"
    state.atomic_write_json(meta_path, {"other": {}})
    state.migrate_entry_key({"meta": meta_path}, "absent", "new")
    assert state.read_json(meta_path, None) == {"other": {}}
