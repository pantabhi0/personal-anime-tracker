"""Library discovery, playable items, ordering, and progress parsing."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from anime_tracker import library
from anime_tracker.library import (
    Entry,
    PlayableItem,
    collect_entry_items,
    discover_entries,
    episode_number,
    find_entry_by_path,
    is_bluray_disc_dir,
    parse_watched,
)
from anime_tracker.settings import Root


def root_of(tmp_path: Path, kind: str = "completed") -> Root:
    return Root(path=str(tmp_path / "root"), kind=kind)


@pytest.fixture()
def lib_root(tmp_path, make_files) -> Path:
    root = tmp_path / "root"
    root.mkdir(parents=True, exist_ok=True)
    return root


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------


def test_video_exts_exact_set():
    assert library.VIDEO_EXTS == frozenset(
        {".mkv", ".mp4", ".avi", ".mov", ".mpg", ".mpeg", ".webm", ".ts", ".flv", ".wmv"}
    )


def test_skip_dir_names_contents():
    for name in (".git", "__pycache__", ".venv", "node_modules", "CERTIFICATE"):
        assert name in library.SKIP_DIR_NAMES


# ---------------------------------------------------------------------------
# episode_number
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "filename,expected",
    [
        ("Show S02E03.mkv", 3),
        ("[Group] Show S01E12 [1080p].mkv", 12),
        ("Show S00E06.mkv", 6),
        ("show s02e03.mkv", 3),
        ("Death Note - 003 - Ep.mkv", 3),
        ("Death Note - 003 -.mkv", 3),
        ("[Group] Show - 01.mkv", 1),
        ("Show - 12.mkv", 12),
        ("003 - Title.mkv", 3),
        ("03.mkv", 3),
        ("Show 12.mkv", 12),
        ("ep01.mkv", 1),
        ("Show EP12.mkv", 12),
        ("OVA.mkv", None),
        ("Movie.mkv", None),
        ("[Group] Show [1080p].mkv", None),
    ],
)
def test_episode_number(filename, expected):
    assert episode_number(filename) == expected


# ---------------------------------------------------------------------------
# parse_watched
# ---------------------------------------------------------------------------


def test_parse_watched_absent_is_zero(tmp_path):
    assert parse_watched(tmp_path) == 0


def test_parse_watched_direct_child_only(tmp_path, make_files):
    make_files(tmp_path, "2.txt", "sub/9.txt", "notes.txt")
    assert parse_watched(tmp_path) == 2


def test_parse_watched_largest_wins(tmp_path, make_files):
    make_files(tmp_path, "3.txt", "7.txt", "5.txt")
    assert parse_watched(tmp_path) == 7


def test_parse_watched_ignores_directories_named_like_markers(tmp_path):
    (tmp_path / "9.txt").mkdir()
    assert parse_watched(tmp_path) == 0


def test_parse_watched_missing_dir_is_zero(tmp_path):
    assert parse_watched(tmp_path / "nope") == 0


# ---------------------------------------------------------------------------
# is_bluray_disc_dir
# ---------------------------------------------------------------------------


def test_disc_dir_with_index_and_stream(tmp_path, make_bdmv):
    disc = make_bdmv(tmp_path / "Show")
    assert is_bluray_disc_dir(disc) is True


def test_disc_dir_with_only_stream(tmp_path):
    stream = tmp_path / "Show" / "BDMV" / "STREAM"
    stream.mkdir(parents=True)
    (stream / "00000.m2ts").touch()
    assert is_bluray_disc_dir(tmp_path / "Show") is True


def test_disc_dir_with_only_index(tmp_path):
    bdmv = tmp_path / "Show" / "BDMV"
    bdmv.mkdir(parents=True)
    (bdmv / "index.bdmv").touch()
    assert is_bluray_disc_dir(tmp_path / "Show") is True


def test_empty_bdmv_dir_is_not_disc(tmp_path):
    (tmp_path / "Show" / "BDMV").mkdir(parents=True)
    assert is_bluray_disc_dir(tmp_path / "Show") is False


def test_no_bdmv_is_not_disc(tmp_path):
    (tmp_path / "Show").mkdir()
    assert is_bluray_disc_dir(tmp_path / "Show") is False
    assert is_bluray_disc_dir(tmp_path / "missing") is False


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


def test_franchise_container_yields_one_entry_per_season(lib_root, make_files, tmp_path):
    make_files(
        lib_root,
        "Franchise/Season 1/ep01.mkv",
        "Franchise/Season 1/ep02.mkv",
        "Franchise/Season 2/ep01.mkv",
    )
    entries = discover_entries(Root(path=str(lib_root), kind="completed"))
    assert [e.name for e in entries] == ["Season 1", "Season 2"]
    assert [e.available for e in entries] == [2, 1]
    assert all(isinstance(e, Entry) for e in entries)


def test_flat_release_folder_yields_one_entry(lib_root, make_files):
    make_files(
        lib_root,
        "MASHLE S02/MASHLE S02E01.mkv",
        "MASHLE S02/MASHLE S02E02.mkv",
        "MASHLE S02/cover.jpg",
    )
    entries = discover_entries(Root(path=str(lib_root), kind="ongoing"))
    assert len(entries) == 1
    assert entries[0].name == "MASHLE S02"
    assert entries[0].root.kind == "ongoing"
    assert [i.label for i in entries[0].items] == [
        "MASHLE S02E01.mkv",
        "MASHLE S02E02.mkv",
    ]


def test_mixed_loose_files_and_subfolder_is_one_entry(lib_root, make_files):
    make_files(
        lib_root,
        "Beyond the Boundary/Movie.mkv",
        "Beyond the Boundary/S01/ep01.mkv",
        "Beyond the Boundary/S01/ep02.mkv",
    )
    entries = discover_entries(Root(path=str(lib_root), kind="completed"))
    assert len(entries) == 1
    entry = entries[0]
    assert entry.name == "Beyond the Boundary"
    # Direct items first, then the subgroup depth-first.
    assert [(i.group, i.label) for i in entry.items] == [
        (".", "Movie.mkv"),
        ("S01", "ep01.mkv"),
        ("S01", "ep02.mkv"),
    ]


def test_entries_sorted_by_path(lib_root, make_files):
    make_files(lib_root, "Zeta/ep01.mkv", "Alpha/ep01.mkv", "Mid/ep01.mkv")
    entries = discover_entries(Root(path=str(lib_root), kind="completed"))
    assert [e.path for e in entries] == sorted(e.path for e in entries)
    assert [e.name for e in entries] == ["Alpha", "Mid", "Zeta"]


def test_root_itself_is_never_an_entry(lib_root, make_files):
    make_files(lib_root, "loose.mkv", "Show/ep01.mkv")
    entries = discover_entries(Root(path=str(lib_root), kind="completed"))
    assert [e.name for e in entries] == ["Show"]


def test_missing_root_yields_no_entries(tmp_path):
    entries = discover_entries(Root(path=str(tmp_path / "nope"), kind="completed"))
    assert entries == []


def test_empty_leaf_folder_is_discovered(lib_root):
    (lib_root / "Upcoming Anime").mkdir()

    entries = discover_entries(Root(path=str(lib_root), kind="completed"))

    assert len(entries) == 1
    assert entries[0].name == "Upcoming Anime"
    assert entries[0].items == []
    assert entries[0].available == 0


def test_empty_parent_with_empty_leaf_discovers_only_leaf(lib_root):
    (lib_root / "Anime Collection" / "Upcoming Anime").mkdir(parents=True)

    entries = discover_entries(Root(path=str(lib_root), kind="completed"))

    assert [entry.name for entry in entries] == ["Upcoming Anime"]


def test_discovery_skips_hidden_and_system_dirs(lib_root, make_files):
    make_files(
        lib_root,
        ".hidden/Ghost/ep01.mkv",
        "Show/direct.mkv",
        "Show/.secret/ep01.mkv",
        "Show/node_modules/pkg/ep01.mkv",
        "Show/__pycache__/ep01.mkv",
        "Show/.venv/lib/ep01.mkv",
        "Show/real/ep01.mkv",
    )
    entries = discover_entries(Root(path=str(lib_root), kind="completed"))
    assert [e.name for e in entries] == ["Show"]
    assert [(i.group, i.label) for i in entries[0].items] == [
        (".", "direct.mkv"),
        ("real", "ep01.mkv"),
    ]


def test_watched_filled_from_entry_folder_only(lib_root, make_files):
    make_files(lib_root, "Show/ep01.mkv", "Show/ep02.mkv", "Show/2.txt", "Show/sub/9.txt")
    (lib_root / "Show" / "sub").mkdir(exist_ok=True)
    entries = discover_entries(Root(path=str(lib_root), kind="completed"))
    assert entries[0].watched == 2
    assert entries[0].available == 2


# ---------------------------------------------------------------------------
# Item collection / ordering
# ---------------------------------------------------------------------------


def test_direct_items_sorted_by_episode_then_natural_name(lib_root, make_files):
    show = lib_root / "Show"
    make_files(
        lib_root,
        "Show/ep10.mkv",
        "Show/ep2.mkv",
        "Show/ep1.mkv",
        "Show/OVA.mkv",
        "Show/Outro.mkv",
    )
    items = collect_entry_items(show)
    assert [i.label for i in items] == ["ep1.mkv", "ep2.mkv", "ep10.mkv", "Outro.mkv", "OVA.mkv"]
    assert [i.episode for i in items] == [1, 2, 10, None, None]
    assert all(i.group == "." and i.kind == "file" for i in items)


def test_natural_name_sort_for_unnumbered_items(lib_root, make_files):
    show = lib_root / "Show"
    make_files(lib_root, "Show/a10.mkv", "Show/a2.mkv", "Show/b1.mkv")
    items = collect_entry_items(show)
    assert [i.label for i in items] == ["a2.mkv", "a10.mkv", "b1.mkv"]


def test_deep_nesting_depth_first_after_direct_items(lib_root, make_files):
    # Entry is "Season 1" (it directly contains 00.mkv); CD1/CD2 are groups.
    make_files(
        lib_root,
        "Show/Season 1/00.mkv",
        "Show/Season 1/CD2/ep02.mkv",
        "Show/Season 1/CD1/ep01.mkv",
        "Show/Season 1/CD10/ep10.mkv",
    )
    entry_path = lib_root / "Show" / "Season 1"
    items = collect_entry_items(entry_path)
    assert [(i.group, i.label) for i in items] == [
        (".", "00.mkv"),
        ("CD1", "ep01.mkv"),
        ("CD2", "ep02.mkv"),
        ("CD10", "ep10.mkv"),
    ]


def test_child_dirs_depth_first_in_name_order(lib_root, make_files):
    make_files(
        lib_root,
        "Show/movie.mkv",
        "Show/B-group/b1.mkv",
        "Show/A-group/a1.mkv",
        "Show/A-group/deep/a2.mkv",
    )
    items = collect_entry_items(lib_root / "Show")
    assert [(i.group, i.label) for i in items] == [
        (".", "movie.mkv"),
        ("A-group", "a1.mkv"),
        ("A-group/deep", "a2.mkv"),
        ("B-group", "b1.mkv"),
    ]


def test_file_sizes_recorded(lib_root, make_files):
    show = lib_root / "Show"
    make_files(lib_root, "Show/ep01.mkv")
    (show / "ep01.mkv").write_bytes(b"x" * 123)
    items = collect_entry_items(show)
    assert items[0].size == 123
    assert isinstance(items[0], PlayableItem)


def test_symlink_cycles_do_not_hang(lib_root, make_files):
    make_files(lib_root, "Show/ep01.mkv")
    (lib_root / "Show" / "loop").symlink_to(lib_root / "Show", target_is_directory=True)
    (lib_root / "self").symlink_to(lib_root, target_is_directory=True)
    items = collect_entry_items(lib_root / "Show")
    assert [i.label for i in items] == ["ep01.mkv"]
    entries = discover_entries(Root(path=str(lib_root), kind="completed"))
    assert [e.name for e in entries] == ["Show"]


def test_collect_skips_certificate_dir(lib_root, make_files):
    make_files(lib_root, "Show/ep01.mkv", "Show/CERTIFICATE/ep02.mkv")
    items = collect_entry_items(lib_root / "Show")
    assert [i.label for i in items] == ["ep01.mkv"]


# ---------------------------------------------------------------------------
# BDMV discs as items
# ---------------------------------------------------------------------------


def test_bdmv_folder_yields_one_disc_item_and_no_m2ts(lib_root, make_bdmv):
    show = make_bdmv(lib_root / "Show")
    entries = discover_entries(Root(path=str(lib_root), kind="completed"))
    assert len(entries) == 1
    entry = entries[0]
    assert entry.path == show
    assert len(entry.items) == 1
    item = entry.items[0]
    assert item.kind == "disc"
    assert item.path == show
    assert item.label == "Show"
    assert item.group == "."
    assert all(not i.label.endswith(".m2ts") for i in entry.items)


def test_disc_contents_never_items_even_with_video_ext(lib_root, make_bdmv):
    show = make_bdmv(lib_root / "Show")
    (show / "BDMV" / "STREAM" / "00001.mkv").touch()
    items = collect_entry_items(show)
    assert [(i.kind, i.label) for i in items] == [("disc", "Show")]


def test_disc_under_season_subfolder_sorts_inside_season_group(lib_root, make_files, make_bdmv):
    make_files(lib_root, "Show/Movie.mkv")
    make_bdmv(lib_root / "Show" / "Season 1" / "Disc 1")
    make_files(lib_root, "Show/Season 1/ep01.mkv")
    entries = discover_entries(Root(path=str(lib_root), kind="completed"))
    assert len(entries) == 1
    entry = entries[0]
    discs = [i for i in entry.items if i.kind == "disc"]
    assert len(discs) == 1
    assert discs[0].group == "Season 1"
    assert discs[0].label == "Disc 1"
    assert discs[0].path == lib_root / "Show" / "Season 1" / "Disc 1"
    # Direct entry items first, then Season 1 group items.
    assert entry.items[0].label == "Movie.mkv"
    assert all(not i.label.endswith(".m2ts") for i in entry.items)


def test_disc_size_is_total_disc_size(lib_root, make_bdmv):
    show = make_bdmv(lib_root / "Show")
    (show / "BDMV" / "STREAM" / "00000.m2ts").write_bytes(b"y" * 50)
    items = collect_entry_items(show)
    assert items[0].kind == "disc"
    assert items[0].size == 50


# ---------------------------------------------------------------------------
# find_entry_by_path
# ---------------------------------------------------------------------------


def test_find_entry_by_path_exact(lib_root, make_files):
    make_files(lib_root, "Show/ep01.mkv", "Other/ep01.mkv")
    roots = [Root(path=str(lib_root), kind="completed")]
    found = find_entry_by_path(roots, str(lib_root / "Show"))
    assert found is not None
    assert found.name == "Show"


def test_find_entry_by_path_trailing_slash(lib_root, make_files):
    make_files(lib_root, "Show/ep01.mkv")
    roots = [Root(path=str(lib_root), kind="completed")]
    found = find_entry_by_path(roots, str(lib_root / "Show") + "/")
    assert found is not None
    assert found.name == "Show"


def test_find_entry_by_path_container_and_root_are_none(lib_root, make_files):
    make_files(lib_root, "Franchise/Season 1/ep01.mkv")
    roots = [Root(path=str(lib_root), kind="completed")]
    assert find_entry_by_path(roots, str(lib_root / "Franchise")) is None
    assert find_entry_by_path(roots, str(lib_root)) is None
    assert find_entry_by_path(roots, str(lib_root / "Missing")) is None


def test_find_entry_by_path_selects_containing_root(tmp_path, make_files):
    root_a = tmp_path / "rootA"
    root_b = tmp_path / "rootB"
    make_files(root_a, "Show/ep01.mkv")
    make_files(root_b, "Show/ep01.mkv", "Show/ep02.mkv")
    roots = [
        Root(path=str(root_a), kind="completed"),
        Root(path=str(root_b), kind="ongoing"),
    ]
    found_b = find_entry_by_path(roots, str(root_b / "Show"))
    found_a = find_entry_by_path(roots, str(root_a / "Show"))
    assert found_b is not None and found_b.root.kind == "ongoing"
    assert found_b.available == 2
    assert found_a is not None and found_a.root.kind == "completed"
    assert found_a.available == 1


def test_find_entry_by_path_outside_all_roots(lib_root, make_files, tmp_path):
    make_files(lib_root, "Show/ep01.mkv")
    roots = [Root(path=str(lib_root), kind="completed")]
    assert find_entry_by_path(roots, str(tmp_path / "elsewhere")) is None
    assert find_entry_by_path([], str(lib_root / "Show")) is None


@pytest.mark.parametrize("reverse", [False, True])
def test_tied_names_are_numbered_in_listed_order(lib_root, make_files, monkeypatch, reverse):
    # Windows cannot hold names that differ only in case.
    case_pair = ["Movie.mkv"] if os.name == "nt" else ["Movie.mkv", "movie.mkv"]
    make_files(
        lib_root,
        *(f"Show/{name}" for name in case_pair),
        "Show/Part 1 end.mkv",
        "Show/Part 01 end.mkv",
        "Show/S2/a.mkv",
        "Show/S2/c.mkv",
        "Show/S02/b.mkv",
        "Show/S02/d.mkv",
    )
    # The filesystem's listing order must not matter.
    real = library._list_dir
    monkeypatch.setattr(
        library, "_list_dir", lambda p: sorted(real(p), reverse=reverse)
    )
    items = collect_entry_items(lib_root / "Show")
    assert [i.label for i in items] == [
        *case_pair, "Part 01 end.mkv", "Part 1 end.mkv",
        "b.mkv", "d.mkv", "a.mkv", "c.mkv",
    ]
    numbers = list(range(1, len(items) + 1))
    assert library.number_items(items, []) == numbers
    for gone in range(len(items)):
        rest = items[:gone] + items[gone + 1:]
        expected = [n for n in numbers if n != gone + 1]
        assert library.number_items(rest, [items[gone]]) == expected


def test_kept_folder_stays_an_entry_without_direct_episodes(lib_root, make_files):
    make_files(lib_root, "Show/OVA/Show OVA - 01.mkv")
    root = Root(path=str(lib_root), kind="completed")
    assert [e.name for e in discover_entries(root)] == ["OVA"]
    kept = discover_entries(root, keep=frozenset({lib_root / "Show"}))
    assert [e.name for e in kept] == ["Show"]
    assert kept[0].available == 1


def test_recycle_bin_is_never_an_entry(lib_root, make_files):
    make_files(lib_root, "$RECYCLE.BIN/S-1-5/$RABC.mkv", "$Recycle.Bin/x.mkv", "Show/ep 01.mkv")
    assert [e.name for e in discover_entries(Root(path=str(lib_root), kind="completed"))] == ["Show"]


def test_recycle_bin_inside_a_show_is_not_collected(lib_root, make_files):
    make_files(lib_root, "Show/ep 01.mkv", "Show/$recycle.bin/$RABC.mkv")
    entry = discover_entries(Root(path=str(lib_root), kind="completed"))[0]
    assert [i.label for i in entry.items] == ["ep 01.mkv"]


def test_superscript_digit_in_names_does_not_crash(lib_root, make_files):
    # "²".isdigit() is True but int("²") raises.
    make_files(lib_root, "Show²/Show 2².mkv", "Show²/Show 10.mkv", "Show²/²/Show 1.mkv", "²/ep01.mkv")
    entries = discover_entries(Root(path=str(lib_root), kind="completed"))
    assert sorted(e.name for e in entries) == ["Show²", "²"]


# ---------------------------------------------------------------- missing episodes

def _show(tmp_path, *names, watched=0, deleted=()):
    root = Root(path=str(tmp_path), kind="ongoing")
    def item(name, kind="file"):
        group, _, label = name.rpartition("/")
        return library.PlayableItem(
            path=tmp_path / name, kind=kind, group=group or ".", label=label,
            size=1, episode=library.episode_number(label),
        )
    return library.Entry(
        path=tmp_path, root=root, name="Show", watched=watched,
        items=[item(n) for n in names], deleted=[item(n) for n in deleted],
    )


@pytest.mark.parametrize("names,watched,total,missing", [
    (["S - 01.mkv", "S - 02.mkv"], 0, 12, []),
    (["S - 01.mkv", "S - 04.mkv"], 0, None, [2, 3]),
    (["S - 01.mkv", "S - 04.mkv"], 2, None, [3]),  # watched gaps do not matter
    (["S - 01.mkv", "S - 04.mkv"], 3, None, []),
    (["S - 03.mkv", "S - 04.mkv"], 0, 12, [1, 2]),
    (["S - 03.mkv", "S - 04.mkv"], 1, 12, [2]),
    (["S - 13.mkv", "S - 15.mkv"], 0, 12, [14]),  # second season numbered on
    (["S - 13.mkv", "S - 14.mkv"], 0, None, []),
    (["S - 1100.mkv", "S - 1101.mkv"], 0, None, []),
    (["S - 01.mkv", "S - 1080.mkv"], 0, None, []),  # not an episode number
    (["S - 01.mkv", "Movie.mkv", "S - 04.mkv"], 0, None, []),
    (["S - 01-02.mkv", "S - 03.mkv"], 0, None, []),
    (["S01E01-E02.mkv", "S01E03E04.mkv", "S01E05.mkv"], 0, None, []),
    (["S - 01.mkv", "S - 02.mkv", "OVA/S - 05.mkv"], 0, None, []),
    ([], 0, 12, []),
    (["S01E01.mkv", "S01E03.mkv", "S02E01.mkv", "S02E03.mkv"], 0, None, [2, 5]),
    (["S01E01.mkv", "S01E02.mkv", "S02E01.mkv", "S02E02.mkv"], 2, None, []),
    (["S02E01.mkv", "S02E02.mkv", "Season 1/01.mkv", "Season 1/02.mkv"], 0, 12, []),
])
def test_missing_episodes(tmp_path, names, watched, total, missing):
    assert library.missing_episodes(_show(tmp_path, *names, watched=watched), total) == missing


def test_episodes_deleted_by_the_app_are_not_missing(tmp_path):
    show = _show(tmp_path, "S - 01.mkv", "S - 04.mkv", deleted=["S - 02.mkv"])
    assert library.missing_episodes(show, None) == [3]


# ---------------------------------------------------------------- several seasons

S1 = [f"Show S01E0{n}.mkv" for n in (1, 2, 3)]
S2 = [f"Show S02E0{n}.mkv" for n in (1, 2, 3)]


@pytest.mark.parametrize("names,numbers", [
    (S1 + S2, [1, 2, 3, 4, 5, 6]),
    (S1 + ["Show S2 - 01.mkv", "Show 3rd Season - 01.mkv"], [1, 2, 3, 4, 5]),
    (["01.mkv", "02.mkv", "Season 2/01.mkv", "Season 2/CD1/02.mkv"], [1, 2, 3, 4]),
    (["Season 1/01.mkv", "Season 2/01.mkv", "Season 10/01.mkv"], [1, 2, 3]),
    # One season keeps its own numbers, as saved progress uses them.
    (S2, [1, 2, 3]),
    (["Movie.mkv", "Season 1/01.mkv", "Season 1/02.mkv"], [1, 1, 2]),
    (["Movie.mkv", "Show S02E00.mkv", "Show S02E01.mkv"], [3, 0, 1]),
    # So do seasons that are already numbered on.
    (["S01E01.mkv", "S01E12.mkv", "S02E13.mkv", "S03E01.mkv"], [1, 12, 13, 14]),
    (["Show The Final Season 01.mkv", "Show The Final Season 02.mkv"], [1, 2]),
    (["Show Final Season - 01.mkv", "Show Final Season - 02.mkv"], [1, 2]),
    # Gaps, files of several episodes, episode 0 and resolutions.
    (["S01E01.mkv", "S01E04.mkv", "S02E01.mkv"], [1, 4, 5]),
    (["S01E01-E02.mkv", "S02E01.mkv"], [1, 3]),
    (["S01E01.mkv", "S02E00.mkv", "S02E01.mkv"], [1, 2, 3]),
    (["S01E01-1080p.mkv", "S02E01.mkv"], [1, 2]),
    # Files without a number take the place they have in the order.
    (["A.mkv", "B.mkv", "Season 2/01.mkv", "Season 2/C.mkv"], [1, 2, 3, 4]),
    # Specials and extras are not part of any season.
    (S1 + ["Show S00E02.mkv", "OVA/01.mkv"] + S2, [1, 2, 3, 2, 1, 4, 5, 6]),
])
def test_later_seasons_are_numbered_on(tmp_path, names, numbers):
    assert _show(tmp_path, *names).numbers == numbers


def test_deleted_season_keeps_later_seasons_numbered_on(tmp_path):
    assert _show(tmp_path, *S2, deleted=S1).numbers == [4, 5, 6]


def test_season_of_the_show_folder_applies_to_its_files(tmp_path):
    entry = _show(tmp_path / "Show S2", "01.mkv", "Season 1/01.mkv")
    assert entry.numbers == [2, 1]


def test_seasons_in_one_folder_are_listed_in_order(lib_root, make_files):
    special = "Show S00E01.mkv"
    make_files(lib_root, *(f"Show/{n}" for n in (*S2, special, *S1)))
    items = collect_entry_items(lib_root / "Show")
    assert [i.label for i in items] == [*S1, *S2, special]


# ---------------------------------------------------------------------------
# Later folders
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name, expected", [
    ("Fall 2026", True), ("winter 2027", True), ("Autumn 2026", False),
    ("Fall 26", False), ("Summer 2026 Extras", False), ("2026", False),
])
def test_is_season_folder(name, expected):
    assert library.is_season_folder(name) is expected


def test_season_folders_in_later_are_never_shows(lib_root, make_files):
    make_files(lib_root, "Fall 2026/stray.mkv", "Fall 2026/Show A/Show A - 01.mkv", "Show B/Show B - 01.mkv")
    (lib_root / "winter 2027").mkdir()
    (lib_root / "Summer 2026" / "Show C").mkdir(parents=True)

    later = discover_entries(Root(path=str(lib_root), kind="later"))
    assert sorted(e.name for e in later) == ["Show A", "Show B", "Show C"]

    other = discover_entries(Root(path=str(lib_root), kind="ongoing"))
    assert sorted(e.name for e in other) == ["Fall 2026", "Show B", "Show C", "winter 2027"]


def test_season_name_deeper_in_later_is_an_ordinary_folder(lib_root):
    (lib_root / "Maybe" / "Fall 2026").mkdir(parents=True)
    assert [e.name for e in discover_entries(Root(path=str(lib_root), kind="later"))] == ["Fall 2026"]
