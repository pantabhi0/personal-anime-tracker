"""Delete endpoint and the counts it changes (hermetic: tmp trash only)."""

from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import replace

import pytest

from anime_tracker import app as app_module
from anime_tracker.trash import LinuxTrash, TrashedCopy, TrashError
from test_server import FakeClient, RecordingLauncher, meta
from test_trash import nest

CHANGED = "This file changed since the page loaded. Refresh and try again."
DISC = "This show folder is itself a disc. Delete it from your file manager."
UNSAVED = "Moved to the trash, but the app could not save its record of it."
STOPPED = "Not deleted, because the app could not save its record of deleted episodes."
LINKED = (
    "This episode is in a linked folder outside this show. "
    "Delete it from your file manager."
)
LOST = (
    "Deleted, but the app cannot find it in the trash. "
    "It may have been removed permanently."
)
AFTER_LOST = "Not deleted, because the previous file could not be found in the trash."
LOST_UNSAVED = (
    "Deleted, but the app cannot find it in the trash and could not save its "
    "record of it. It may have been removed permanently."
)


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


def failure(label, error, group="."):
    return {"group": group, "label": label, "error": error}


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
        "failed": [failure("Show - 01.mkv", CHANGED)],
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
    assert body["failed"] == [failure("Show - 01.mkv", "No trash on this drive.")]
    assert (root / "Show" / "Show - 01.mkv").is_file()
    assert entry_of(http, key)["known"] == 2


@pytest.mark.parametrize(
    "problem",
    [
        OSError(28, "No space left on device", "/secret/path"),
        RecursionError("maximum recursion depth exceeded"),  # a deeply nested file
    ],
    ids=["disk", "nested"],
)
def test_unsaved_record_stops_the_batch(
    library, root, tmp_path, monkeypatch, problem
):
    http, key = library(*episodes(1, 2, 3))
    store = services_of(http).deletions

    def add(record):
        raise problem

    monkeypatch.setattr(store, "add", add)
    labels = [f"Show - {n:02d}.mkv" for n in (1, 2, 3)]

    body = delete(http, key, picked(http, key, *labels)).get_json()

    assert body == {
        "deleted": [],
        "failed": [
            failure(labels[0], UNSAVED),
            failure(labels[1], STOPPED),
            failure(labels[2], STOPPED),
        ],
    }
    assert [p.name for p in (tmp_path / "Trash" / "files").iterdir()] == [labels[0]]
    assert (root / "Show" / labels[1]).is_file()
    assert (root / "Show" / labels[2]).is_file()


def lose_files(http, monkeypatch):
    """A trash that deletes for good, so no trashed copy can be found."""

    def move(path):
        size = path.stat().st_size
        path.unlink()
        return TrashedCopy(None, None, str(path), "", size)

    monkeypatch.setattr(services_of(http).trash, "move", move)


def test_file_missing_from_the_trash_stops_the_batch(library, root, monkeypatch):
    http, key = library(*episodes(1, 2, 3))
    labels = [f"Show - {n:02d}.mkv" for n in (1, 2, 3)]
    items = picked(http, key, *labels)
    lose_files(http, monkeypatch)

    body = delete(http, key, items).get_json()

    assert body == {
        "deleted": [],
        "failed": [
            failure(labels[0], LOST),
            failure(labels[1], AFTER_LOST),
            failure(labels[2], AFTER_LOST),
        ],
    }
    assert sorted(p.name for p in (root / "Show").iterdir()) == labels[1:]
    records = services_of(http).deletions.records()
    assert [r.label for r in records] == labels[:1]
    assert [i["number"] for i in show_of(http, key)["items"]] == [2, 3]


def test_lost_file_without_a_record_still_says_it_may_be_gone(
    library, root, monkeypatch
):
    http, key = library(*episodes(1, 2))
    labels = [f"Show - {n:02d}.mkv" for n in (1, 2)]
    items = picked(http, key, *labels)
    lose_files(http, monkeypatch)

    def add(record):
        raise OSError(28, "No space left on device", "/secret/path")

    monkeypatch.setattr(services_of(http).deletions, "add", add)

    body = delete(http, key, items).get_json()

    assert body == {
        "deleted": [],
        "failed": [
            failure(labels[0], LOST_UNSAVED),
            failure(labels[1], AFTER_LOST),
        ],
    }
    assert [p.name for p in (root / "Show").iterdir()] == labels[1:]


