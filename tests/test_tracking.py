"""Tracking: N.txt writer, history/undo/stats, finished log, favorites."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from anime_tracker import tracking
from anime_tracker.library import Entry
from anime_tracker.settings import Root


@pytest.fixture()
def entry_dir(tmp_path):
    path = tmp_path / "library" / "Some Show"
    path.mkdir(parents=True)
    return path


def make_entry(path: Path) -> Entry:
    root = Root(path=str(path.parent), kind="completed")
    return Entry(path=path, root=root, name=path.name, items=[], watched=0)


def marker_names(path: Path) -> list[str]:
    return sorted(p.name for p in path.iterdir() if p.name.endswith(".txt"))


# ---------------------------------------------------------------------------
# entry_key
# ---------------------------------------------------------------------------


def test_entry_key_is_normalized_absolute(entry_dir):
    entry = make_entry(entry_dir)
    assert tracking.entry_key(entry) == str(entry_dir)
    messy = make_entry(entry_dir / ".." / "Some Show" / ".")
    # Path("/x/../y") keeps ".." in parts until normalized away here.
    assert tracking.entry_key(messy) == str(entry_dir)


# ---------------------------------------------------------------------------
# set_watched
# ---------------------------------------------------------------------------


def test_set_watched_creates_marker_and_history(entry_dir, tmp_path):
    entry = make_entry(entry_dir)
    history = tmp_path / "history.jsonl"

    previous = tracking.set_watched(entry, 3, history_path=history)

    assert previous == 0
    assert marker_names(entry_dir) == ["3.txt"]
    assert entry.watched == 3
    records = tracking.read_history(history)
    assert len(records) == 1
    rec = records[0]
    assert rec["key"] == tracking.entry_key(entry)
    assert rec["name"] == "Some Show"
    assert rec["from"] == 0
    assert rec["to"] == 3
    assert rec["kind"] == "set"
    assert isinstance(rec["ts"], float)


def test_set_watched_replaces_without_stale_markers(entry_dir, tmp_path):
    (entry_dir / "2.txt").touch()
    (entry_dir / "5.txt").touch()
    entry = make_entry(entry_dir)
    history = tmp_path / "history.jsonl"

    previous = tracking.set_watched(entry, 3, history_path=history)

    assert previous == 5  # parse_watched takes the largest marker
    assert marker_names(entry_dir) == ["3.txt"]
    assert entry.watched == 3


def test_set_watched_zero_removes_all_markers(entry_dir, tmp_path):
    entry = make_entry(entry_dir)
    history = tmp_path / "history.jsonl"
    tracking.set_watched(entry, 4, history_path=history)

    previous = tracking.set_watched(entry, 0, history_path=history)

    assert previous == 4
    assert marker_names(entry_dir) == []
    assert entry.watched == 0
    assert [r["to"] for r in tracking.read_history(history)] == [0, 4]


def test_set_watched_clamps_negative_to_zero(entry_dir, tmp_path):
    entry = make_entry(entry_dir)
    history = tmp_path / "history.jsonl"
    tracking.set_watched(entry, 2, history_path=history)

    previous = tracking.set_watched(entry, -5, history_path=history)

    assert previous == 2
    assert entry.watched == 0
    assert marker_names(entry_dir) == []


def test_set_watched_unchanged_appends_history(entry_dir, tmp_path):
    entry = make_entry(entry_dir)
    history = tmp_path / "history.jsonl"
    tracking.set_watched(entry, 3, history_path=history)

    previous = tracking.set_watched(entry, 3, history_path=history)

    assert previous == 3
    records = tracking.read_history(history)
    assert len(records) == 2
    assert records[0]["from"] == 3
    assert records[0]["to"] == 3
    assert records[0]["kind"] == "set"
    assert marker_names(entry_dir) == ["3.txt"]


def test_set_watched_unchanged_normalizes_duplicate_markers(entry_dir, tmp_path):
    # Regression (review fix round 1): pre-existing duplicates parse as
    # the largest (5); setting 5 must still normalize to exactly 5.txt.
    (entry_dir / "2.txt").touch()
    (entry_dir / "5.txt").touch()
    entry = make_entry(entry_dir)
    history = tmp_path / "history.jsonl"

    previous = tracking.set_watched(entry, 5, history_path=history)

    assert previous == 5
    assert marker_names(entry_dir) == ["5.txt"]
    records = tracking.read_history(history)
    assert len(records) == 1
    assert records[0]["from"] == 5
    assert records[0]["to"] == 5
    assert records[0]["kind"] == "set"


def test_set_watched_unwritable_raises_and_skips_history(tmp_path):
    not_a_dir = tmp_path / "not-a-dir"
    not_a_dir.write_text("x", encoding="utf-8")
    entry = make_entry(not_a_dir)
    history = tmp_path / "history.jsonl"

    with pytest.raises(OSError):
        tracking.set_watched(entry, 3, history_path=history)
    assert tracking.read_history(history) == []


# ---------------------------------------------------------------------------
# History / undo
# ---------------------------------------------------------------------------


def test_read_history_newest_first_limit_and_key_filter(entry_dir, tmp_path):
    entry = make_entry(entry_dir)
    other_dir = tmp_path / "library" / "Other Show"
    other_dir.mkdir(parents=True)
    other = make_entry(other_dir)
    history = tmp_path / "history.jsonl"
    tracking.set_watched(entry, 1, history_path=history)
    tracking.set_watched(other, 1, history_path=history)
    tracking.set_watched(entry, 2, history_path=history)

    all_records = tracking.read_history(history)
    assert [(r["name"], r["to"]) for r in all_records] == [
        ("Some Show", 2),
        ("Other Show", 1),
        ("Some Show", 1),
    ]
    assert [r["to"] for r in tracking.read_history(history, limit=2)] == [2, 1]
    assert tracking.read_history(history, limit=0) == []
    mine = tracking.read_history(history, key=tracking.entry_key(entry))
    assert [r["to"] for r in mine] == [2, 1]
    assert tracking.read_history(tmp_path / "missing.jsonl") == []


def test_undo_round_trips_and_walks_back(entry_dir, tmp_path):
    entry = make_entry(entry_dir)
    history = tmp_path / "history.jsonl"
    tracking.set_watched(entry, 5, history_path=history)
    tracking.set_watched(entry, 3, history_path=history)

    assert tracking.undo_watched(entry, history_path=history) == 5
    assert marker_names(entry_dir) == ["5.txt"]
    assert entry.watched == 5
    last = tracking.read_history(history)[0]
    assert last["kind"] == "undo"
    assert (last["from"], last["to"]) == (3, 5)

    # A second undo skips the undo record and steps back the set-to-5.
    assert tracking.undo_watched(entry, history_path=history) == 0
    assert marker_names(entry_dir) == []


def test_undo_without_matching_record_returns_none_and_writes_nothing(entry_dir, tmp_path):
    (entry_dir / "2.txt").touch()
    entry = make_entry(entry_dir)
    entry.watched = 2
    history = tmp_path / "history.jsonl"

    assert tracking.undo_watched(entry, history_path=history) is None
    assert marker_names(entry_dir) == ["2.txt"]
    assert history.exists() is False


def test_undo_after_manual_marker_change_returns_none(entry_dir, tmp_path):
    entry = make_entry(entry_dir)
    history = tmp_path / "history.jsonl"
    tracking.set_watched(entry, 5, history_path=history)
    # User tampers with the marker outside the writer.
    (entry_dir / "5.txt").unlink()
    (entry_dir / "9.txt").touch()

    assert tracking.undo_watched(entry, history_path=history) is None
    assert marker_names(entry_dir) == ["9.txt"]
    assert len(tracking.read_history(history)) == 1


# ---------------------------------------------------------------------------
# Stats
# ---------------------------------------------------------------------------


def _hist(key, frm, to, ts):
    return {"key": key, "name": key, "from": frm, "to": to, "kind": "set", "ts": ts}


def test_compute_stats_with_injected_now():
    now_dt = datetime(2026, 6, 15, 12, 0, 0)
    now = now_dt.timestamp()
    hour = timedelta(hours=1)
    day = timedelta(days=1)
    history = [
        _hist("a", 0, 3, (now_dt - hour).timestamp()),            # today +3
        _hist("a", 3, 4, (now_dt - day - hour).timestamp()),      # yesterday +1
        _hist("b", 0, 2, (now_dt - 2 * day).timestamp()),         # 2 days ago +2
        _hist("b", 2, 1, (now_dt - 2 * hour).timestamp()),        # today, negative
        _hist("b", 2, 3, (now_dt - 4 * day).timestamp()),         # 4 days ago +1 (past gap)
        _hist("a", 4, 9, (now_dt - 8 * day).timestamp()),         # outside the week +5
    ]
    finished = [
        {"key": "a", "kind": "finished", "total": 12, "watched": 12,
         "ts": datetime(2026, 2, 1).timestamp()},
        {"key": "b", "kind": "finished", "total": 24, "watched": 24,
         "ts": datetime(2025, 12, 1).timestamp()},
        {"key": "c", "kind": "finished", "total": 12, "watched": 12,
         "ts": datetime(2026, 3, 1).timestamp()},
        {"key": "c", "kind": "unfinished", "total": None, "watched": 0,
         "ts": datetime(2026, 3, 2).timestamp()},
    ]

    stats = tracking.compute_stats(history, finished, now=now)

    assert stats["episodes_this_week"] == 3 + 1 + 2 + 1
    assert stats["shows_touched_this_week"] == 2
    assert stats["streak_days"] == 3  # today, yesterday, 2 days ago; gap at 3
    assert stats["finished_this_year"] == 1


def test_compute_stats_streak_allows_yesterday_start():
    now_dt = datetime(2026, 6, 15, 12, 0, 0)
    now = now_dt.timestamp()
    day = timedelta(days=1)
    history = [
        _hist("a", 0, 1, (now_dt - day).timestamp()),
        _hist("a", 1, 2, (now_dt - 2 * day).timestamp()),
        _hist("a", 2, 3, (now_dt - 4 * day).timestamp()),
    ]
    stats = tracking.compute_stats(history, [], now=now)
    assert stats["streak_days"] == 2
    assert stats["finished_this_year"] == 0


def test_compute_stats_empty():
    now = datetime(2026, 6, 15, 12, 0, 0).timestamp()
    assert tracking.compute_stats([], [], now=now) == {
        "episodes_this_week": 0,
        "shows_touched_this_week": 0,
        "streak_days": 0,
        "finished_this_year": 0,
    }


# ---------------------------------------------------------------------------
# Finished log
# ---------------------------------------------------------------------------


def test_finished_summary_rewatch_after_refinish(tmp_path):
    finished_path = tmp_path / "finished.jsonl"
    key = "/shows/A"
    tracking.mark_finished(finished_path, key, name="A", total=12, watched=12, ts=1000.0)
    summary = tracking.finished_summary(tracking.read_finished(finished_path))
    assert summary[key]["finished"] is True
    assert summary[key]["finished_at"] == 1000.0
    assert summary[key]["total"] == 12
    assert summary[key]["rewatches"] == 0

    tracking.unmark_finished(finished_path, key, 2000.0)
    summary = tracking.finished_summary(tracking.read_finished(finished_path))
    assert summary[key]["finished"] is False
    assert summary[key]["finished_at"] is None
    assert summary[key]["rewatches"] == 0

    tracking.mark_finished(finished_path, key, name="A", total=12, watched=12, ts=3000.0)
    summary = tracking.finished_summary(tracking.read_finished(finished_path))
    assert summary[key]["finished"] is True
    assert summary[key]["finished_at"] == 3000.0
    assert summary[key]["rewatches"] == 1


def test_finished_summary_tracks_keys_independently(tmp_path):
    finished_path = tmp_path / "finished.jsonl"
    tracking.mark_finished(finished_path, "/a", name="A", total=1, watched=1, ts=10.0)
    tracking.mark_finished(finished_path, "/b", name="B", total=2, watched=2, ts=20.0)
    tracking.unmark_finished(finished_path, "/a", 30.0)

    summary = tracking.finished_summary(tracking.read_finished(finished_path))
    assert summary["/a"]["finished"] is False
    assert summary["/b"]["finished"] is True
    assert summary["/b"]["total"] == 2
    assert tracking.read_finished(tmp_path / "missing.jsonl") == []


def test_manual_finished_key_and_duplicate_guard(tmp_path):
    finished_path = tmp_path / "finished.jsonl"
    assert tracking.manual_finished_key(123) == "manual:123"

    assert trading_add(finished_path) is True
    assert trading_add(finished_path) is False
    records = tracking.read_finished(finished_path)
    assert len(records) == 1
    assert records[0]["key"] == "manual:123"
    assert records[0]["kind"] == "finished"

    # After un-marking, the manual add is allowed again.
    tracking.unmark_finished(finished_path, "manual:123", 2000.0)
    assert trading_add(finished_path, ts=3000.0) is True


def trading_add(finished_path, ts=1000.0):
    return tracking.add_manual_finished(
        finished_path, 123, name="Manual Show", total=12, ts=ts
    )


# ---------------------------------------------------------------------------
# Auto-finish guard
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kwargs,expected",
    [
        # Exact match: FINISHED, watched == total == on-disk items.
        (dict(status="FINISHED", total=12, watched=12, item_count=12), True),
        # Watched may exceed total (manual sets); eligibility uses >=.
        (dict(status="FINISHED", total=12, watched=15, item_count=12), True),
        # Mixed multi-work entry: extra on-disk items block auto-finish.
        (dict(status="FINISHED", total=12, watched=12, item_count=17), False),
        (dict(status="FINISHED", total=12, watched=12, item_count=5), False),
        # Still airing never auto-finishes.
        (dict(status="RELEASING", total=24, watched=24, item_count=24), False),
        (dict(status=None, total=12, watched=12, item_count=12), False),
        (dict(status="FINISHED", total=None, watched=12, item_count=12), False),
        (dict(status="FINISHED", total=12, watched=11, item_count=12), False),
    ],
)
def test_should_auto_finish_matrix(kwargs, expected):
    assert tracking.should_auto_finish(**kwargs) is expected


# ---------------------------------------------------------------------------
# Favorites
# ---------------------------------------------------------------------------


def test_favorites_round_trip_and_toggle(tmp_path):
    fav_path = tmp_path / "favorites.json"
    assert tracking.load_favorites(fav_path) == set()

    assert tracking.toggle_favorite(fav_path, "/shows/A") is True
    assert tracking.load_favorites(fav_path) == {"/shows/A"}

    tracking.save_favorites(fav_path, {"/shows/A", "/shows/B"})
    assert tracking.load_favorites(fav_path) == {"/shows/A", "/shows/B"}

    assert tracking.toggle_favorite(fav_path, "/shows/A") is False
    assert tracking.load_favorites(fav_path) == {"/shows/B"}


# ---------------------------------------------------------------------------
# Trimming
# ---------------------------------------------------------------------------


def test_finished_log_trims_oversized_file_keeping_tail(tmp_path):
    finished_path = tmp_path / "finished.jsonl"
    pad = "x" * 4096
    for i in range(300):  # ~1.2 MB of records
        tracking.append_finished(
            finished_path,
            {"key": f"/shows/{i}", "kind": "finished", "name": pad, "ts": float(i)},
        )
    size_after = finished_path.stat().st_size

    tracking.append_finished(
        finished_path,
        {"key": "/shows/last", "kind": "finished", "name": "last", "ts": 9999.0},
    )

    records = tracking.read_finished(finished_path)
    assert records[-1]["key"] == "/shows/last"
    assert records[0]["key"] != "/shows/0"
    assert finished_path.stat().st_size < size_after or len(records) < 300


def test_history_trims_oversized_file_keeping_tail(entry_dir, tmp_path):
    from anime_tracker import state

    history = tmp_path / "history.jsonl"
    pad = "x" * 4096
    for i in range(600):  # ~2.4 MB of records
        state.append_jsonl(
            history,
            {"key": f"/shows/{i}", "name": pad, "from": 0, "to": 1,
             "kind": "set", "ts": float(i)},
        )
    assert history.stat().st_size > 2 * 1024 * 1024

    entry = make_entry(entry_dir)
    tracking.set_watched(entry, 1, history_path=history)

    assert history.stat().st_size <= 2 * 1024 * 1024
    records = tracking.read_history(history, limit=None)
    assert records[0]["to"] == 1  # newest (the set) kept
    assert all(r["name"] != pad or r["ts"] > 100 for r in records)


def test_toggle_sets_a_damaged_favorites_file_aside(tmp_path):
    fav_path = tmp_path / "favorites.json"
    fav_path.write_text("{bad", encoding="utf-8")
    assert tracking.toggle_favorite(fav_path, "/shows/A") is True
    assert tracking.load_favorites(fav_path) == {"/shows/A"}
    assert (tmp_path / "favorites.json.damaged").read_text(encoding="utf-8") == "{bad"
