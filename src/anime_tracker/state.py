"""Small atomic JSON/JSONL persistence helpers.

All app state except per-entry ``N.txt`` progress lives in JSON/JSONL
files under the OS app-data dirs (see ``paths``). JSON writes are atomic
(write-temp-then-replace in the same directory) so a crash mid-write
cannot truncate the previous good file.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

# Keys recognised by migrate_entry_key. Values are built by later tasks:
#   "meta"      -> JSON object file mapping entry key -> metadata record
#   "favorites" -> JSON list file of entry keys (a list is used on disk;
#                  a set-valued file would also be tolerated as a list)
META_KEY = "meta"
FAVORITES_KEY = "favorites"
#   "flags"     -> JSON object file mapping entry key -> {flag name: true}
FLAGS_KEY = "flags"


def read_json(path: Path, default: Any) -> Any:
    """Return parsed JSON at *path*, or *default* when the file is missing."""
    path = Path(path)
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def set_aside(path: Path) -> None:
    """Rename a damaged file to ``<name>.damaged`` so a write cannot destroy it."""
    path = Path(path)
    os.replace(path, path.with_name(path.name + ".damaged"))


def atomic_write_json(path: Path, obj: Any) -> None:
    """Write *obj* as JSON to *path* atomically (tempfile + os.replace)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            # ASCII escapes, so a file name that is not UTF-8 (held as
            # lone surrogates) can still be written and reads back as is.
            json.dump(obj, fh, ensure_ascii=True, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def append_jsonl(path: Path, record: Any) -> None:
    """Append one JSON record (one line) to the JSONL file at *path*."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    """Return all records in the JSONL file at *path* ([] when missing).

    Blank lines and lines that fail to parse (e.g. a torn write) or do
    not parse to a dict are skipped, so one corrupt line never takes
    down the valid records around it; order is preserved.
    """
    path = Path(path)
    if not path.exists():
        return []
    records: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def migrate_entry_key(
    paths: dict[str, Path], old_key: str, new_key: str, *, merge: bool = False
) -> None:
    """Rename an entry key across state files (used after folder moves).

    ``paths`` maps logical names to files; recognised keys:

    - ``"meta"``, ``"flags"``: JSON object mapping entry key -> record.
      The ``old_key`` entry is moved to ``new_key``.
    - ``"favorites"``: JSON list of entry keys. ``old_key`` is replaced
      by ``new_key`` (order preserved, no duplicates introduced).

    Missing files are fine (skipped). Unknown keys in *paths* are ignored
    so callers can pass the full state-file map. When ``old_key`` is
    absent (or already equals ``new_key``) each file is left untouched.

    Overwrite semantics: if a record already exists under ``new_key``
    in the meta dict, the moved record replaces it (favorites are
    de-duplicated instead). Callers are responsible for ensuring this
    is intended — ``moves.move_entry_files`` aborts on destination
    collisions upstream, so in the move flow a pre-existing
    ``new_key`` record can only be a stale orphan.

    With *merge*, what the user set under ``new_key`` survives: its flags
    are added to the moved ones, and its pin wins over an unpinned record.
    """
    if old_key == new_key:
        return

    for name in (META_KEY, FLAGS_KEY):
        dict_path = paths.get(name)
        if dict_path is None:
            continue
        data = read_json(Path(dict_path), None)
        if isinstance(data, dict) and old_key in data:
            moved, existing = data.pop(old_key), data.get(new_key)
            if merge and isinstance(moved, dict) and isinstance(existing, dict):
                if name == FLAGS_KEY:
                    moved = {**moved, **existing}
                elif existing.get("pinned_id") and not moved.get("pinned_id"):
                    moved = existing
            data[new_key] = moved
            atomic_write_json(Path(dict_path), data)

    fav_path = paths.get(FAVORITES_KEY)
    if fav_path is not None:
        favs = read_json(Path(fav_path), None)
        if isinstance(favs, (list, tuple, set)) and old_key in favs:
            new_favs: list = []
            for key in favs:
                replaced = new_key if key == old_key else key
                if replaced not in new_favs:
                    new_favs.append(replaced)
            atomic_write_json(Path(fav_path), new_favs)