def test_failed_rows_name_their_group(library):
    http, key = library("Show/Season 1/01.mkv", "Show/Season 2/01.mkv")
    items = [
        {"group": group, "label": "01.mkv", "size": 9}
        for group in ("Season 1", "Season 2")
    ]

    body = delete(http, key, items).get_json()

    assert body["failed"] == [
        failure("01.mkv", CHANGED, "Season 1"),
        failure("01.mkv", CHANGED, "Season 2"),
    ]


def link(path, target):
    try:
        os.symlink(target, path, target_is_directory=target.is_dir())
    except OSError:
        pytest.skip("symlinks are not available")


def test_file_in_a_folder_linked_from_another_show_is_kept(http, root):
    for name in ("A", "B"):
        (root / name).mkdir()
        (root / name / f"{name} - 01.mkv").touch()
    link(root / "A" / "linkB", root / "B")
    add_root(http, root)
    keys = {e["name"]: e["key"] for e in entries_of(http)}
    before = entry_of(http, keys["B"])
    deletable = {
        i["label"]: i["deletable"] for i in show_of(http, keys["A"])["items"]
    }
    assert deletable == {"A - 01.mkv": True, "B - 01.mkv": False}

    body = delete(http, keys["A"], picked(http, keys["A"], "B - 01.mkv")).get_json()

    assert body == {
        "deleted": [],
        "failed": [failure("B - 01.mkv", LINKED, "linkB")],
    }
    assert (root / "B" / "B - 01.mkv").is_file()
    assert entry_of(http, keys["B"]) == before
    assert services_of(http).deletions.records() == []


def test_link_that_stays_inside_the_show_is_deletable(library, root):
    (root / "Show" / "real").mkdir(parents=True)
    (root / "Show" / "real" / "extra.mkv").touch()
    link(root / "Show" / "alias", root / "Show" / "real")
    http, key = library("Show/Show - 01.mkv")
    items = [i for i in show_of(http, key)["items"] if i["group"] == "alias"]
    assert [i["deletable"] for i in items] == [True]

    body = delete(http, key, items).get_json()

    assert body["failed"] == []
    assert not (root / "Show" / "real" / "extra.mkv").exists()


def test_linked_file_directly_in_the_show_moves_only_the_link(
    library, root, tmp_path
):
    target = tmp_path / "elsewhere.mkv"
    target.touch()
    (root / "Show").mkdir()
    link(root / "Show" / "Show - 02.mkv", target)
    http, key = library("Show/Show - 01.mkv")

    delete_labels(http, key, "Show - 02.mkv")

    assert target.is_file()
    assert not os.path.lexists(root / "Show" / "Show - 02.mkv")


def test_root_reached_through_a_link_allows_deletion(http, root, tmp_path):
    (root / "Show" / "Season 1").mkdir(parents=True)
    (root / "Show" / "Show - 01.mkv").touch()
    (root / "Show" / "Season 1" / "Show - 02.mkv").touch()
    link(tmp_path / "Link", root)
    add_root(http, tmp_path / "Link")
    key = entries_of(http)[0]["key"]

    delete_labels(http, key, "Show - 01.mkv", "Show - 02.mkv")

    assert not (root / "Show" / "Show - 01.mkv").exists()
    assert not (root / "Show" / "Season 1" / "Show - 02.mkv").exists()


def test_item_whose_folder_cannot_be_resolved_is_not_deletable(library, root):
    http, key = library("Show/Show - 01.mkv", "Show/Season 1/Show - 02.mkv")
    assert [i["deletable"] for i in show_of(http, key)["items"]] == [True, True]

    shutil.rmtree(root / "Show" / "Season 1")  # the scan is still cached

    assert [i["deletable"] for i in show_of(http, key)["items"]] == [True, False]


def test_repeated_items_are_handled_once(library):
    http, key = library(*episodes(1))
    items = picked(http, key, "Show - 01.mkv")

    body = delete(http, key, items * 3).get_json()

    assert len(body["deleted"]) == 1 and body["failed"] == []
    assert len(services_of(http).deletions.records()) == 1


@pytest.mark.skipif(os.name == "nt", reason="Windows names cannot hold bytes that are not UTF-8")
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

    assert body == {"deleted": [], "failed": [failure("Movie", DISC)]}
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

    assert body["failed"] == [failure("../Other/ep.mkv", CHANGED)]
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


RECORDS_WARNING = (
    "Moved, but the app could not update its record of deleted episodes. "
    "Episode numbers may be wrong, so check the list before deleting watched "
    "episodes."
)
DETAILS_WARNING = (
    "Moved, but the app could not carry over all of this show's details, marks or history."
)
BOTH_WARNING = (
    "Moved, but the app could not update its record of deleted episodes or "
    "carry over all of this show's details, marks or history. Episode numbers may "
    "be wrong, so check the list before deleting watched episodes."
)


