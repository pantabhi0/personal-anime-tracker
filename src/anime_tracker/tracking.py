"""Progress tracking: the sole ``N.txt`` writer, history/undo/stats,
the finished log, and favorites.

Progress source of truth is a direct-child ``N.txt`` file in the entry
folder (see ``library.parse_watched``); this module is the only writer.
History and finished records are append-only JSONL in the app-data dir
(via ``state`` helpers), trimmed to a newest tail when they grow past
~2 MB / ~1 MB. Only :func:`rename_in_log` changes a written record. ``entry_key`` (normalized absolute path string) is the
single identity function shared by history, the finished log,
favorites, and (in later tasks) the metadata store.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from anime_tracker import state
from anime_tracker.library import Entry, parse_watched

_LOCK = threading.RLock()

HISTORY_MAX_BYTES = 2 * 1024 * 1024
FINISHED_MAX_BYTES = 1 * 1024 * 1024

_MARKER_RE = re.compile(r"(\d+)\.txt", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Identity
# ---------------------------------------------------------------------------


def entry_key(entry: Entry) -> str:
    """Normalized absolute path string for *entry* (the identity key)."""
    raw = getattr(entry, "path", entry)
    expanded = os.path.expanduser(str(raw))
    return str(Path(os.path.normpath(os.path.abspath(expanded))))


# ---------------------------------------------------------------------------
# JSONL trimming (newest tail, atomic rewrite)
# ---------------------------------------------------------------------------


def _trim_jsonl(path: Path, max_bytes: int) -> None:
    """If *path* exceeds *max_bytes*, atomically rewrite it keeping only
    the newest tail (the newest half of lines, halved again if needed)."""
    path = Path(path)
    try:
        if path.stat().st_size <= max_bytes:
            return
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    except OSError:
        return
    if not lines:
        return
    while len(lines) > 1 and sum(len(line.encode("utf-8")) for line in lines) > max_bytes:
        lines = lines[len(lines) // 2:]
    _write_lines(path, lines)


def _write_lines(path: Path, lines: list[str]) -> None:
    """Atomically replace the text file at *path* with *lines*."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.writelines(lines)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def rename_in_log(path: Path, old_key: str, new_key: str) -> None:
    """Give a renamed show's records in the JSONL log at *path* its new key.

    The folder name saved with them follows. Other lines, unreadable ones
    included, stay as they are.
    """
    path = Path(path)
    old_name, new_name = Path(old_key).name, Path(new_key).name
    with _LOCK:
        if not path.exists():
            return
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        changed = False
        for index, line in enumerate(lines):
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if not isinstance(record, dict) or record.get("key") != old_key:
                continue
            record["key"] = new_key
            for field in ("name", "title"):
                if record.get(field) == old_name:
                    record[field] = new_name
            lines[index] = json.dumps(record, ensure_ascii=False) + "\n"
            changed = True
        if changed:
            _write_lines(path, lines)


def rename_favorite_and_flags(
    favorites_path: Path, flags_path: Path, old_key: str, new_key: str
) -> None:
    """Carry a renamed show's favorite and flags over to *new_key*.

    A damaged file is skipped, without stopping the other one.
    """
    for name, path in (
        (state.FAVORITES_KEY, favorites_path),
        (state.FLAGS_KEY, flags_path),
    ):
        with _LOCK:
            try:
                state.migrate_entry_key({name: path}, old_key, new_key, merge=True)
            except (ValueError, RecursionError):
                pass  # damaged: the library shows a warning about it


def _append_record(path: Path, record: dict, max_bytes: int) -> None:
    state.append_jsonl(Path(path), record)
    _trim_jsonl(Path(path), max_bytes)


# ---------------------------------------------------------------------------
# Progress writer (the only N.txt writer)
# ---------------------------------------------------------------------------


def _marker_files(entry_path: Path) -> list[Path]:
    markers = []
    for child in Path(entry_path).iterdir():
        if child.is_file() and _MARKER_RE.fullmatch(child.name):
            markers.append(child)
    return markers


