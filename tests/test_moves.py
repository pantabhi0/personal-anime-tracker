"""Move operation + state migration (Task 7).

Hermetic: all trees live under tmp_path; cross-volume behaviour is
simulated by monkeypatching ``moves._same_volume`` (per brief). The
spec safety rule pinned here (Review Focus #2): a basename collision
aborts (never overwrite/merge), and any cross-volume failure leaves
the source intact with no partial destination behind.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from anime_tracker import moves, state, tracking


def _populate(entry, files: dict[str, bytes]) -> None:
    for rel, data in files.items():
        p = entry / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


def _snapshot(root) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


@pytest.fixture()
def roots(tmp_path):
    src_root = tmp_path / "ongoing"
    dst_root = tmp_path / "completed"
    src_root.mkdir()
    dst_root.mkdir()
    return src_root, dst_root


# ---------------------------------------------------------------------------
# Same-volume move
# ---------------------------------------------------------------------------


def test_same_volume_move_relocates_tree_including_n_txt(tmp_path, roots):
    src_root, dst_root = roots
    entry = src_root / "My Show"
    files = {
        "3.txt": b"",
        "ep01.mkv": b"episode-one",
        "Season 1/ep02.mkv": b"episode-two\x00\xff",
    }
    _populate(entry, files)

    dest = moves.move_entry_files(entry, dst_root)

    assert dest == dst_root / "My Show"
    assert not entry.exists()
    assert _snapshot(dest) == files
    assert (dest / "3.txt").read_bytes() == b""


def test_same_volume_rename_failure_raises_and_leaves_source(tmp_path, roots, monkeypatch):
    src_root, dst_root = roots
    entry = src_root / "Locked Show"
    _populate(entry, {"1.txt": b"", "ep.mkv": b"data"})

    def boom(*args, **kwargs):
        raise OSError("simulated lock")

    monkeypatch.setattr(moves.os, "rename", boom)
    with pytest.raises(moves.MoveError, match="simulated lock"):
        moves.move_entry_files(entry, dst_root)
    assert _snapshot(entry) == {"1.txt": b"", "ep.mkv": b"data"}
    assert not (dst_root / "Locked Show").exists()


# ---------------------------------------------------------------------------
# Guards: collisions and bad inputs abort untouched
# ---------------------------------------------------------------------------


def test_collision_aborts_and_leaves_both_trees_untouched(roots):
    src_root, dst_root = roots
    entry = src_root / "Same Name"
    _populate(entry, {"2.txt": b"", "ep.mkv": b"source-bytes"})
    existing = dst_root / "Same Name"
    _populate(existing, {"9.txt": b"", "other.mkv": b"destination-bytes"})

    with pytest.raises(moves.MoveError):
        moves.move_entry_files(entry, dst_root)

    assert _snapshot(entry) == {"2.txt": b"", "ep.mkv": b"source-bytes"}
    assert _snapshot(existing) == {"9.txt": b"", "other.mkv": b"destination-bytes"}


def test_cross_volume_collision_also_aborts_before_copy(tmp_path, roots, monkeypatch):
    src_root, dst_root = roots
    entry = src_root / "Same Name"
    _populate(entry, {"ep.mkv": b"source"})
    _populate(dst_root / "Same Name", {"keep.txt": b"keep"})
    monkeypatch.setattr(moves, "_same_volume", lambda a, b: False)

    called = []
    monkeypatch.setattr(moves.shutil, "copytree", lambda *a, **k: called.append(a))

    with pytest.raises(moves.MoveError):
        moves.move_entry_files(entry, dst_root)
    assert called == []
    assert _snapshot(entry) == {"ep.mkv": b"source"}


def test_missing_source_raises(roots):
    src_root, dst_root = roots
    with pytest.raises(moves.MoveError):
        moves.move_entry_files(src_root / "Nope", dst_root)


def test_source_file_not_dir_raises(tmp_path, roots):
    src_root, dst_root = roots
    a_file = src_root / "not-a-dir.mkv"
    a_file.write_bytes(b"x")
    with pytest.raises(moves.MoveError):
        moves.move_entry_files(a_file, dst_root)


def test_missing_dest_root_raises(tmp_path, roots):
    src_root, _ = roots
    entry = src_root / "Show"
    _populate(entry, {"ep.mkv": b"x"})
    with pytest.raises(moves.MoveError):
        moves.move_entry_files(entry, tmp_path / "nowhere")


def test_dest_root_not_a_dir_raises(tmp_path, roots):
    src_root, dst_root = roots
    entry = src_root / "Show"
    _populate(entry, {"ep.mkv": b"x"})
    a_file = tmp_path / "file-root"
    a_file.write_bytes(b"x")
    with pytest.raises(moves.MoveError):
        moves.move_entry_files(entry, a_file)
    assert entry.exists()


def test_already_direct_child_of_dest_root_raises(roots):
    _, dst_root = roots
    entry = dst_root / "Already Here"
    _populate(entry, {"ep.mkv": b"x"})
    with pytest.raises(moves.MoveError):
        moves.move_entry_files(entry, dst_root)
    assert (entry / "ep.mkv").read_bytes() == b"x"


def test_dest_root_inside_source_raises(roots):
    src_root, dst_root = roots
    entry = src_root / "Show"
    _populate(entry, {"ep.mkv": b"x"})
    nested_root = entry / "sub"
    nested_root.mkdir()
    with pytest.raises(moves.MoveError):
        moves.move_entry_files(entry, nested_root)
    assert (entry / "ep.mkv").read_bytes() == b"x"
    assert dst_root.exists()


# ---------------------------------------------------------------------------
# Cross-volume move
# ---------------------------------------------------------------------------


def test_cross_volume_move_copies_verifies_and_removes_source(roots, monkeypatch):
    src_root, dst_root = roots
    entry = src_root / "Big Show"
    files = {
        "5.txt": b"",
        "ep01.mkv": b"one",
        "BDMV/STREAM/00001.m2ts": b"\x00\x01\x02" * 100,
        "BDMV/index.bdmv": b"index",
    }
    _populate(entry, files)
    (entry / "empty-dir").mkdir()
    monkeypatch.setattr(moves, "_same_volume", lambda a, b: False)

    dest = moves.move_entry_files(entry, dst_root)

    assert dest == dst_root / "Big Show"
    assert not entry.exists()
    assert _snapshot(dest) == files
    # copytree carried the empty dir too; no temp siblings left behind.
    assert (dest / "empty-dir").is_dir()
    assert [p.name for p in dst_root.iterdir()] == ["Big Show"]


def test_cross_volume_copy_failure_leaves_source_and_no_partial_dest(roots, monkeypatch):
    src_root, dst_root = roots
    entry = src_root / "Fragile Show"
    files = {"4.txt": b"", "ep01.mkv": b"source-bytes", "ep02.mkv": b"more"}
    _populate(entry, files)
    monkeypatch.setattr(moves, "_same_volume", lambda a, b: False)

    def flaky_copytree(src, dst, **kwargs):
        # Simulate a failure mid-copy: partial tree at the temp dest.
        dst = entry.__class__(dst)
        dst.mkdir(parents=True, exist_ok=True)
        (dst / "ep01.mkv").write_bytes(b"partial")
        raise OSError("simulated disk full")

    monkeypatch.setattr(moves.shutil, "copytree", flaky_copytree)

    with pytest.raises(moves.MoveError, match="disk full"):
        moves.move_entry_files(entry, dst_root)

    assert _snapshot(entry) == files  # source intact, byte-identical
    assert list(dst_root.iterdir()) == []  # no partial dest, no temp leftovers


def test_cross_volume_incomplete_copy_fails_verification(roots, monkeypatch):
    src_root, dst_root = roots
    entry = src_root / "Short Copy"
    files = {"ep01.mkv": b"one", "ep02.mkv": b"two-two"}
    _populate(entry, files)
    monkeypatch.setattr(moves, "_same_volume", lambda a, b: False)

    def short_copytree(src, dst, **kwargs):
        dst = entry.__class__(dst)
        dst.mkdir(parents=True, exist_ok=True)
        (dst / "ep01.mkv").write_bytes(b"one")  # ep02 missing

    monkeypatch.setattr(moves.shutil, "copytree", short_copytree)

    with pytest.raises(moves.MoveError):
        moves.move_entry_files(entry, dst_root)

    assert _snapshot(entry) == files
    assert list(dst_root.iterdir()) == []


def test_cross_volume_size_mismatch_fails_verification(roots, monkeypatch):
    src_root, dst_root = roots
    entry = src_root / "Truncated"
    _populate(entry, {"ep.mkv": b"full-length-bytes"})
    monkeypatch.setattr(moves, "_same_volume", lambda a, b: False)

    def truncating_copytree(src, dst, **kwargs):
        dst = entry.__class__(dst)
        dst.mkdir(parents=True, exist_ok=True)
        (dst / "ep.mkv").write_bytes(b"full")  # wrong size

    monkeypatch.setattr(moves.shutil, "copytree", truncating_copytree)

    with pytest.raises(moves.MoveError):
        moves.move_entry_files(entry, dst_root)
    assert _snapshot(entry) == {"ep.mkv": b"full-length-bytes"}
    assert list(dst_root.iterdir()) == []


def test_cross_volume_source_removal_failure_keeps_verified_dest(roots, monkeypatch):
    """If removing the source fails after a verified copy, the complete
    destination is kept (deleting it could lose the only intact copy
    if the source was partially removed) and MoveError says both
    copies remain."""
    src_root, dst_root = roots
    entry = src_root / "Stuck Show"
    files = {"ep.mkv": b"bytes"}
    _populate(entry, files)
    monkeypatch.setattr(moves, "_same_volume", lambda a, b: False)

    def stuck_rmtree(*args, **kwargs):
        raise OSError("simulated lock on source")

    monkeypatch.setattr(moves.shutil, "rmtree", stuck_rmtree)

    with pytest.raises(moves.MoveError, match="both|original|source"):
        moves.move_entry_files(entry, dst_root)

    assert _snapshot(entry) == files
    assert _snapshot(dst_root / "Stuck Show") == files


def test_verify_copy_detects_mismatch_directly(tmp_path):
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    _populate(src, {"a.txt": b"aa", "sub/b.txt": b"b"})
    _populate(dst, {"a.txt": b"aa"})
    with pytest.raises(moves.MoveError):
        moves._verify_copy(src, dst)
    _populate(dst, {"sub/b.txt": b"b"})
    moves._verify_copy(src, dst)  # matching copy passes quietly


# ---------------------------------------------------------------------------
# State migration
# ---------------------------------------------------------------------------


def test_migrate_entry_state_moves_meta_and_favorites_only(tmp_path):
    old_entry = tmp_path / "ongoing" / "Show"
    new_entry = tmp_path / "completed" / "Show"
    old_key = tracking.entry_key(old_entry)
    new_key = tracking.entry_key(new_entry)

    meta_path = tmp_path / "meta.json"
    fav_path = tmp_path / "favorites.json"
    history_path = tmp_path / "history.jsonl"
    finished_path = tmp_path / "finished.jsonl"

    state.atomic_write_json(
        meta_path,
        {
            old_key: {"pinned_id": 42, "meta": {"title": "Show"}, "fetched_at": 1.0},
            "unrelated": {"pinned_id": 7},
        },
    )
    tracking.save_favorites(fav_path, {old_key, "unrelated"})
    history_bytes = b'{"key": "%s", "to": 3}\n' % old_key.encode()
    finished_bytes = b'{"key": "%s", "kind": "finished"}\n' % old_key.encode()
    history_path.write_bytes(history_bytes)
    finished_path.write_bytes(finished_bytes)

    moves.migrate_entry_state(
        flags_path=tmp_path / "flags.json",
        meta_path=meta_path, favorites_path=fav_path, old_key=old_key, new_key=new_key
    )

    meta = state.read_json(meta_path, None)
    assert new_key in meta
    assert meta[new_key]["pinned_id"] == 42
    assert old_key not in meta
    assert meta["unrelated"] == {"pinned_id": 7}
    assert tracking.load_favorites(fav_path) == {new_key, "unrelated"}
    # The logs are not this function's job: tracking.rename_in_log does them.
    assert history_path.read_bytes() == history_bytes
    assert finished_path.read_bytes() == finished_bytes


def test_migrate_entry_state_missing_files_are_fine(tmp_path):
    moves.migrate_entry_state(
        flags_path=tmp_path / "flags.json",
        meta_path=tmp_path / "no-meta.json",
        favorites_path=tmp_path / "no-favorites.json",
        old_key="old",
        new_key="new",
    )
    assert not (tmp_path / "no-meta.json").exists()
    assert not (tmp_path / "no-favorites.json").exists()


def test_migrate_entry_state_same_key_is_noop(tmp_path):
    meta_path = tmp_path / "meta.json"
    state.atomic_write_json(meta_path, {"k": {"v": 1}})
    moves.migrate_entry_state(
        flags_path=tmp_path / "flags.json",
        meta_path=meta_path, favorites_path=tmp_path / "f.json", old_key="k", new_key="k"
    )
    assert state.read_json(meta_path, None) == {"k": {"v": 1}}


def test_migrate_entry_state_documented_overwrite_of_existing_new_key(tmp_path):
    """Pinned semantics: the moved record replaces any pre-existing
    record under new_key. moves.move_entry_files' collision abort is
    the upstream guard (the destination folder did not exist), so a
    pre-existing new_key record can only be a stale orphan."""
    meta_path = tmp_path / "meta.json"
    fav_path = tmp_path / "favorites.json"
    state.atomic_write_json(meta_path, {"old": {"v": "old"}, "new": {"v": "stale"}})
    state.atomic_write_json(fav_path, ["old", "new"])

    moves.migrate_entry_state(
        flags_path=tmp_path / "flags.json",
        meta_path=meta_path, favorites_path=fav_path, old_key="old", new_key="new"
    )

    assert state.read_json(meta_path, None) == {"new": {"v": "old"}}
    assert state.read_json(fav_path, None) == ["new"]


def test_end_to_end_move_then_migrate_state(roots, tmp_path):
    src_root, dst_root = roots
    entry = src_root / "Journey"
    _populate(entry, {"2.txt": b"", "ep.mkv": b"data"})
    old_key = tracking.entry_key(entry)

    dest = moves.move_entry_files(entry, dst_root)
    new_key = tracking.entry_key(dest)

    meta_path = tmp_path / "meta.json"
    fav_path = tmp_path / "favorites.json"
    state.atomic_write_json(meta_path, {old_key: {"pinned_id": 1}})
    tracking.save_favorites(fav_path, {old_key})

    moves.migrate_entry_state(
        flags_path=tmp_path / "flags.json",
        meta_path=meta_path, favorites_path=fav_path, old_key=old_key, new_key=new_key
    )

    assert state.read_json(meta_path, None) == {new_key: {"pinned_id": 1}}
    assert tracking.load_favorites(fav_path) == {new_key}
    assert (dest / "2.txt").exists()


@pytest.fixture()
def show(tmp_path):
    folder = tmp_path / "Ongoing" / "Show"
    _populate(folder, {"1.mkv": b"x"})
    return folder


@pytest.fixture()
def later(tmp_path):
    root = tmp_path / "Later"
    root.mkdir()
    return root


def test_move_into_season_creates_the_folder(show, later):
    assert moves.move_into_season(show, later, "Fall 2024") == later / "Fall 2024" / "Show"
    assert not show.exists()


def test_move_into_season_reuses_other_letter_case(show, later):
    (later / "fall 2024").mkdir()
    assert moves.move_into_season(show, later, "Fall 2024") == later / "fall 2024" / "Show"
    assert [p.name for p in later.iterdir()] == ["fall 2024"]


def test_move_without_season_goes_directly_into_later(show, later):
    assert moves.move_into_season(show, later, None) == later / "Show"


def test_failed_move_removes_only_a_new_season_folder(show, later, monkeypatch):
    def fail(*_args):
        raise moves.MoveError("no")
    monkeypatch.setattr(moves, "move_entry_files", fail)
    (later / "Summer 2024").mkdir()
    for season in ("Fall 2024", "Summer 2024"):
        with pytest.raises(moves.MoveError):
            moves.move_into_season(show, later, season)
    assert [p.name for p in later.iterdir()] == ["Summer 2024"]
    assert show.is_dir()


def test_file_in_the_way_of_a_season_folder(show, later):
    (later / "Fall 2024").write_text("x")
    with pytest.raises(moves.MoveError, match="Fall 2024"):
        moves.move_into_season(show, later, "Fall 2024")
    assert show.is_dir()


def test_remove_empty_season_folder_is_careful(later):
    for name in ("Fall 2024", "Spring 2024", "Maybe", "Maybe/Fall 2024"):
        (later / name).mkdir()
    (later / "Spring 2024" / "note.txt").write_text("x")
    for folder in (later / "Fall 2024", later / "Spring 2024", later / "Maybe" / "Fall 2024", later / "Maybe", later):
        moves.remove_empty_season_folder(folder, later)  # never raises
    assert sorted(p.name for p in later.iterdir()) == ["Maybe", "Spring 2024"]
    assert (later / "Maybe" / "Fall 2024").is_dir()


def test_season_named_show_without_season_is_refused(show, later):
    named = show.rename(show.parent / "fall 2024")
    with pytest.raises(moves.MoveError, match="Rename the folder"):
        moves.move_into_season(named, later, None)
    assert (named / "1.mkv").is_file()
    assert list(later.iterdir()) == []


def test_season_named_show_with_known_season_moves(show, later):
    named = show.rename(show.parent / "Fall 2024")
    dest = later / "Fall 2024" / "Fall 2024"
    assert moves.move_into_season(named, later, "Fall 2024") == dest


def _link(link, target):
    try:
        link.symlink_to(target, target_is_directory=(link.parent / target).is_dir())
    except OSError:
        pytest.skip("symlinks are not available")


def test_relative_link_entry_is_refused_and_leaves_no_season_folder(tmp_path, later):
    (tmp_path / "Ongoing").mkdir()
    _populate(tmp_path / "store" / "A", {"1.mkv": b"x"})
    entry = tmp_path / "Ongoing" / "A"
    _link(entry, Path("../store/A"))
    with pytest.raises(moves.MoveError, match="“A” is a relative link"):
        moves.move_into_season(entry, later, "Fall 2024")
    assert (entry / "1.mkv").is_file()
    assert list(later.iterdir()) == []


def test_relative_episode_link_is_refused(show, later, tmp_path):
    (tmp_path / "store").mkdir()
    (tmp_path / "store" / "2.mkv").write_bytes(b"x")
    _link(show / "2.mkv", Path("../../store/2.mkv"))
    with pytest.raises(moves.MoveError, match="2.mkv"):
        moves.move_into_season(show, later, "Fall 2024")
    assert (show / "2.mkv").is_file()
    assert list(later.iterdir()) == []


@pytest.mark.parametrize("target", ["absolute", "1.mkv", "../Show/1.mkv", "gone.mkv"])
def test_links_that_keep_working_still_move(show, later, target):
    _link(show / "2.mkv", show.parent.parent / "Later" if target == "absolute" else Path(target))
    dest = moves.move_into_season(show, later, "Fall 2024")
    assert os.path.islink(dest / "2.mkv")
    assert (dest / "2.mkv").exists() == (target != "gone.mkv")


def test_absolute_link_entry_still_moves(tmp_path, later):
    _populate(tmp_path / "store" / "A", {"1.mkv": b"x"})
    entry = tmp_path / "A"
    _link(entry, tmp_path / "store" / "A")
    assert (moves.move_into_season(entry, later, None) / "1.mkv").is_file()