def unnumbered_with_two_deleted(library):
    """Four unnumbered files, two watched and then deleted."""
    http, key = library(*(f"Show/{n}.mkv" for n in "abcd"))
    watch(http, key, 2)
    delete_labels(http, key, "a.mkv", "b.mkv")
    return http, key


def assert_moved_with_numbers(http, resp, other_root):
    assert resp.status_code == 200, resp.get_json()
    key = resp.get_json()["key"]
    assert resp.get_json()["ok"] is True
    assert (other_root / "Show" / "c.mkv").is_file()
    # No invalidate here: the move itself must have dropped the cache.
    items = show_of(http, key)["items"]
    assert [(i["label"], i["number"]) for i in items] == [("c.mkv", 3), ("d.mkv", 4)]


def test_clean_move_has_no_warning(library, other_root):
    http, key = library(*episodes(1, 2))

    resp = move(http, key, other_root)

    assert set(resp.get_json()) == {"ok", "key", "folder"}


# Short ids: Windows limits the size of the variable pytest puts them in.
@pytest.mark.parametrize(
    "content",
    [b"{bad", b"\xff\xfe", b"[" * 100_000],
    ids=["bad-json", "not-utf8", "too-deep"],
)
def test_move_with_damaged_metadata_keeps_the_numbers(library, other_root, content):
    http, key = unnumbered_with_two_deleted(library)
    services_of(http).meta_path.write_bytes(content)

    resp = move(http, key, other_root)

    assert_moved_with_numbers(http, resp, other_root)
    assert resp.get_json()["warning"] == DETAILS_WARNING


def test_move_with_locked_favorites_keeps_the_numbers(
    library, other_root, monkeypatch
):
    http, key = unnumbered_with_two_deleted(library)
    assert http.post("/api/fav", json={"key": key}).status_code == 200
    real_replace = os.replace

    def replace_file(source, target):
        if str(target).endswith("favorites.json"):
            raise PermissionError(13, "in use", str(target))
        return real_replace(source, target)

    monkeypatch.setattr(os, "replace", replace_file)

    resp = move(http, key, other_root)

    assert_moved_with_numbers(http, resp, other_root)
    assert resp.get_json()["warning"] == DETAILS_WARNING


def break_record_migration(http, monkeypatch):
    def migrate_entry(old_key, new_key):
        raise OSError(28, "No space left on device", "/secret/path")

    monkeypatch.setattr(services_of(http).deletions, "migrate_entry", migrate_entry)


def test_move_warns_when_records_cannot_be_rewritten(
    library, other_root, monkeypatch
):
    http, key = library(*episodes(1, 2))
    assert http.post("/api/fav", json={"key": key}).status_code == 200
    break_record_migration(http, monkeypatch)

    resp = move(http, key, other_root)

    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["warning"] == RECORDS_WARNING
    # The favorite is carried over all the same.
    assert entry_of(http, resp.get_json()["key"])["favorite"] is True


def test_move_warns_once_about_both_failures(library, other_root, monkeypatch):
    http, key = library(*episodes(1, 2))
    watch(http, key, 1)  # makes the data folder
    services_of(http).meta_path.write_text("{bad")
    break_record_migration(http, monkeypatch)

    resp = move(http, key, other_root)

    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["warning"] == BOTH_WARNING