def _set_watched_locked(
    entry: Entry, count: int, history_path: Path, *, kind: str, ts: float | None
) -> int:
    """Writer body; caller must hold ``_LOCK``. Returns previous count."""
    previous = parse_watched(entry.path)
    clamped = max(0, int(count))
    # Always normalize markers to exactly the target (or none at 0),
    # even when the count is unchanged: pre-existing duplicate N.txt
    # files must not survive a set. History is appended either way
    # (briefed contract); undo skips from == to records.
    if clamped > 0:
        target = Path(entry.path) / f"{clamped}.txt"
        # Write the new marker first so a failure leaves the old one intact.
        target.touch(exist_ok=True)
        for marker in _marker_files(entry.path):
            if marker.name != target.name:
                marker.unlink()
    else:
        for marker in _marker_files(entry.path):
            marker.unlink()
    entry.watched = clamped
    _append_record(
        Path(history_path),
        {
            "key": entry_key(entry),
            "name": entry.name,
            "from": previous,
            "to": clamped,
            "kind": kind,
            "ts": time.time() if ts is None else float(ts),
        },
        HISTORY_MAX_BYTES,
    )
    return previous


def set_watched(
    entry: Entry,
    count: int,
    *,
    history_path: Path,
    kind: str = "set",
    ts: float | None = None,
) -> int:
    """Set *entry*'s watched count; the only ``N.txt`` writer.

    Clamps to ``>= 0`` (no upper clamp). Writes ``<count>.txt`` then
    removes other marker files; at 0 removes all markers. Appends a
    history record and returns the previous count. Markers are
    normalized and history appended even when the count is unchanged.
    Raises ``OSError`` on unwritable entry folders.
    """
    with _LOCK:
        return _set_watched_locked(entry, count, history_path, kind=kind, ts=ts)


# ---------------------------------------------------------------------------
# History / undo
# ---------------------------------------------------------------------------


def read_history(
    history_path: Path, *, key: str | None = None, limit: int = 50
) -> list[dict]:
    """History records, newest first. ``limit=None`` means all;
    ``limit=0`` (or negative) yields an empty list."""
    records = state.read_jsonl(Path(history_path))
    if key is not None:
        records = [r for r in records if r.get("key") == key]
    records.reverse()
    if limit is not None:
        records = records[: max(0, int(limit))]
    return records


def undo_watched(entry: Entry, *, history_path: Path) -> int | None:
    """Undo *entry*'s newest progress change whose ``to`` is the current
    count, applying its ``from`` through the writer as ``kind="undo"``.

    Returns the new count, or ``None`` (writing nothing) when no
    matching non-undo record exists. Progress-only: the finished log
    is never touched.
    """
    with _LOCK:
        current = parse_watched(entry.path)
        entry.watched = current
        key = entry_key(entry)
        target: int | None = None
        for rec in read_history(history_path, key=key, limit=None):
            if rec.get("kind") == "undo":
                continue
            try:
                to_value = int(rec["to"])
                from_value = int(rec["from"])
            except (KeyError, TypeError, ValueError):
                continue
            if to_value == current and from_value != current:
                target = from_value
                break
        if target is None:
            return None
        _set_watched_locked(entry, target, history_path, kind="undo", ts=None)
        return entry.watched


# ---------------------------------------------------------------------------
# Stats
# ---------------------------------------------------------------------------


