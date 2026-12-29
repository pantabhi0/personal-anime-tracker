"""Shows whose folder is renamed or moved outside the app keep their state."""

from __future__ import annotations

import json
import os
import shutil

import pytest

from anime_tracker import app as app_module
from anime_tracker import folders, metadata, moves, tracking
from anime_tracker.trash import LinuxTrash


class NoNetwork:
    last_error = ""

    def fetch_by_id(self, anilist_id):
        return metadata.AniListEntry(
            anilist_id=anilist_id, title_romaji=f"Title {anilist_id}", total_episodes=12
        )

    def search(self, query):
        return []

    def fetch_bulk(self, ids):
        return {}


def make_show(folder, *sizes):
    folder.mkdir(parents=True)
    for number, size in enumerate(sizes, start=1):
        (folder / f"Ep - {number:02}.mkv").write_bytes(b"x" * size)
    return folder


class Library:
    """One app over one library folder; ``restart`` starts the app afresh."""

    def __init__(self, tmp_path):
        self.tmp_path = tmp_path
        self.root = tmp_path / "Shows"
        self.root.mkdir()
        self.restart()
        self.add_root(self.root)

    def restart(self):
        app = app_module.create_app(
            client=NoNetwork(),
            launcher=lambda argv: argv,
            trash=LinuxTrash(home_trash=self.tmp_path / "Trash", uid=1000),
        )
        self.services = app.extensions["tracker"]
        self.http = app.test_client()

    def add_root(self, path):
        self.post("roots", path=str(path), kind="completed")

    def post(self, route, **body):
        resp = self.http.post(f"/api/{route}", json=body)
        assert resp.status_code == 200, resp.get_json()
        return resp.get_json()

    def shows(self):
        self.services.invalidate()
        entries = self.http.get("/api/library").get_json()["entries"]
        return {e["name"]: e for e in entries}

    def mark_all(self, name, pin=7):
        """Give the show every mark there is."""
        key = self.shows()[name]["key"]
        self.post("pin", key=key, anilist_id=pin)
        self.post("watched", key=key, count=1)
        self.post("fav", key=key)
        self.post("flag", key=key, name="on_hold", value=True)
        self.post("finish", key=key, finished=True)
        self.shows()

    def pin_of(self, name):
        return self.services.meta_store.pinned_id(self.shows()[name]["key"])


@pytest.fixture()
def lib(app_dirs, tmp_path):
    return Library(tmp_path)


def marks(show):
    return (show["favorite"], show["on_hold"], show["finished"])


ALL = (True, True, True)
NONE = (False, False, False)


@pytest.mark.parametrize("restart", [False, True])
def test_renamed_folder_keeps_everything(lib, restart):
    make_show(lib.root / "Old", 11, 12)
    lib.mark_all("Old")
    before = lib.shows()["Old"]
    (lib.root / "Old").rename(lib.root / "New")
    if restart:
        lib.restart()
    after = lib.shows()["New"]
    assert marks(after) == ALL
    assert lib.pin_of("New") == 7
    for field in ("watched", "finished_at", "rewatches", "total", "title_romaji"):
        assert after[field] == before[field]
    # The finished list follows too, instead of keeping a row for the old name.
    finished = lib.http.get("/api/library").get_json()["finished"]
    assert [(f["key"], f["name"]) for f in finished] == [(after["key"], "New")]
    # History drives undo, and the Watching order by folder name.
    history = lib.http.get("/api/history").get_json()["entries"]
    assert {h["name"] for h in history} == {"New"}
    assert lib.post("undo", key=after["key"]) == {"watched": 0}


def test_renamed_parent_folder_keeps_every_show(lib):
    make_show(lib.root / "Series" / "One", 11)
    make_show(lib.root / "Series" / "Two", 21)
    lib.mark_all("One", pin=1)
    lib.mark_all("Two", pin=2)
    (lib.root / "Series").rename(lib.root / "Saga")
    assert marks(lib.shows()["One"]) == marks(lib.shows()["Two"]) == ALL
    assert (lib.pin_of("One"), lib.pin_of("Two")) == (1, 2)


def test_folder_moved_to_another_library_folder(lib, tmp_path):
    other = tmp_path / "Other"
    other.mkdir()
    lib.add_root(other)
    make_show(lib.root / "Show", 11)
    lib.mark_all("Show")
    (lib.root / "Show").rename(other / "Show")
    show = lib.shows()["Show"]
    assert show["root_path"] == str(other)
    assert marks(show) == ALL