def test_library_loads_with_a_deeply_nested_record_file(library):
    http, key = library(*episodes(1, 2))
    path = services_of(http).data_dir / "deletions.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"[" * 100_000)

    assert [e["key"] for e in entries_of(http)] == [key]
    delete_labels(http, key, "Show - 01.mkv")

    assert path.with_name("deletions.json.bad").read_bytes() == b"[" * 100_000
    assert len(services_of(http).deletions.records()) == 1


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


def trash_of(http):
    resp = http.get("/api/trash")
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()


def empty(http):
    resp = http.post("/api/trash/empty", json={"confirm": True})
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()


def emptied_flags(http):
    return {r.label: r.emptied for r in services_of(http).deletions.records()}


def trashed_two(library):
    """A 3-episode show, 5 bytes each, with the first two deleted."""
    http, key = library(*episodes(1, 2, 3), content=b"12345")
    delete_labels(http, key, "Show - 01.mkv", "Show - 02.mkv")
    return http, key


def test_empty_removes_only_app_files(library, tmp_path):
    http, _key = trashed_two(library)
    other = tmp_path / "Trash" / "files" / "Show - 01 9.mkv"
    other.write_bytes(b"12345")
    other_info = tmp_path / "Trash" / "info" / "Show - 01 9.mkv.trashinfo"
    other_info.write_text(
        "[Trash Info]\nPath=/x/Show%20-%2001%209.mkv\n"
        "DeletionDate=2026-01-01T00:00:00\n"
    )

    assert trash_of(http) == {"count": 2, "size": 10}
    assert empty(http) == {"removed": 2, "freed": 10, "left": []}

    assert list((tmp_path / "Trash" / "files").iterdir()) == [other]
    assert list((tmp_path / "Trash" / "info").iterdir()) == [other_info]
    assert trash_of(http) == {"count": 0, "size": 0}
    assert emptied_flags(http) == {"Show - 01.mkv": True, "Show - 02.mkv": True}
    assert empty(http) == {"removed": 0, "freed": 0, "left": []}


def test_counts_stay_right_after_emptying(library):
    http, key = trashed_two(library)
    before = entry_of(http, key)

    empty(http)
    services_of(http).invalidate()

    assert before["known"] == 3
    assert entry_of(http, key) == before


def test_unidentified_copy_is_left_and_reported(library, tmp_path):
    http, key = library(*episodes(1), content=b"12345")
    delete_labels(http, key, "Show - 01.mkv")
    copy = tmp_path / "Trash" / "files" / "Show - 01.mkv"
    copy.write_bytes(b"something else")

    assert trash_of(http) == {"count": 0, "size": 0}
    assert empty(http) == {"removed": 0, "freed": 0, "left": ["Show - 01.mkv"]}

    assert copy.read_bytes() == b"something else"
    assert emptied_flags(http) == {"Show - 01.mkv": False}


def test_already_emptied_elsewhere_is_silent(library, tmp_path):
    http, _key = trashed_two(library)
    for folder in ("files", "info"):
        for path in (tmp_path / "Trash" / folder).iterdir():
            path.unlink()

    assert trash_of(http) == {"count": 0, "size": 0}
    assert empty(http) == {"removed": 0, "freed": 0, "left": []}
    # Not marked: the drive may only be unplugged.
    assert emptied_flags(http) == {"Show - 01.mkv": False, "Show - 02.mkv": False}


def test_reused_trash_name_counts_once(library, root, tmp_path):
    http, key = library(*episodes(1), content=b"12345")
    delete_labels(http, key, "Show - 01.mkv")
    for folder in ("files", "info"):
        for path in (tmp_path / "Trash" / folder).iterdir():
            path.unlink()
    (root / "Show" / "Show - 01.mkv").write_bytes(b"1234567")
    delete_labels(http, key, "Show - 01.mkv")

    assert trash_of(http) == {"count": 1, "size": 7}
    assert empty(http) == {"removed": 1, "freed": 7, "left": []}


def test_records_sharing_a_copy_are_removed_once(library):
    http, key = library(*episodes(1), content=b"12345")
    delete_labels(http, key, "Show - 01.mkv")
    store = services_of(http).deletions
    (record,) = store.records()
    store.add(replace(record, id="twin"))

    assert trash_of(http) == {"count": 1, "size": 5}
    assert empty(http) == {"removed": 1, "freed": 5, "left": []}
    assert [r.emptied for r in store.records()] == [True, True]


@pytest.mark.parametrize("failure_mode", [False, OSError(5, "I/O error", "/secret")])
def test_one_failed_purge_does_not_stop_the_others(
    library, monkeypatch, failure_mode
):
    http, _key = trashed_two(library)
    trash = services_of(http).trash
    real_purge = trash.purge

    def purge(copy):
        if not copy.trashed_path.endswith("Show - 01.mkv"):
            return real_purge(copy)
        if isinstance(failure_mode, Exception):
            raise failure_mode
        return failure_mode

    monkeypatch.setattr(trash, "purge", purge)

    assert empty(http) == {"removed": 1, "freed": 5, "left": ["Show - 01.mkv"]}
    assert emptied_flags(http) == {"Show - 01.mkv": False, "Show - 02.mkv": True}


def test_unsaved_emptied_mark_still_counts_as_removed(
    library, tmp_path, monkeypatch
):
    http, _key = trashed_two(library)

    def mark_emptied(ids):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(services_of(http).deletions, "mark_emptied", mark_emptied)

    assert empty(http) == {"removed": 2, "freed": 10, "left": []}
    assert list((tmp_path / "Trash" / "files").iterdir()) == []
    assert trash_of(http) == {"count": 0, "size": 0}


def test_each_copy_is_marked_as_soon_as_it_is_purged(library, monkeypatch):
    http, _key = trashed_two(library)
    services = services_of(http)
    calls = []

    def spy(target, name):
        real = getattr(target, name)

        def wrapper(arg):
            calls.append((name, services.delete_lock.locked()))
            return real(arg)

        monkeypatch.setattr(target, name, wrapper)

    spy(services.trash, "purge")
    spy(services.deletions, "mark_emptied")

    empty(http)

    assert calls == [("purge", True), ("mark_emptied", True)] * 2
    assert not services.delete_lock.locked()


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"json": {}},
        {"json": {"confirm": "true"}},
        {"json": {"confirm": 1}},
        {"data": '{"confirm": true}', "content_type": "text/plain"},
    ],
)
def test_empty_needs_json_confirmation(library, tmp_path, kwargs):
    http, key = library(*episodes(1))
    delete_labels(http, key, "Show - 01.mkv")

    resp = http.post("/api/trash/empty", **kwargs)

    assert resp.status_code == 400
    assert resp.get_json()["error"]
    assert (tmp_path / "Trash" / "files" / "Show - 01.mkv").is_file()