def _as_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def compute_stats(history: list[dict], finished: list[dict], *, now: float) -> dict:
    """Roll up history/finished logs as of *now* (epoch seconds).

    ``episodes_this_week``/``shows_touched_this_week`` cover the last
    7 days counting only forward progress (positive ``to - from``);
    ``streak_days`` counts consecutive local days with forward
    progress ending today (or yesterday, if today has none yet);
    ``finished_this_year`` counts currently-finished keys whose
    latest finish falls in ``now``'s year.
    """
    now = float(now)
    now_dt = datetime.fromtimestamp(now)
    cutoff = now - 7 * 86400
    episodes = 0
    shows: set[str] = set()
    progress_days: set[date] = set()
    for rec in history or []:
        ts = _as_float(rec.get("ts"))
        frm = _as_int(rec.get("from"))
        to = _as_int(rec.get("to"))
        if ts is None or frm is None or to is None:
            continue
        delta = to - frm
        if delta <= 0:
            continue
        progress_days.add(datetime.fromtimestamp(ts).date())
        if ts >= cutoff:
            episodes += delta
            ident = rec.get("key") or rec.get("name")
            if ident:
                shows.add(str(ident))

    streak = 0
    day = now_dt.date()
    if day not in progress_days:
        day -= timedelta(days=1)
    while day in progress_days:
        streak += 1
        day -= timedelta(days=1)

    finished_this_year = 0
    for state_entry in finished_summary(finished or []).values():
        finished_at = state_entry.get("finished_at")
        if (
            state_entry.get("finished")
            and finished_at is not None
            and datetime.fromtimestamp(float(finished_at)).year == now_dt.year
        ):
            finished_this_year += 1

    return {
        "episodes_this_week": episodes,
        "shows_touched_this_week": len(shows),
        "streak_days": streak,
        "finished_this_year": finished_this_year,
    }


# ---------------------------------------------------------------------------
# Finished log
# ---------------------------------------------------------------------------


def append_finished(finished_path: Path, record: dict) -> None:
    """Append one finished-log record (JSONL), trimming if oversized."""
    with _LOCK:
        _append_record(Path(finished_path), dict(record), FINISHED_MAX_BYTES)


def read_finished(finished_path: Path) -> list[dict]:
    """All finished-log records in append (chronological) order."""
    return state.read_jsonl(Path(finished_path))


def finished_summary(records: list[dict]) -> dict[str, dict]:
    """Latest state per key derived from chronological *records*.

    Each value: ``{finished, finished_at, rewatches, total, name,
    watched}`` where ``rewatches`` is the number of finish events
    after the first for that key.
    """
    summary: dict[str, dict] = {}
    finish_counts: dict[str, int] = {}
    for rec in records or []:
        key = rec.get("key") or rec.get("name")
        if not key:
            continue
        key = str(key)
        entry = summary.setdefault(
            key,
            {
                "finished": False,
                "finished_at": None,
                "rewatches": 0,
                "total": None,
                "name": rec.get("name"),
                "watched": 0,
            },
        )
        if rec.get("kind") == "finished":
            finish_counts[key] = finish_counts.get(key, 0) + 1
            entry["finished"] = True
            ts_value = _as_float(rec.get("ts"))
            entry["finished_at"] = ts_value
            if rec.get("total") is not None:
                entry["total"] = rec["total"]
            if rec.get("watched") is not None:
                entry["watched"] = rec["watched"]
            if rec.get("name") is not None:
                entry["name"] = rec["name"]
        elif rec.get("kind") == "unfinished":
            entry["finished"] = False
            entry["finished_at"] = None
            if rec.get("name") is not None:
                entry["name"] = rec["name"]
    for key, entry in summary.items():
        entry["rewatches"] = max(0, finish_counts.get(key, 0) - 1)
    return summary


def mark_finished(
    finished_path: Path,
    key: str,
    *,
    name: str,
    total: int | None,
    watched: int,
    ts: float | None = None,
    anilist_id: int | None = None,
    title: str | None = None,
    cover: str | None = None,
    manual: bool = False,
) -> dict:
    """Append a finish event for *key*; returns its summary entry."""
    with _LOCK:
        append_finished(
            finished_path,
            {
                "key": str(key),
                "name": name,
                "kind": "finished",
                "total": total,
                "watched": watched,
                "anilist_id": anilist_id,
                "title": title,
                "cover": cover,
                "manual": bool(manual),
                "ts": time.time() if ts is None else float(ts),
            },
        )
        return finished_summary(read_finished(finished_path)).get(str(key), {})


