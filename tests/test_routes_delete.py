"""Delete endpoint and the counts it changes (hermetic: tmp trash only)."""

from __future__ import annotations

import os
import time

import pytest

from anime_tracker import app as app_module
from anime_tracker.trash import LinuxTrash, TrashError
from test_server import FakeClient, RecordingLauncher, meta

CHANGED = "This file changed since the page loaded. Refresh and try again."
DISC = "This show folder is itself a disc. Delete it from your file manager."
UNSAVED = "Moved to the trash, but the app could not save its record of it."


@pytest.fixture()
def http(app_dirs, tmp_path):
    app = app_module.create_app(
        client=FakeClient(),
        launcher=RecordingLauncher(),
        trash=LinuxTrash(home_trash=tmp_path / "Trash", uid=1000),
    )
    app.config["TESTING"] = True
    return app.test_client()


@pytest.fixture()
def root(tmp_path):
    path = tmp_path / "Library"
    path.mkdir()
    return path


def add_root(http, path, kind="completed"):
    resp = http.post("/api/roots", json={"path": str(path), "kind": kind})
    assert resp.status_code == 200, resp.get_json()


@pytest.fixture()
def library(http, root):
    """``library(*relpaths, content=b"")``: make files, return (http, key)."""

    def _library(*relpaths, content=b""):
        for rel in relpaths:
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        add_root(http, root)
        return http, entries_of(http)[0]["key"]

    return _library


def services_of(http):
    return http.application.extensions["tracker"]


def entries_of(http):
    return http.get("/api/library").get_json()["entries"]


def entry_of(http, key):
    return next(e for e in entries_of(http) if e["key"] == key)


def show_of(http, key):
    resp = http.get("/api/show", query_string={"key": key})
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()


def picked(http, key, *labels):
    """The request items for *labels*, as the page would send them."""
    by_label = {i["label"]: i for i in show_of(http, key)["items"]}
    return [
        {k: by_label[label][k] for k in ("group", "label", "size")}
        for label in labels
    ]


def delete(http, key, items):
    return http.post("/api/delete-episodes", json={"key": key, "items": items})


def delete_labels(http, key, *labels):
    resp = delete(http, key, picked(http, key, *labels))
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert body["failed"] == []
    return body


def watch(http, key, count):
    resp = http.post("/api/watched", json={"key": key, "count": count})
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()


def episodes(*numbers, show="Show"):
    return [f"{show}/Show - {n:02d}.mkv" for n in numbers]


def test_delete_moves_only_requested_file_and_keeps_progress(library, root, tmp_path):
    http, key = library(*episodes(1, 2, 3))
    watch(http, key, 2)

    body = delete_labels(http, key, "Show - 01.mkv")

    assert body["deleted"] == [{"group": ".", "label": "Show - 01.mkv", "size": 0}]
    assert (tmp_path / "Trash" / "files" / "Show - 01.mkv").is_file()
    assert sorted(p.name for p in (root / "Show").iterdir()) == [
        "2.txt",
        "Show - 02.mkv",
        "Show - 03.mkv",
    ]
    entry = entry_of(http, key)
    assert (entry["watched"], entry["available"], entry["known"]) == (2, 2, 3)
    assert entry["next_on_disk"] == 3


def test_unnumbered_remaining_files_stay_unwatched(library):
    http, key = library(*(f"Show/{n}.mkv" for n in ("Alpha", "Beta", "Delta", "Gamma")))
    watch(http, key, 2)

    delete_labels(http, key, "Alpha.mkv", "Beta.mkv")

    assert [i["number"] for i in show_of(http, key)["items"]] == [3, 4]
    assert entry_of(http, key)["next_on_disk"] == 3


def test_next_on_disk_is_none_when_nothing_is_left_to_watch(library):
    http, key = library(*episodes(1, 2))
    watch(http, key, 2)
    assert entry_of(http, key)["next_on_disk"] is None