def test_deleted_episodes_stay_counted_after_a_rename(lib):
    make_show(lib.root / "Old", 11, 12)
    key = lib.shows()["Old"]["key"]
    lib.post("delete-episodes", key=key, items=[{"group": ".", "label": "Ep - 01.mkv", "size": 11}])
    assert lib.shows()["Old"]["known"] == 2
    (lib.root / "Old").rename(lib.root / "New")
    show = lib.shows()["New"]
    assert (show["available"], show["known"]) == (1, 2)


def test_rename_with_new_and_renamed_episodes(lib):
    old = make_show(lib.root / "Old", 11, 12)
    lib.mark_all("Old")
    (old / "Ep - 01.mkv").rename(old / "First.mkv")
    (old / "Ep - 03.mkv").write_bytes(b"x" * 13)
    old.rename(lib.root / "New")
    assert marks(lib.shows()["New"]) == ALL


def without_file_ids(monkeypatch):
    """Like a drive whose folders have no lasting id."""
    monkeypatch.setattr(folders, "_folder_id", lambda path: (None, None))


def test_same_files_are_enough_without_file_ids(lib, monkeypatch):
    without_file_ids(monkeypatch)
    make_show(lib.root / "Old", 11, 12)
    lib.mark_all("Old")
    (lib.root / "Old").rename(lib.root / "New")
    assert marks(lib.shows()["New"]) == ALL


def test_unclear_match_moves_nothing(lib, monkeypatch):
    without_file_ids(monkeypatch)
    make_show(lib.root / "Old", 11)
    lib.mark_all("Old")
    (lib.root / "Old").rename(lib.root / "New 1")
    shutil.copytree(lib.root / "New 1", lib.root / "New 2")
    shows = lib.shows()
    assert marks(shows["New 1"]) == marks(shows["New 2"]) == NONE


def test_reused_folder_id_is_not_a_rename(lib, monkeypatch):
    # File systems give a deleted folder's id to the next new folder.
    monkeypatch.setattr(folders, "_folder_id", lambda path: (5, os.stat(path).st_mtime_ns))
    old = make_show(lib.root / "Old", 11)
    os.utime(old, ns=(1, 1))
    lib.mark_all("Old")
    shutil.rmtree(old)
    make_show(lib.root / "Unrelated", 99)
    assert marks(lib.shows()["Unrelated"]) == NONE


def test_copy_does_not_take_the_marks(lib):
    make_show(lib.root / "Old", 11)
    lib.mark_all("Old")
    shutil.copytree(lib.root / "Old", lib.root / "Copy")
    shows = lib.shows()
    assert marks(shows["Old"]) == ALL
    assert marks(shows["Copy"]) == NONE


def test_only_the_case_of_the_name_changes(lib):
    make_show(lib.root / "show", 11)
    lib.mark_all("show")
    (lib.root / "show").rename(lib.root / "Show")
    assert marks(lib.shows()["Show"]) == ALL


def test_names_passed_along_a_chain(lib):
    make_show(lib.root / "A", 11)
    make_show(lib.root / "B", 21)
    lib.mark_all("A", pin=1)
    lib.post("pin", key=lib.shows()["B"]["key"], anilist_id=2)
    (lib.root / "B").rename(lib.root / "C")
    (lib.root / "A").rename(lib.root / "B")
    shows = lib.shows()
    assert marks(shows["B"]) == ALL
    assert marks(shows["C"]) == NONE
    assert (lib.pin_of("B"), lib.pin_of("C")) == (1, 2)


def test_rename_onto_a_name_with_lost_marks_keeps_them(lib, app_dirs):
    # Marks lost to a rename before the app followed them are still saved
    # under the first name, so renaming the folder back finds them again.
    make_show(lib.root / "First", 11)
    lib.mark_all("First")
    (lib.root / "First").rename(lib.root / "Second")
    (app_dirs["data"] / "folders.json").unlink()
    lib.restart()
    assert marks(lib.shows()["Second"]) == NONE
    (lib.root / "Second").rename(lib.root / "First")
    assert marks(lib.shows()["First"]) == ALL
    assert lib.pin_of("First") == 7


def test_marks_already_on_the_new_name_are_kept(lib, app_dirs):
    make_show(lib.root / "First", 11)
    lib.mark_all("First", pin=7)
    (lib.root / "First").rename(lib.root / "Second")
    (app_dirs["data"] / "folders.json").unlink()
    lib.restart()
    key = lib.shows()["Second"]["key"]
    lib.post("flag", key=key, name="hide_missing", value=True)
    lib.services.meta_store.put(key, {"pinned_id": None, "meta": None, "fetched_at": 1.0})
    (lib.root / "Second").rename(lib.root / "First")
    show = lib.shows()["First"]
    assert show["on_hold"] is True and show["hide_missing"] is True
    assert lib.pin_of("First") == 7