def unmark_finished(
    finished_path: Path, key: str, ts: float | None = None
) -> dict:
    """Append an unfinish event for *key*; returns its summary entry."""
    with _LOCK:
        append_finished(
            finished_path,
            {
                "key": str(key),
                "kind": "unfinished",
                "total": None,
                "watched": 0,
                "ts": time.time() if ts is None else float(ts),
            },
        )
        return finished_summary(read_finished(finished_path)).get(str(key), {})


def should_auto_finish(
    *, status: str | None, total: int | None, watched: int, item_count: int
) -> bool:
    """Auto-finish guard: only a FINISHED work whose total is both
    reached by *watched* and exactly matched by the on-disk item
    count (guards mixed multi-work entries; airing shows never pass).
    """
    return (
        status == "FINISHED"
        and total is not None
        and watched >= total
        and item_count == total
    )


def manual_finished_key(anilist_id: int) -> str:
    """Stable finished-log key for a folderless (manual) AniList entry."""
    return f"manual:{int(anilist_id)}"


def add_manual_finished(
    finished_path: Path,
    anilist_id: int,
    *,
    name: str,
    total: int | None,
    ts: float | None = None,
) -> bool:
    """Log a folderless already-watched AniList show as finished.

    Returns ``False`` (appending nothing) when that manual key
    already has an active finish.
    """
    key = manual_finished_key(anilist_id)
    with _LOCK:
        current = finished_summary(read_finished(finished_path)).get(key)
        if current is not None and current.get("finished"):
            return False
        append_finished(
            finished_path,
            {
                "key": key,
                "name": name,
                "kind": "finished",
                "total": total,
                "watched": total if total is not None else 0,
                "anilist_id": int(anilist_id),
                "manual": True,
                "ts": time.time() if ts is None else float(ts),
            },
        )
        return True


# ---------------------------------------------------------------------------
# Favorites
# ---------------------------------------------------------------------------


def load_favorites(path: Path) -> set[str]:
    """Favorite entry keys from the JSON list file ([] when missing)."""
    data = state.read_json(Path(path), None)
    if isinstance(data, (list, tuple, set)):
        return {str(item) for item in data}
    if isinstance(data, dict):
        return {str(k) for k in data.keys()}
    return set()


def save_favorites(path: Path, keys) -> None:
    """Persist favorite *keys* atomically as a sorted JSON list."""
    with _LOCK:
        state.atomic_write_json(Path(path), sorted(str(k) for k in keys))


def toggle_favorite(path: Path, key: str) -> bool:
    """Toggle *key* in the favorites file; returns its new state."""
    with _LOCK:
        try:
            favorites = load_favorites(path)
        except (ValueError, RecursionError):
            state.set_aside(path)
            favorites = set()
        if key in favorites:
            favorites.discard(key)
            save_favorites(path, favorites)
            return False
        favorites.add(key)
        save_favorites(path, favorites)
        return True


# ---------------------------------------------------------------------------
# Per-show flags
# ---------------------------------------------------------------------------

FLAGS = ("on_hold", "hide_missing")


def load_flags(path: Path) -> dict[str, dict]:
    """Flags that are on, as ``{entry key: {flag name: true}}``."""
    data = state.read_json(Path(path), {})
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    return {key: flags for key, flags in data.items() if isinstance(flags, dict)}


def set_flag(path: Path, key: str, name: str, value: bool) -> None:
    """Turn flag *name* of entry *key* on or off."""
    with _LOCK:
        try:
            data = load_flags(path)
        except (ValueError, RecursionError):
            state.set_aside(path)
            data = {}
        flags = data.setdefault(str(key), {})
        if value:
            flags[name] = True
        else:
            flags.pop(name, None)
        if not flags:
            del data[str(key)]
        state.atomic_write_json(Path(path), data)