def test_card_survives_deleting_last_main_episode(library):
    http, key = library("Show/Show - 01.mkv", "Show/Subs/01.ass")
    assert http.post("/api/fav", json={"key": key}).status_code == 200

    delete_labels(http, key, "Show - 01.mkv")

    entries = entries_of(http)
    assert [e["key"] for e in entries] == [key]
    assert entries[0]["favorite"] is True and entries[0]["available"] == 0


def test_auto_finish_counts_deleted_episodes(library):
    http, key = library(*episodes(*range(1, 13)))
    services_of(http).meta_store.put(
        key,
        {"pinned_id": 1, "meta": meta(total=12).to_dict(), "fetched_at": time.time()},
    )
    assert watch(http, key, 8)["auto_finished"] is False
    delete_labels(http, key, *(f"Show - {n:02d}.mkv" for n in range(1, 9)))

    assert watch(http, key, 12)["auto_finished"] is True


def test_latest_downloaded_includes_deleted(library):
    http, key = library(*episodes(1, 2, 3))

    delete_labels(http, key, "Show - 01.mkv", "Show - 02.mkv", "Show - 03.mkv")

    entry = entry_of(http, key)
    assert entry["latest_downloaded"] == 3
    assert (entry["available"], entry["known"], entry["next_on_disk"]) == (0, 3, None)


def test_restored_file_returns_to_its_place(library, root, tmp_path):
    http, key = library("Show/Alpha.mkv", "Show/Beta.mkv")
    delete_labels(http, key, "Alpha.mkv")

    os.rename(tmp_path / "Trash" / "files" / "Alpha.mkv", root / "Show" / "Alpha.mkv")
    services_of(http).invalidate()

    assert [i["number"] for i in show_of(http, key)["items"]] == [1, 2]
    assert entry_of(http, key)["known"] == 2


def test_changed_size_is_refused(library, root):
    http, key = library(*episodes(1))
    items = picked(http, key, "Show - 01.mkv")
    (root / "Show" / "Show - 01.mkv").write_bytes(b"newer download")

    body = delete(http, key, items).get_json()

    assert body == {
        "deleted": [],
        "failed": [{"label": "Show - 01.mkv", "error": CHANGED}],
    }
    assert (root / "Show" / "Show - 01.mkv").is_file()


def test_partial_failure_reports_both(library, root, monkeypatch):
    http, key = library(*episodes(1, 2))
    trash = services_of(http).trash
    real_move = trash.move

    def move(path):
        if path.name == "Show - 01.mkv":
            raise TrashError("No trash on this drive.")
        return real_move(path)

    monkeypatch.setattr(trash, "move", move)

    body = delete(
        http, key, picked(http, key, "Show - 01.mkv", "Show - 02.mkv")
    ).get_json()

    assert [i["label"] for i in body["deleted"]] == ["Show - 02.mkv"]
    assert body["failed"] == [
        {"label": "Show - 01.mkv", "error": "No trash on this drive."}
    ]
    assert (root / "Show" / "Show - 01.mkv").is_file()
    assert entry_of(http, key)["known"] == 2


def test_unsaved_record_is_reported_and_others_continue(library, monkeypatch):
    http, key = library(*episodes(1, 2))
    store = services_of(http).deletions
    real_add = store.add

    def add(record):
        if record.label == "Show - 01.mkv":
            raise OSError(28, "No space left on device", "/secret/path")
        real_add(record)

    monkeypatch.setattr(store, "add", add)

    body = delete(
        http, key, picked(http, key, "Show - 01.mkv", "Show - 02.mkv")
    ).get_json()

    assert [i["label"] for i in body["deleted"]] == ["Show - 02.mkv"]
    assert body["failed"] == [{"label": "Show - 01.mkv", "error": UNSAVED}]
    assert [r.label for r in store.records()] == ["Show - 02.mkv"]


def test_repeated_items_are_handled_once(library):
    http, key = library(*episodes(1))
    items = picked(http, key, "Show - 01.mkv")

    body = delete(http, key, items * 3).get_json()

    assert len(body["deleted"]) == 1 and body["failed"] == []
    assert len(services_of(http).deletions.records()) == 1


