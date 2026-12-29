"""Deletion records: numbering, which records still count, and storage."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from anime_tracker.deletions import DeletionStore, active_items, new_record
from anime_tracker.library import (
    Entry,
    PlayableItem,
    collect_entry_items,
    number_items,
)
from anime_tracker.settings import Root
from anime_tracker.trash import TrashedCopy


@pytest.fixture()
def item(tmp_path):
    def make(label, episode=None, group="."):
        path = tmp_path / "Show" / group / label  # never created
        return PlayableItem(path, "file", group, label, 7, episode)

    return make


def rec(item, deleted_at=1.0, entry_key=None, items=()):
    copy = TrashedCopy(
        trashed_path=f"/trash/files/{item.label}",
        info_path=f"/trash/info/{item.label}.trashinfo",
        info_original=str(item.path),
        stamp="2026-12-25T10:00:00",
        size=item.size,
    )
    key = entry_key if entry_key is not None else str(item.path.parent)
    return new_record(key, item, copy, now=deleted_at, items=list(items))


# ---------------------------------------------------------------------------
# numbering
# ---------------------------------------------------------------------------


def test_unnumbered_items_keep_their_numbers(item):
    a, b, c, d = (item(f"{n}.mkv") for n in ("A", "B", "C", "D"))
    assert number_items([c, d], [a, b]) == [3, 4]


def test_numbered_items_ignore_position(item):
    assert number_items([item("x - 10.mkv", 10)], []) == [10]


def test_subfolder_items_come_after_parent_items(item):
    present = [item("Z.mkv"), item("A.mkv", group="OVA")]
    assert number_items(present, [item("Y.mkv")]) == [2, 3]


def test_folders_are_ordered_naturally_and_parents_first(item):
    present = [
        item("a.mkv", group="S10"),
        item("a.mkv", group="S2"),
        item("a.mkv", group="S2/Extra"),
    ]
    assert number_items(present, []) == [3, 1, 2]


def test_entry_known_and_numbers(tmp_path, item):
    a, b, c = (item(f"{n}.mkv") for n in ("A", "B", "C"))
    root = Root(path=str(tmp_path), kind="completed")
    entry = Entry(path=tmp_path / "Show", root=root, name="Show", items=[b, c], deleted=[a])
    assert entry.available == 2
    assert entry.known == 3
    assert entry.numbers == [2, 3]


# ---------------------------------------------------------------------------
# new_record / active_items
# ---------------------------------------------------------------------------


def test_new_record_copies_item_and_has_unique_id(item):
    episode = item("ep 05.mkv", 5, group="OVA")
    first, second = rec(episode, 3.0), rec(episode, 3.0)
    assert first.id != second.id
    assert len(first.id) == 32
    assert (first.group, first.label, first.kind, first.size, first.episode) == (
        "OVA", "ep 05.mkv", "file", 7, 5,
    )
    assert first.original_path == str(episode.path)
    assert first.deleted_at == 3.0
    assert first.emptied is False


def test_active_returns_playable_items_even_when_emptied(item):
    episode = item("ep 05.mkv", 5)
    assert active_items([replace(rec(episode), emptied=True)], []) == [episode]


def test_active_drops_restored_file(item):
    episode = item("ep 05.mkv", 5)
    episode.path.parent.mkdir(parents=True)
    episode.path.write_bytes(b"x")
    assert active_items([rec(episode)], []) == []


def test_active_drops_redownloaded_episode_in_same_group(item):
    record = rec(item("ep 05.mkv", 5))
    assert active_items([record], [item("ep 05 v2.mkv", 5)]) == []


def test_active_keeps_record_when_same_episode_is_in_another_group(item):
    episode = item("ep 05.mkv", 5)
    assert active_items([rec(episode)], [item("ova 05.mkv", 5, group="OVA")]) == [episode]


def test_active_unnumbered_is_not_dropped_by_other_unnumbered_items(item):
    movie = item("Movie.mkv")
    assert active_items([rec(movie)], [item("Other.mkv")]) == [movie]


def test_deleting_same_episode_twice_counts_once(item):
    old, new = item("ep 05.mkv", 5), item("ep 05 v2.mkv", 5)
    assert active_items([rec(old, 1.0), rec(new, 2.0)], []) == [new]
    assert active_items([rec(new, 2.0), rec(old, 1.0)], []) == [new]


def test_deleting_same_unnumbered_file_twice_counts_once(item):
    movie = item("Movie.mkv")
    bigger = replace(movie, size=9)
    assert active_items([rec(movie, 1.0), rec(bigger, 2.0)], []) == [bigger]


def test_new_record_lists_same_episode_files_in_the_same_group(item):
    episode = item("ep 05.mkv", 5)
    others = [
        episode,
        item("ep 05 v2.mkv", 5),
        item("ep 05 ova.mkv", 5, group="OVA"),
        item("ep 06.mkv", 6),
    ]
    assert rec(episode, items=others).siblings == ("ep 05 v2.mkv",)
    movie = item("Movie.mkv")
    assert rec(movie, items=[movie, item("Special.mkv")]).siblings == ()


class Show:
    """A real show folder whose files can be deleted and added."""

    def __init__(self, path: Path, *names: str) -> None:
        self.path = path
        self.records = []
        self.add(*names)

    def add(self, *names):
        self.path.mkdir(exist_ok=True)
        for name in names:
            (self.path / name).write_bytes(b"x")

    def delete(self, *names):
        for name in names:
            items = collect_entry_items(self.path)
            gone = next(i for i in items if i.label == name)
            self.records.append(rec(gone, float(len(self.records)), items=items))
            gone.path.unlink()

    def active(self):
        return active_items(self.records, collect_entry_items(self.path))

    def known(self):
        return len(collect_entry_items(self.path)) + len(self.active())

    def number_of(self, name):
        items = collect_entry_items(self.path)
        numbers = number_items(items, self.active())
        return next(n for i, n in zip(items, numbers) if i.label == name)


def test_deleting_one_of_two_files_of_an_episode_shifts_nothing(tmp_path):
    show = Show(
        tmp_path / "Show",
        "Show - 01.mkv", "Show - 01 [v2].mkv", "Movie.mkv", "Special.mkv",
    )
    show.delete("Show - 01 [v2].mkv")
    assert show.number_of("Movie.mkv") == 3
    assert show.number_of("Special.mkv") == 4


def test_seasons_sharing_a_folder_each_count(tmp_path):
    first = [f"Show S01E0{n}.mkv" for n in (1, 2, 3)]
    second = [f"Show S02E0{n}.mkv" for n in (1, 2, 3)]
    show = Show(tmp_path / "Show", *first, *second, "Finale Movie.mkv")

    def check():
        assert show.known() == 7
        assert show.number_of("Finale Movie.mkv") == 7

    show.delete(*first)
    check()
    show.delete(*second)
    check()
    show.add(first[0])
    check()


def test_new_season_does_not_replace_a_deleted_one(tmp_path):
    first = [f"Show S01E0{n}.mkv" for n in (1, 2, 3)]
    second = [f"Show S02E0{n}.mkv" for n in (1, 2, 3)]
    show = Show(tmp_path / "Show", *first)
    show.delete(*first)
    show.add(*second)
    assert show.known() == 6
    assert [show.number_of(name) for name in second] == [4, 5, 6]
    show.add("Show - 03 [v2].mkv")  # season 1 again, under another name
    assert show.known() == 6


def test_renamed_redownloads_of_an_episode_count_once(tmp_path):
    show = Show(tmp_path / "Show", "a - 05.mkv")
    show.delete("a - 05.mkv")
    show.add("b - 05.mkv")
    show.delete("b - 05.mkv")
    assert [i.label for i in show.active()] == ["b - 05.mkv"]
    show.add("c - 05.mkv")
    assert show.active() == []


def test_restored_file_retires_only_its_own_record(tmp_path):
    show = Show(tmp_path / "Show", "a - 05.mkv", "b - 05.mkv")
    show.delete("a - 05.mkv", "b - 05.mkv")
    show.add("a - 05.mkv")
    assert [i.label for i in show.active()] == ["b - 05.mkv"]


def test_path_matches_are_handled_before_episode_matches(item):
    other, restored, gone = (item(f"{n} - 05.mkv", 5) for n in ("a", "b", "c"))
    records = [rec(restored, 1.0, items=[gone]), rec(gone, 2.0, items=[other])]
    # "a" comes first, and on its own would take b's record, leaving b
    # to take c's.
    assert active_items(records, [other, restored]) == [gone]


# ---------------------------------------------------------------------------
# DeletionStore
# ---------------------------------------------------------------------------


def test_store_missing_file_is_empty_and_noop_writes_nothing(tmp_path):
    path = tmp_path / "deletions.json"
    store = DeletionStore(path)
    assert store.records() == []
    store.mark_emptied({"nope"})
    store.migrate_entry("/a/Show", "/b/Show")
    assert not path.exists()


def test_store_roundtrip_and_mark_emptied(tmp_path, item):
    path = tmp_path / "data" / "deletions.json"
    first, second = rec(item("ep 01.mkv", 1)), rec(item("Movie.mkv"))
    store = DeletionStore(path)
    store.add(first)
    store.add(second)
    assert DeletionStore(path).records() == [first, second]

    store.mark_emptied({second.id})
    assert DeletionStore(path).records() == [first, replace(second, emptied=True)]


def test_store_migrate_entry_matches_whole_components(tmp_path):
    def at(entry_key, relative):
        path = Path(entry_key) / relative
        episode = PlayableItem(path, "file", ".", path.name, 7, None)
        return rec(episode, entry_key=entry_key)

    moved = at("/a/Show", "OVA/ep.mkv")
    disc = replace(at("/a/Show", "x"), original_path="/a/Show")
    other = at("/a/Show 2", "ep.mkv")
    store = DeletionStore(tmp_path / "deletions.json")
    for record in (moved, disc, other):
        store.add(record)

    store.migrate_entry("/a/Show", "/b/Show")

    assert store.records() == [
        replace(moved, entry_key="/b/Show", original_path=str(Path("/b/Show/OVA/ep.mkv"))),
        replace(disc, entry_key="/b/Show", original_path=str(Path("/b/Show"))),
        other,
    ]


def test_damaged_file_reads_empty_and_is_kept_aside(tmp_path, item):
    path = tmp_path / "deletions.json"
    path.write_text("{oops")
    store = DeletionStore(path)
    record = rec(item("ep 01.mkv", 1))
    assert store.records() == []
    assert path.read_text() == "{oops"  # reading leaves it alone
    store.add(record)
    assert store.records() == [record]
    assert (tmp_path / "deletions.json.bad").read_text() == "{oops"


@pytest.mark.parametrize(
    "content",
    [b'{"not": "a list"}', b"\xff\xfe", b"[" * 100_000],
    ids=["not-a-list", "not-utf8", "too-deep"],
)
def test_other_damage_is_also_kept_aside(tmp_path, item, content):
    path = tmp_path / "deletions.json"
    path.write_bytes(content)
    store = DeletionStore(path)
    assert store.records() == []
    store.add(rec(item("ep 01.mkv", 1)))
    assert (tmp_path / "deletions.json.bad").read_bytes() == content


def test_earlier_damaged_copies_are_not_overwritten(tmp_path, item):
    path = tmp_path / "deletions.json"
    store = DeletionStore(path)
    for content in ("{one", "{two", "{three"):
        path.write_text(content)
        store.add(rec(item("ep 01.mkv", 1)))
    assert (tmp_path / "deletions.json.bad").read_text() == "{one"
    assert (tmp_path / "deletions.json.bad.2").read_text() == "{two"
    assert (tmp_path / "deletions.json.bad.3").read_text() == "{three"


def test_malformed_rows_are_skipped_but_not_discarded(tmp_path, item):
    path = tmp_path / "deletions.json"
    store = DeletionStore(path)
    good = rec(item("ep 01.mkv", 1))
    store.add(good)
    row = json.loads(path.read_text())[0]
    bad_rows = [
        "junk",
        {"id": "x"},
        {**row, "copy": None},
        {**row, "copy": {**row["copy"], "size": "7"}},
        {**row, "size": "7"},
        {**row, "kind": "folder"},
        {**row, "episode": "1"},
        {**row, "siblings": "ep"},
        {**row, "siblings": [1]},
    ]
    path.write_text(json.dumps(bad_rows + [row]))
    assert store.records() == [good]

    added = rec(item("ep 02.mkv", 2))
    store.add(added)
    store.mark_emptied({good.id})
    assert store.records() == [replace(good, emptied=True), added]
    assert json.loads(path.read_text())[: len(bad_rows)] == bad_rows


def test_unreadable_file_reads_empty_and_is_never_replaced(tmp_path, item, monkeypatch):
    path = tmp_path / "deletions.json"
    path.write_text("[]")

    def refuse(*args, **kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "read_text", refuse)
    store = DeletionStore(path)
    assert store.records() == []
    with pytest.raises(OSError):
        store.add(rec(item("ep 01.mkv", 1)))
    monkeypatch.undo()
    assert path.read_text() == "[]"
    assert list(tmp_path.glob("*.bad*")) == []


def test_siblings_round_trip_and_default_to_empty(tmp_path, item):
    path = tmp_path / "deletions.json"
    store = DeletionStore(path)
    record = rec(item("a - 05.mkv", 5), items=[item("b - 05.mkv", 5)])
    store.add(record)
    assert store.records() == [record]
    assert record.siblings == ("b - 05.mkv",)

    row = json.loads(path.read_text())[0]
    del row["siblings"]
    path.write_text(json.dumps([row]))
    assert store.records() == [replace(record, siblings=())]


def test_name_that_is_not_utf8_round_trips(tmp_path, item):
    store = DeletionStore(tmp_path / "deletions.json")
    # How a byte that is not UTF-8 reads on Linux; no file is made.
    record = rec(item("ep\udcff 01.mkv", 1))
    store.add(record)
    assert store.records() == [record]
