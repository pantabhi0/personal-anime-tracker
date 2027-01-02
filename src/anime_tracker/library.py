"""Library discovery, playable items, ordering, and progress parsing.

An *entry* is the highest folder under a registered root that directly
contains at least one playable item (a supported video file, or a Blu-ray
disc folder). Discovery descends through folders that contain nothing
playable directly (franchise containers) and stops at the first entry
folder; everything beneath an entry belongs to that entry as grouped
contents, never as separate entries. The root itself is never an entry,
nor is a season folder directly inside a Later root (see
:func:`is_season_folder`).

Items under an entry follow one recursive total order: a directory's
direct items (video files plus any disc folders directly inside it) come
first, sorted by season, parsed episode number, then natural-sort name; child
directories follow in name order, depth-first, applying the same rule.
A disc folder emits exactly one ``kind="disc"`` item and is never
descended into, so ``.m2ts`` streams are never listed as items.

When an entry holds several seasons, the later ones are numbered on from
the one before (see :func:`number_items`), so one count covers them all.

Deleted items (see ``deletions``) still count towards an entry's
numbering; the Windows Recycle Bin is never searched.

Progress is ``N.txt`` in the entry folder only (see :func:`parse_watched`).
This module only reads it; the sole writer lives in ``tracking``.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from anime_tracker.settings import Root

VIDEO_EXTS: frozenset[str] = frozenset(
    {".mkv", ".mp4", ".avi", ".mov", ".mpg", ".mpeg", ".webm", ".ts", ".flv", ".wmv"}
)

# Directory names never descended into during discovery or item collection.
# ``CERTIFICATE`` only legitimately appears inside a BDMV disc; a stray
# top-level folder of that name is not treated as a content group either.
SKIP_DIR_NAMES: frozenset[str] = frozenset(
    {".git", "__pycache__", ".venv", "node_modules", "CERTIFICATE"}
)

# The Windows Recycle Bin, at the top of every drive; matched in any case.
RECYCLE_BIN_NAME = "$recycle.bin"

ItemKind = Literal["file", "disc"]


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PlayableItem:
    path: Path
    kind: ItemKind
    # Directory containing the item, relative to the entry folder;
    # "." for items directly in the entry folder.
    group: str
    # File name for files; disc folder name for discs.
    label: str
    size: int
    episode: int | None

    @property
    def season(self) -> int | None:
        """The season this belongs to; 0 for specials, None when not known.

        Read from the file name, else from the closest folder that names one.
        A file directly in the show folder is otherwise of season 1.
        """
        stem = Path(self.label).stem
        folders = [self.path.parent.name] if self.group == "." else self.group.split("/")
        for text in (stem, *reversed(folders)):
            match = _SEASON_RE.search(text)
            if match:
                return int(next(filter(None, match.groups())))
        return 1 if self.group == "." else None


@dataclass
class Entry:
    path: Path
    root: Root
    name: str
    items: list[PlayableItem] = field(default_factory=list)
    watched: int = 0
    # Items the app deleted that still count towards numbering.
    deleted: list[PlayableItem] = field(default_factory=list)

    @property
    def available(self) -> int:
        return len(self.items)

    @property
    def known(self) -> int:
        return len(self.items) + len(self.deleted)

    @property
    def numbers(self) -> list[int]:
        return number_items(self.items, self.deleted)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _natural_key(text: str):
    """Key splitting *text* into text/number chunks so ``a2`` < ``a10``."""
    parts = []
    for chunk in re.split(r"(\d+)", text.casefold()):
        if chunk.isdecimal():
            parts.append((1, int(chunk), ""))
        else:
            parts.append((0, 0, chunk))
    return tuple(parts)


def _is_skipped_dir_name(name: str) -> bool:
    return (
        name.startswith(".")
        or name in SKIP_DIR_NAMES
        or name.casefold() == RECYCLE_BIN_NAME
    )


def _safe_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _disc_size(disc_dir: Path) -> int:
    total = 0
    for dirpath, _dirnames, filenames in os.walk(disc_dir):
        for name in filenames:
            try:
                total += (Path(dirpath) / name).stat().st_size
            except OSError:
                continue
    return total


def _list_dir(path: Path) -> list[Path]:
    """Children of *path*; unreadable/missing dirs yield an empty list."""
    try:
        return list(path.iterdir())
    except OSError:
        return []


def _sort_key(item: PlayableItem):
    season = item.season
    # Specials (season 0) follow the numbered seasons.
    return (item.episode is None, not season, season or 0,
            item.episode if item.episode is not None else 0,
            _natural_key(item.label), item.label)


# ---------------------------------------------------------------------------
# Episode numbers
# ---------------------------------------------------------------------------

_SEASON_EPISODE_RE = re.compile(r"[Ss]\d+[Ee](\d{1,4})")
_EP_PREFIX_RE = re.compile(
    r"(?i)(?:^|[^a-z0-9])ep(?:isode)?\.?[\s\-_.]*(\d{1,4})(?=[\s\-_.(\[]|$)"
)
_DASH_NUMBER_RE = re.compile(r" - (\d{1,4})(?=\s*(?:-|$|\[|\())")
_LEADING_NUMBER_RE = re.compile(
    r"^\s*(?:\[[^\]]*\]\s*[-_. ]*)?(\d{1,4})(?=[\s\-_.(\[]|$)"
)
# "S02", "S02E03", "Season 2" and "2nd Season". Not "Final Season - 05",
# where the number is the episode.
_SEASON_RE = re.compile(
    r"(?i)(?<![a-z0-9])(?:s(\d{1,2})(?=e\d|[^a-z0-9]|$)"
    r"|season[ ._]*(\d{1,2})(?![a-z0-9])"
    r"|(\d{1,2})(?:st|nd|rd|th)[ ._-]+season(?![a-z]))"
)
_TRAILING_NUMBER_RE = re.compile(r"[\s\-_.](\d{1,4})\s*$")


def episode_number(filename: str) -> int | None:
    """Best-effort episode number parsed from a file/disc *filename*.

    Patterns, in priority order: ``S02E03`` season/episode codes
    (``S00E06`` → 6), an ``ep01``/``Episode 12`` prefix, a `` - NNN -``
    style dashed number, a leading plain number (optionally after a
    ``[Group]`` prefix), and a trailing plain number preceded by a
    separator. Returns ``None`` when nothing matches.
    """
    stem = Path(str(filename)).stem
    match = _SEASON_EPISODE_RE.search(stem)
    if match:
        return int(match.group(1))
    match = _EP_PREFIX_RE.search(stem)
    if match:
        return int(match.group(1))
    match = _DASH_NUMBER_RE.search(stem)
    if match:
        return int(match.group(1))
    match = _LEADING_NUMBER_RE.match(stem)
    if match:
        return int(match.group(1))
    match = _TRAILING_NUMBER_RE.search(stem)
    if match:
        return int(match.group(1))
    return None


def _library_key(item: PlayableItem):
    """Sort key giving the order of :func:`collect_entry_items`."""
    parts = () if item.group == "." else item.group.split("/")
    # A parent's tuple is a prefix of its children's, so it sorts first.
    return (tuple((_natural_key(p), p) for p in parts), _sort_key(item))


def number_items(items: list[PlayableItem], deleted: list[PlayableItem]) -> list[int]:
    """The number of each of *items*: its parsed episode, else its 1-based
    position among *items* and *deleted* together in library order.

    Episodes of a later season are numbered on from the season before, unless
    their file names already do that. Specials and extras are not.
    """
    merged = sorted([*items, *deleted], key=_library_key)
    position = {id(item): place for place, item in enumerate(merged, start=1)}
    shifts = _season_shifts(merged)
    return [
        position[id(item)]
        if item.episode is None
        else item.episode + shifts.get(item.season, 0)
        for item in items
    ]


def _season_shifts(merged: list[PlayableItem]) -> dict[int, int]:
    """What to add to the episodes of each season; *merged* is all items of
    an entry in library order."""
    seasons: dict[int, list[tuple[int, PlayableItem]]] = {}
    unnumbered = []  # positions, which are the numbers of these items
    for place, item in enumerate(merged, start=1):
        season = item.season
        if season:
            seasons.setdefault(season, []).append((place, item))
        if item.episode is None:
            unnumbered.append(place)
    shifts: dict[int, int] = {}
    end = 0  # the highest number so far
    for season in sorted(seasons):
        numbered = [(p, i) for p, i in seasons[season] if i.episode is not None]
        if not numbered:
            continue
        shift = 0
        if season != min(seasons):
            start = min(place for place, _ in numbered)
            before = max([end, *(place for place in unnumbered if place < start)])
            lowest = min(item.episode for _, item in numbered)
            if before and lowest <= before:
                shift = before + (lowest == 0)  # an episode 0 needs a number too
        shifts[season] = shift
        end = max(end, *(shift + _last_held(item) for _, item in numbered))
    return shifts


# "01-02", "E01-E02" and "S01E01E02": one file holding several episodes.
# A lookahead, so that "S01E01" does not use up the "01" that starts the span.
_EPISODE_SPAN_RE = re.compile(
    r"(?<!\d)(?=(\d{1,4})(?:[-~+&][Ee]?|[Ee])(\d{1,4})(?!\d))"
)

# More missing than this means a number in a file name was not an episode.
_MAX_MISSING = 100


def _episodes_held(item: PlayableItem) -> set[int]:
    held = {item.episode}
    for first, last in _EPISODE_SPAN_RE.findall(Path(item.label).stem):
        if int(first) == item.episode:
            held.update(range(int(first), int(last) + 1))
    return held


def _last_held(item: PlayableItem) -> int:
    held = _episodes_held(item)
    # A longer span is something else, such as a resolution.
    return max(held) if len(held) <= _MAX_MISSING else item.episode


def missing_episodes(entry: Entry, total: int | None) -> list[int]:
    """Unwatched episodes missing below the highest one on disk.

    Looks only at files directly in the entry folder, and returns nothing
    when any of them has no readable number. Episodes the app deleted are not
    missing. Those before the first file count only when *total* shows that
    the numbering starts at 1, not where an earlier season ended.
    """
    everything = [*entry.items, *entry.deleted]
    items = [
        (item, number)
        for item, number in zip(everything, number_items(everything, []))
        if item.group == "."
    ]
    if not items or any(i.episode is None or i.kind != "file" for i, _ in items):
        return []
    held = {n + number - i.episode for i, number in items for n in _episodes_held(i)}
    highest = max(number for _, number in items)
    # An earlier season in a subfolder has the numbers before a shifted one.
    from_one = any(number == i.episode for i, number in items)
    first = 1 if from_one and total is not None and highest <= total else min(held)
    missing = [n for n in range(max(first, entry.watched + 1), highest) if n not in held]
    return missing if len(missing) <= _MAX_MISSING else []


# ---------------------------------------------------------------------------
# Progress parsing
# ---------------------------------------------------------------------------

_WATCHED_RE = re.compile(r"(\d+)\.txt", re.IGNORECASE)


def parse_watched(entry_path: Path) -> int:
    """Watched count from a direct-child ``N.txt`` of *entry_path*.

    Absent → 0. If a user created several markers, the largest N wins;
    nested ``N.txt`` files are ignored.
    """
    watched = 0
    for child in _list_dir(Path(entry_path)):
        try:
            if not child.is_file():
                continue
        except OSError:
            continue
        match = _WATCHED_RE.fullmatch(child.name)
        if match:
            watched = max(watched, int(match.group(1)))
    return watched


# ---------------------------------------------------------------------------
# Blu-ray disc detection
# ---------------------------------------------------------------------------


def _child_named(parent: Path, wanted: str) -> Path | None:
    """Direct child of *parent* whose name case-insensitively equals *wanted*."""
    wanted_folded = wanted.casefold()
    for child in _list_dir(parent):
        if child.name.casefold() == wanted_folded:
            return child
    return None


def is_bluray_disc_dir(dir_path: Path) -> bool:
    """True when *dir_path* is a disc folder: it contains a ``BDMV``
    directory holding ``index.bdmv`` or a ``STREAM/`` subdirectory."""
    dir_path = Path(dir_path)
    bdmv = _child_named(dir_path, "BDMV")
    if bdmv is None:
        return False
    try:
        if not bdmv.is_dir():
            return False
    except OSError:
        return False
    index = _child_named(bdmv, "index.bdmv")
    if index is not None:
        try:
            if index.is_file():
                return True
        except OSError:
            pass
    stream = _child_named(bdmv, "STREAM")
    if stream is not None:
        try:
            return stream.is_dir()
        except OSError:
            return False
    return False


# ---------------------------------------------------------------------------
# Item collection
# ---------------------------------------------------------------------------


def _file_item(path: Path, group: str) -> PlayableItem:
    return PlayableItem(
        path=path,
        kind="file",
        group=group,
        label=path.name,
        size=_safe_size(path),
        episode=episode_number(path.name),
    )


def _disc_item(path: Path, group: str) -> PlayableItem:
    return PlayableItem(
        path=path,
        kind="disc",
        group=group,
        label=path.name,
        size=_disc_size(path),
        episode=episode_number(path.name),
    )


def _resolved(path: Path) -> Path:
    try:
        return path.resolve(strict=False)
    except OSError:
        return path


def _collect(directory: Path, entry_path: Path, ancestors: frozenset[Path]) -> list[PlayableItem]:
    try:
        rel = directory.relative_to(entry_path)
    except ValueError:
        rel = Path(".")
    group = "." if str(rel) == "." else rel.as_posix()

    direct: list[PlayableItem] = []
    child_dirs: list[Path] = []
    for child in _list_dir(directory):
        try:
            is_dir = child.is_dir()
        except OSError:
            continue
        if is_dir:
            if _is_skipped_dir_name(child.name):
                continue
            if is_bluray_disc_dir(child):
                # A disc belongs to the directory containing the disc folder.
                direct.append(_disc_item(child, group))
            else:
                child_dirs.append(child)
        elif child.suffix.lower() in VIDEO_EXTS:
            direct.append(_file_item(child, group))

    direct.sort(key=_sort_key)
    items = list(direct)
    for child_dir in sorted(child_dirs, key=lambda p: (_natural_key(p.name), p.name)):
        resolved = _resolved(child_dir)
        if resolved in ancestors:  # symlink cycle guard
            continue
        items.extend(_collect(child_dir, entry_path, ancestors | {resolved}))
    return items


def collect_entry_items(entry_path: Path) -> list[PlayableItem]:
    """All playable items under *entry_path* in the recursive total order."""
    entry_path = Path(entry_path)
    if is_bluray_disc_dir(entry_path):
        return [_disc_item(entry_path, ".")]
    return _collect(entry_path, entry_path, frozenset({_resolved(entry_path)}))


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


_SEASON_FOLDER_RE = re.compile(r"(?i)(winter|spring|summer|fall) \d{4}")


def is_season_folder(name: str) -> bool:
    """True for a season folder name such as ``Fall 2026``, in any case."""
    return _SEASON_FOLDER_RE.fullmatch(name) is not None


def _directly_contains_playable(directory: Path) -> bool:
    if is_bluray_disc_dir(directory):
        return True
    for child in _list_dir(directory):
        try:
            if child.is_file() and child.suffix.lower() in VIDEO_EXTS:
                return True
        except OSError:
            continue
    return False


def _entry_dirs_under(
    directory: Path,
    ancestors: frozenset[Path],
    keep: frozenset[Path],
    *,
    include_self: bool = False,
    season_folders: bool = False,
) -> list[Path]:
    found: list[Path] = []
    child_dirs: list[Path] = []
    for child in _list_dir(directory):
        try:
            if not child.is_dir():
                continue
        except OSError:
            continue
        if _is_skipped_dir_name(child.name):
            continue
        child_dirs.append(child)
    for child in sorted(child_dirs, key=lambda p: _natural_key(p.name)):
        resolved = _resolved(child)
        if resolved in ancestors:
            continue
        next_ancestors = ancestors | {resolved}
        if season_folders and is_season_folder(child.name):
            found.extend(_entry_dirs_under(child, next_ancestors, keep))
        elif child in keep or _directly_contains_playable(child):
            found.append(child)
        else:
            found.extend(
                _entry_dirs_under(child, next_ancestors, keep, include_self=True)
            )
    if include_self and not child_dirs:
        found.append(directory)
    return found


def discover_entries(
    root: Root, *, keep: frozenset[Path] = frozenset()
) -> list[Entry]:
    """Entries under *root*, sorted by path. The root itself is never an
    entry, and no entry is searched for beneath another entry.

    Folders in *keep* count as entries even with nothing playable
    directly inside. In a Later root, season folders directly inside it are
    searched for shows but are never entries themselves.
    """
    root_path = Path(root.path)
    entries: list[Entry] = []
    for entry_dir in _entry_dirs_under(
        root_path,
        frozenset({_resolved(root_path)}),
        keep,
        season_folders=root.kind == "later",
    ):
        entries.append(
            Entry(
                path=entry_dir,
                root=root,
                name=entry_dir.name,
                items=collect_entry_items(entry_dir),
                watched=parse_watched(entry_dir),
            )
        )
    entries.sort(key=lambda e: e.path)
    return entries


# ---------------------------------------------------------------------------
# Lookup by path
# ---------------------------------------------------------------------------


def _normalize_absolute(raw_path: str) -> Path:
    expanded = os.path.expanduser(str(raw_path))
    return Path(os.path.normpath(os.path.abspath(expanded)))


def find_entry_by_path(roots: list[Root], raw_path: str) -> Entry | None:
    """Entry for *raw_path* within its containing root, else ``None``.

    The path is normalized, the longest registered root containing it is
    selected, that root is re-discovered, and the entry whose path matches
    exactly is returned.
    """
    target = _normalize_absolute(raw_path)
    containing: Root | None = None
    for root in roots or []:
        root_path = Path(root.path)
        try:
            target.relative_to(root_path)
        except ValueError:
            continue
        if containing is None or len(root_path.parts) > len(Path(containing.path).parts):
            containing = root
    if containing is None:
        return None
    for entry in discover_entries(containing):
        if entry.path == target:
            return entry
    return None