def test_file_name_that_is_not_utf8(library):
    name = os.fsdecode(b"ep\xff 01.mkv")
    http, key = library(f"Show/{name}")

    body = delete_labels(http, key, name)

    assert [i["label"] for i in body["deleted"]] == [name]
    assert [r.label for r in services_of(http).deletions.records()] == [name]
    assert entry_of(http, key)["known"] == 1


def test_entry_that_is_a_disc_cannot_be_deleted(http, root, make_bdmv):
    make_bdmv(root / "Movie")
    add_root(http, root)
    key = entries_of(http)[0]["key"]
    (item,) = show_of(http, key)["items"]
    assert item["deletable"] is False

    body = delete(http, key, picked(http, key, "Movie")).get_json()

    assert body == {"deleted": [], "failed": [{"label": "Movie", "error": DISC}]}
    assert (root / "Movie" / "BDMV").is_dir()


def test_disc_inside_a_show_is_deletable(library, root, make_bdmv):
    make_bdmv(root / "Show" / "Disc 1")
    http, key = library("Show/Show - 01.mkv")

    delete_labels(http, key, "Disc 1")

    assert not (root / "Show" / "Disc 1").exists()


@pytest.mark.parametrize(
    "items",
    [
        None,
        [],
        "x",
        [{}],
        ["a"],
        [{"group": ".", "label": "a", "size": True}],
        [{"group": ".", "label": "a", "size": 1.0}],
        [{"group": ".", "label": ["a"], "size": 0}],
        [{"group": None, "label": "a", "size": 0}],
    ],
)
def test_bad_items_400(library, root, items):
    http, key = library(*episodes(1))
    resp = delete(http, key, items)
    assert resp.status_code == 400
    assert resp.get_json()["error"]
    assert (root / "Show" / "Show - 01.mkv").is_file()


def test_unknown_key_is_404(library):
    http, _key = library(*episodes(1))
    items = [{"group": ".", "label": "a", "size": 0}]
    assert delete(http, "/nope", items).status_code == 404


def test_path_like_labels_match_nothing(library, root):
    http, key = library("Show/ep.mkv", "Other/ep.mkv")
    key = next(e["key"] for e in entries_of(http) if e["name"] == "Show")
    items = [{"group": ".", "label": "../Other/ep.mkv", "size": 0}]

    body = delete(http, key, items).get_json()

    assert body["failed"] == [{"label": "../Other/ep.mkv", "error": CHANGED}]
    assert (root / "Other" / "ep.mkv").is_file()


@pytest.fixture()
def other_root(http, tmp_path):
    path = tmp_path / "Other"
    path.mkdir()
    add_root(http, path, "ongoing")
    return path


def move(http, key, dest):
    return http.post("/api/move", json={"key": key, "dest_root": str(dest)})


def test_move_carries_deletion_records(library, other_root):
    http, key = library(*episodes(1, 2))
    delete_labels(http, key, "Show - 01.mkv")

    resp = move(http, key, other_root)

    assert resp.status_code == 200, resp.get_json()
    assert entry_of(http, resp.get_json()["key"])["known"] == 2


def test_move_succeeds_when_records_cannot_be_rewritten(
    library, other_root, monkeypatch
):
    http, key = library(*episodes(1, 2))

    def migrate_entry(old_key, new_key):
        raise OSError("disk full")

    monkeypatch.setattr(services_of(http).deletions, "migrate_entry", migrate_entry)

    resp = move(http, key, other_root)

    assert resp.status_code == 200, resp.get_json()
    assert (other_root / "Show").is_dir()


def test_delete_and_move_hold_the_delete_lock(library, other_root, monkeypatch):
    http, key = library(*episodes(1, 2))
    services = services_of(http)
    held = []

    def watch_lock(target, name):
        real = getattr(target, name)

        def wrapper(*args):
            held.append((name, services.delete_lock.locked()))
            return real(*args)

        monkeypatch.setattr(target, name, wrapper)

    watch_lock(services.trash, "move")
    watch_lock(services.deletions, "migrate_entry")

    delete_labels(http, key, "Show - 01.mkv")
    assert move(http, key, other_root).status_code == 200

    assert held == [("move", True), ("migrate_entry", True)]
    assert not services.delete_lock.locked()