def test_missing_drive_then_back(lib, tmp_path):
    make_show(lib.root / "Show", 11)
    lib.mark_all("Show")
    lib.root.rename(tmp_path / "unplugged")
    assert lib.shows() == {}
    (tmp_path / "unplugged").rename(lib.root)
    assert marks(lib.shows()["Show"]) == ALL


@pytest.mark.parametrize("name", ["meta.json", "favorites.json", "flags.json"])
def test_damaged_state_file_does_not_stop_the_others(lib, app_dirs, name):
    make_show(lib.root / "Old", 11)
    lib.mark_all("Old")
    (app_dirs["data"] / name).write_text("{oops")
    (lib.root / "Old").rename(lib.root / "New")
    show = lib.shows()["New"]
    kept = {"favorites.json": show["favorite"], "flags.json": show["on_hold"]}
    assert show["finished"] is True
    assert all(value is (file != name) for file, value in kept.items())
    assert (app_dirs["data"] / name).read_text() == "{oops"


@pytest.mark.parametrize("content", ["{oops", "[]", '{"/x": 3, "/y": {"items": 1}}'])
def test_damaged_folder_list_is_rebuilt(lib, app_dirs, content):
    make_show(lib.root / "Old", 11)
    lib.mark_all("Old")
    (app_dirs["data"] / "folders.json").write_text(content)
    lib.restart()
    assert marks(lib.shows()["Old"]) == ALL
    (lib.root / "Old").rename(lib.root / "New")
    assert marks(lib.shows()["New"]) == ALL


def test_failed_write_is_tried_again(lib, monkeypatch):
    make_show(lib.root / "Old", 11)
    lib.mark_all("Old")
    (lib.root / "Old").rename(lib.root / "New")
    real = tracking.rename_in_log

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(tracking, "rename_in_log", fail)
    assert lib.shows()["New"]["finished"] is False
    monkeypatch.setattr(tracking, "rename_in_log", real)
    assert marks(lib.shows()["New"]) == ALL


def test_nothing_is_followed_while_the_app_moves_a_folder(lib):
    make_show(lib.root / "Old", 11)
    lib.mark_all("Old")
    (lib.root / "Old").rename(lib.root / "New")
    with lib.services.delete_lock:
        assert marks(lib.shows()["New"]) == NONE
    assert marks(lib.shows()["New"]) == ALL


def test_rename_in_log_keeps_unreadable_lines(tmp_path):
    log = tmp_path / "log.jsonl"
    log.write_text('{"key": "/a", "name": "a", "title": "a"}\n{torn\n{"key": "/b", "name": "a"}\n')
    tracking.rename_in_log(log, "/a", "/c")
    first, torn, other = log.read_text().splitlines()
    assert json.loads(first) == {"key": "/c", "name": "c", "title": "c"}
    assert torn == "{torn"
    assert json.loads(other) == {"key": "/b", "name": "a"}


@pytest.mark.parametrize("same_drive", [True, False])
def test_move_in_the_app_keeps_everything(lib, tmp_path, monkeypatch, same_drive):
    monkeypatch.setattr(moves, "_same_volume", lambda a, b: same_drive)
    other = tmp_path / "Other"
    other.mkdir()
    lib.add_root(other)
    make_show(lib.root / "Show", 11, 12)
    lib.mark_all("Show")
    before = lib.shows()["Show"]
    reply = lib.post("move", key=before["key"], dest_root=str(other))
    assert "warning" not in reply
    after = lib.shows()["Show"]
    assert after["key"] == reply["key"] != before["key"]
    assert marks(after) == ALL
    assert after["finished_at"] == before["finished_at"]
    finished = lib.http.get("/api/library").get_json()["finished"]
    assert [f["key"] for f in finished] == [after["key"]]
    assert lib.post("undo", key=after["key"]) == {"watched": 0}


def test_move_in_the_app_warns_when_the_logs_cannot_follow(lib, tmp_path, monkeypatch):
    other = tmp_path / "Other"
    other.mkdir()
    lib.add_root(other)
    make_show(lib.root / "Show", 11)
    lib.mark_all("Show")

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(tracking, "rename_in_log", fail)
    key = lib.shows()["Show"]["key"]
    assert "history" in lib.post("move", key=key, dest_root=str(other))["warning"]
    show = lib.shows()["Show"]
    assert (show["favorite"], show["on_hold"]) == (True, True)
