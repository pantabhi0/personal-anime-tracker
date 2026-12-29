"""Following show folders that were renamed or moved outside the app.

State is saved under a show's folder path, so a folder renamed in a file
manager would look like a new show. ``folders.json`` in the app-data dir
remembers what each folder looked like when it was last seen. When one is
gone and a new one is recognisably the same, its state is carried over.

A folder is recognised by its file-system id, which a rename keeps. Ids are
reused after a deletion, so the folder must also be unmodified or share a
file size. Drives without lasting ids fall back to the same files, by name
and size, in the same library folder. An unclear match is left alone.
"""

from __future__ import annotations

import logging
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from anime_tracker import state, tracking

_LOG = logging.getLogger(__name__)

Pair = tuple[str, str]  # (old key, new key)


def _folder_id(path: Path) -> tuple[int | None, int | None]:
    """The folder's file-system id and modification time, where it has them."""
    try:
        info = os.stat(path)
    except OSError:
        return None, None
    return info.st_ino or None, info.st_mtime_ns


@dataclass(frozen=True)
class Folder:
    """What a show folder looked like when it was last seen."""

    id: int | None
    mtime: int | None
    root: str
    items: list  # [group, label, size] of each item

    @classmethod
    def of(cls, entry) -> "Folder":
        folder_id, mtime = _folder_id(entry.path)
        items = [[i.group, i.label, i.size] for i in entry.items]
        return cls(folder_id, mtime, entry.root.path, items)

    @classmethod
    def parse(cls, row) -> "Folder | None":
        try:
            folder = cls(**row)
            folder.sizes()
        except (TypeError, ValueError):
            return None
        return folder

    def sizes(self) -> set[int]:
        return {size for _group, _label, size in self.items if size}

    def same_id(self, other: "Folder") -> bool:
        return self.id is not None and self.id == other.id

    def same_folder(self, other: "Folder") -> bool:
        return self.same_id(other) and (
            self.mtime == other.mtime or bool(self.sizes() & other.sizes())
        )

    def same_files(self, other: "Folder") -> bool:
        return (
            self.root == other.root
            and self.items == other.items
            and bool(self.sizes())
        )


def _unique_pairs(olds: dict, news: dict, same: Callable) -> list[Pair]:
    """Pairs that match each other and nothing else."""
    matches = [(o, n) for o in olds for n in news if same(olds[o], news[n])]
    old_keys = [o for o, _ in matches]
    new_keys = [n for _, n in matches]
    return [
        (o, n) for o, n in matches if old_keys.count(o) == 1 and new_keys.count(n) == 1
    ]


def _is_gone(key: str, now: dict[str, Folder]) -> bool:
    """True when no folder has the path *key* any more."""
    if not os.path.lexists(key):
        return True
    # Where case is ignored, the old spelling still leads to the folder.
    for other in now:
        if other != key and other.casefold() == key.casefold():
            try:
                return os.path.samefile(other, key)
            except OSError:
                return False
    return False


def _in_order(pairs: list[Pair]) -> list[Pair]:
    """*pairs* sorted so that each name is given up before it is taken.

    Folders that swapped names have no such order and are left out.
    """
    waiting = dict(pairs)
    ordered = []
    while ready := [old for old, new in waiting.items() if new not in waiting]:
        ordered += [(old, waiting.pop(old)) for old in ready]
    return ordered


def find_renames(seen: dict[str, Folder], now: dict[str, Folder]) -> list[Pair]:
    """``(old key, new key)`` of each renamed folder, in the order to apply."""
    new = {key: folder for key, folder in now.items() if key not in seen}
    gone = {
        key: folder
        for key, folder in seen.items()
        if key not in now and _is_gone(key, now)
    }
    # Paths that now lead to another folder than before.
    replaced = {
        key
        for key, folder in now.items()
        if key in seen and None not in (folder.id, seen[key].id)
        and not folder.same_id(seen[key])
    }
    pairs = _unique_pairs(
        {**gone, **{key: seen[key] for key in replaced}},
        {**new, **{key: now[key] for key in replaced}},
        Folder.same_folder,
    )
    for old, renamed in pairs:
        gone.pop(old, None)
        new.pop(renamed, None)
    return _in_order(pairs + _unique_pairs(gone, new, Folder.same_files))


class FolderIndex:
    """The folders last seen, by entry key. Not thread-safe."""

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._seen: dict[str, Folder] | None = None

    def _load(self) -> dict[str, Folder]:
        try:
            data = state.read_json(self._path, {})
        except (ValueError, RecursionError):
            data = {}  # damaged: rebuilt from the folders on disk
        if not isinstance(data, dict):
            return {}
        parsed = {key: Folder.parse(row) for key, row in data.items()}
        return {key: folder for key, folder in parsed.items() if folder is not None}

    def update(self, entries: list, carry_over: Callable[[str, str], None]) -> bool:
        """Compare *entries* with the folders last seen, then remember them.

        Calls ``carry_over(old_key, new_key)`` for each renamed folder; True
        when there was one. If that raises ``OSError``, the folder is tried
        again at the next update.
        """
        if self._seen is None:
            self._seen = self._load()
        now = {tracking.entry_key(entry): Folder.of(entry) for entry in entries}
        pairs = find_renames(self._seen, now)
        seen = dict(self._seen)
        retry: set[str] = set()
        for index, (old, new) in enumerate(pairs):
            try:
                carry_over(old, new)
            except OSError:
                _LOG.warning("Could not follow a renamed folder.", exc_info=True)
                # The rest may depend on this one.
                retry = {key for pair in pairs[index:] for key in pair}
                break
            seen.pop(old, None)
        seen.update((key, folder) for key, folder in now.items() if key not in retry)
        if seen != self._seen:
            self._seen = seen
            state.atomic_write_json(
                self._path, {key: asdict(folder) for key, folder in seen.items()}
            )
        return bool(pairs)
