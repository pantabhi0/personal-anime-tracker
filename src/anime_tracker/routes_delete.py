"""Delete routes: move chosen items of one entry to the system trash.

Items are named by group, label and size, and matched against a fresh
scan, so only what the scan found can be deleted: a request never turns
into a path. Errors never contain absolute paths.
"""

from __future__ import annotations

import time

from flask import Blueprint, jsonify

from anime_tracker import tracking
from anime_tracker.app import (
    TrackerServices,
    error_response,
    json_body,
    require_entry,
)
from anime_tracker.deletions import new_record
from anime_tracker.trash import TrashError

_CHANGED = "This file changed since the page loaded. Refresh and try again."
_DISC = "This show folder is itself a disc. Delete it from your file manager."
_UNSAVED = "Moved to the trash, but the app could not save its record of it."
_STOPPED = "Not deleted, because the app could not save its record of deleted episodes."
_LINKED = (
    "This episode is in a linked folder outside this show. "
    "Delete it from your file manager."
)


def _parse_items(raw) -> list[tuple[str, str, int]] | None:
    """Unique ``(group, label, size)`` requests, or None if malformed."""
    if not isinstance(raw, list) or not raw:
        return None
    wanted: dict[tuple[str, str, int], None] = {}  # ordered set
    for row in raw:
        if not isinstance(row, dict):
            return None
        group, label, size = row.get("group"), row.get("label"), row.get("size")
        if not (isinstance(group, str) and isinstance(label, str)):
            return None
        if not isinstance(size, int) or isinstance(size, bool):
            return None
        wanted[group, label, size] = None
    return list(wanted)


def delete_refusal(entry, item) -> str | None:
    """Why *item* of *entry* must not be deleted here, or None if it may be.

    The scan follows folder links but the trash moves the real file, so
    the folder holding the item must really be inside the show. An item
    that is itself a link is fine: only the link moves.
    """
    if item.path == entry.path:
        return _DISC
    try:
        show = entry.path.resolve(strict=True)
        folder = item.path.parent.resolve(strict=True)
    except (OSError, RuntimeError):  # RuntimeError: a link loop before 3.13
        return _LINKED
    return None if folder.is_relative_to(show) else _LINKED


def _delete(services: TrackerServices, entry, wanted) -> tuple[list, list]:
    """Trash the *wanted* items of *entry*: ``(deleted, failed)``."""
    key = tracking.entry_key(entry)
    found = {(i.group, i.label, i.size): i for i in entry.items}
    deleted: list[dict] = []
    failed: list[dict] = []
    stopped = False  # set once a record cannot be saved
    for group, label, size in wanted:
        item = found.get((group, label, size))
        if stopped:
            error = _STOPPED
        elif item is None:
            error = _CHANGED
        elif (refusal := delete_refusal(entry, item)) is not None:
            error = refusal
        else:
            try:
                copy = services.trash.move(item.path)
            except TrashError as exc:
                error = str(exc)
            else:
                record = new_record(
                    key, item, copy, now=time.time(), items=entry.items
                )
                try:
                    # Saved at once, so a later failure cannot lose it.
                    services.deletions.add(record)
                except OSError:
                    error = _UNSAVED
                    # Unrecorded deletions would renumber the files left.
                    stopped = True
                else:
                    deleted.append({"group": group, "label": label, "size": size})
                    continue
        failed.append({"group": group, "label": label, "error": error})
    return deleted, failed


def register(app, services: TrackerServices) -> None:
    bp = Blueprint("delete", __name__)

    @bp.post("/api/delete-episodes")
    def delete_episodes():
        body = json_body()
        wanted = _parse_items(body.get("items"))
        if wanted is None:
            return error_response("Choose the episodes to delete.", 400)
        with services.delete_lock:
            services.invalidate()  # match against what is on disk now
            entry, err = require_entry(services, body.get("key"))
            if err is not None:
                return err
            deleted, failed = _delete(services, entry, wanted)
            services.invalidate()
        return jsonify({"deleted": deleted, "failed": failed})

    app.register_blueprint(bp)