@pytest.mark.parametrize("target", ["outside", "neighbour", "other record"])
def test_edited_record_cannot_delete_another_file(
    library, app_dirs, tmp_path, target
):
    http, _key = trashed_two(library)
    files = tmp_path / "Trash" / "files"
    if target == "outside":
        victim = tmp_path / "precious.mkv"
        victim.write_bytes(b"12345")
    elif target == "neighbour":
        victim = files / "unrelated.mkv"
        victim.write_bytes(b"12345")
    else:
        victim = files / "Show - 02.mkv"
    path = services_of(http).deletions._path
    rows = json.loads(path.read_text())
    rows[0]["copy"]["trashed_path"] = str(victim)
    path.write_text(json.dumps(rows))

    assert trash_of(http) == {"count": 1, "size": 5}
    assert empty(http) == {"removed": 1, "freed": 5, "left": ["Show - 01.mkv"]}

    assert (files / "Show - 01.mkv").is_file()
    if target != "other record":
        assert victim.read_bytes() == b"12345"


@pytest.mark.skipif(os.name == "nt", reason="cannot create paths over 260 characters on Windows")
def test_over_deep_copy_does_not_break_the_routes(library, tmp_path):
    http, _key = trashed_two(library)
    copy = tmp_path / "Trash" / "files" / "Show - 01.mkv"
    copy.unlink()
    folders = nest(copy)
    try:
        assert trash_of(http) == {"count": 1, "size": 5}
        assert empty(http) == {"removed": 1, "freed": 5, "left": ["Show - 01.mkv"]}
        assert copy.is_dir()
    finally:
        for folder in reversed(folders):
            folder.rmdir()


def test_symlinked_episode_counts_the_link_only(library, root, tmp_path):
    target = tmp_path / "elsewhere.mkv"
    target.write_bytes(b"x" * 1000)
    (root / "Show").mkdir()
    link(root / "Show" / "Show - 02.mkv", target)
    http, key = library("Show/Show - 01.mkv")
    delete_labels(http, key, "Show - 02.mkv")
    (record,) = services_of(http).deletions.records()
    assert record.copy.size != record.size

    assert trash_of(http) == {"count": 1, "size": record.copy.size}
    assert empty(http) == {"removed": 1, "freed": record.copy.size, "left": []}
    assert target.read_bytes() == b"x" * 1000


@pytest.mark.parametrize("second", ["Show/Show S02E0{}.mkv", "Show/Season 2/0{}.mkv"])
def test_next_season_is_unwatched_after_the_first(library, second):
    first = [f"Show/Show S01E0{n}.mkv" for n in (1, 2, 3)]
    http, key = library(*first, *(second.format(n) for n in (1, 2, 3)))
    watch(http, key, 3)
    show = show_of(http, key)
    assert (show["watched"], show["next_on_disk"], show["next_index"]) == (3, 4, 3)
    # What "Delete watched" offers.
    offered = [i["label"] for i in show["items"] if i["number"] <= show["watched"]]
    assert offered == ["Show S01E01.mkv", "Show S01E02.mkv", "Show S01E03.mkv"]
    delete_labels(http, key, *offered)
    show = show_of(http, key)
    assert (show["next_on_disk"], show["next_index"]) == (4, 0)
    assert [i["number"] for i in show["items"]] == [4, 5, 6]


def test_specials_are_marked(library):
    http, key = library("Show/Show S01E01.mkv", "Show/Show S00E01.mkv")
    assert [i["special"] for i in show_of(http, key)["items"]] == [False, True]
