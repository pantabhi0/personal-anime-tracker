"""Records of deleted items: storage, and which ones still count.

When the app trashes an episode it keeps a record, so the remaining
items keep their numbers and the show keeps its card. The records live
in one JSON list file in the app-data dir.

A damaged file never stops the library from loading; the next write
renames it aside instead of overwriting it.
"""

from __future__ import annotations

import os
import threading
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path, PurePath
from typing import Any

from anime_tracker.library import PlayableItem
from anime_tracker.state import atomic_write_json, read_json
from anime_tracker.trash import TrashedCopy


@dataclass(frozen=True)
class DeletionRecord:
    id: str  # uuid4 hex
    entry_key: str
    group: str
    label: str
    kind: str
    size: int
    episode: int | None
    original_path: str
    deleted_at: float
    copy: TrashedCopy
    emptied: bool = False


def new_record(
    entry_key: str, item: PlayableItem, copy: TrashedCopy, *, now: float
) -> DeletionRecord:
    return DeletionRecord(
        id=uuid.uuid4().hex,
        entry_key=entry_key,
        group=item.group,
        label=item.label,
        kind=item.kind,
        size=item.size,
        episode=item.episode,
        original_path=str(item.path),
        deleted_at=now,
        copy=copy,
    )


def active_items(
    records: list[DeletionRecord], items: list[PlayableItem]
) -> list[PlayableItem]:
    """The deleted items of one entry that still count.

    A record stops counting when its file is back, or when *items* holds
    the same episode in the same group. An episode (or, unnumbered, a
    path) deleted more than once counts once: the newest record wins.
    """
    present = {(item.group, item.episode) for item in items if item.episode is not None}
    newest: dict[tuple, DeletionRecord] = {}
    for record in records:
        if os.path.lexists(record.original_path):
            continue
        if record.episode is None:
            key: tuple = ("path", record.original_path)
        elif (record.group, record.episode) in present:
            continue
        else:
            key = ("episode", record.group, record.episode)
        if key not in newest or record.deleted_at >= newest[key].deleted_at:
            newest[key] = record
    return [
        PlayableItem(
            path=Path(record.original_path),
            kind=record.kind,
            group=record.group,
            label=record.label,
            size=record.size,
            episode=record.episode,
        )
        for record in newest.values()
    ]


def _parse(row: Any) -> DeletionRecord | None:
    """The record stored in *row*, or None if the row is malformed."""
    try:
        record = DeletionRecord(**{**row, "copy": TrashedCopy(**row["copy"])})
    except (TypeError, KeyError):
        return None
    copy = record.copy
    well_formed = (
        all(
            isinstance(value, str)
            for value in (
                record.id,
                record.entry_key,
                record.group,
                record.label,
                record.original_path,
                copy.info_original,
                copy.stamp,
            )
        )
        and all(
            value is None or isinstance(value, str)
            for value in (copy.trashed_path, copy.info_path)
        )
        and record.kind in ("file", "disc")
        and isinstance(record.size, int)
        and isinstance(copy.size, int)
        and (record.episode is None or isinstance(record.episode, int))
        and isinstance(record.deleted_at, (int, float))
        and isinstance(record.emptied, bool)
    )
    return record if well_formed else None


class DeletionStore:
    """Thread-safe store; the file is a JSON list of records.

    Writes work on the raw rows, so a row this version cannot parse is
    skipped but never thrown away.
    """

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()

    def records(self) -> list[DeletionRecord]:
        with self._lock:
            try:
                rows = self._read()
            except (OSError, ValueError):
                return []
        return [record for record in map(_parse, rows) if record is not None]

    def add(self, record: DeletionRecord) -> None:
        with self._lock:
            rows = self._read_for_write()
            rows.append(asdict(record))
            atomic_write_json(self._path, rows)

    def mark_emptied(self, ids: set[str]) -> None:
        with self._lock:
            rows = self._read_for_write()
            changed = False
            for row in rows:
                record = _parse(row)
                if record is not None and record.id in ids and not record.emptied:
                    row["emptied"] = True
                    changed = True
            if changed:
                atomic_write_json(self._path, rows)

    def migrate_entry(self, old_key: str, new_key: str) -> None:
        """Follow an entry folder moved from *old_key* to *new_key*.

        ``copy`` stays as it is: it still describes the trash's own info.
        """
        with self._lock:
            rows = self._read_for_write()
            changed = False
            for row in rows:
                record = _parse(row)
                if record is None or record.entry_key != old_key:
                    continue
                row["entry_key"] = new_key
                original = PurePath(record.original_path)
                if original.is_relative_to(old_key):  # whole components only
                    moved = PurePath(new_key) / original.relative_to(old_key)
                    row["original_path"] = str(moved)
                changed = True
            if changed:
                atomic_write_json(self._path, rows)

    def _read(self) -> list:
        """The raw rows; ``ValueError`` when the file is damaged."""
        rows = read_json(self._path, [])
        if not isinstance(rows, list):
            raise ValueError("deletion records are not a list")
        return rows

    def _read_for_write(self) -> list:
        """Like :meth:`_read`, but a damaged file is renamed aside.

        An unreadable file raises ``OSError`` so it is not replaced.
        """
        try:
            return self._read()
        except ValueError:
            backup = self._path.with_name(self._path.name + ".bad")
            number = 2
            while os.path.lexists(backup):
                backup = self._path.with_name(f"{self._path.name}.bad.{number}")
                number += 1
            os.rename(self._path, backup)
            return []
