"""Action routes: play/open-folder/open-url/move/sort-later.

Launches always go through ``playback`` argv builders and the injected
launcher (``services.launcher(argv)`` in tests; a detached ``Popen``
in production — never a shell string). Lookup failures from preset
resolution surface as 502 with the playback message.
"""

from __future__ import annotations

import urllib.parse
from pathlib import Path

from flask import Blueprint, jsonify

from anime_tracker import metadata, moves, playback, tracking
from anime_tracker.app import (
    TrackerServices,
    entry_view,
    error_response,
    json_body,
    needs_sorting,
    require_entry,
)
from anime_tracker.library import is_season_folder
from anime_tracker.settings import Root
from anime_tracker.titles import clean_title

# What reading or replacing a state file raises: ValueError for bad JSON or
# text, RecursionError for JSON nested too deeply.
_STATE_ERRORS = (OSError, ValueError, RecursionError)

_RECORDS_NOT_MOVED = (
    "Moved, but the app could not update its record of deleted episodes. "
    "Episode numbers may be wrong, so check the list before deleting watched "
    "episodes."
)
_DETAILS_NOT_MOVED = (
    "Moved, but the app could not carry over all of this show's details, marks or history."
)
_NEITHER_MOVED = (
    "Moved, but the app could not update its record of deleted episodes or "
    "carry over all of this show's details, marks or history. Episode numbers may "
    "be wrong, so check the list before deleting watched episodes."
)


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _launch(services: TrackerServices, argv: list[str], *, key, item_index):
    try:
        services.launcher(argv)
    except LookupError as exc:
        return error_response(str(exc), 502)
    except OSError:
        # Never embed the OS error (it carries absolute paths) in the reply.
        return error_response("Could not launch the program.", 502)
    # Never return argv: it contains absolute executable/media paths.
    return jsonify({"ok": True, "key": key, "item_index": item_index})


def _resolve_item(entry, body: dict, *, required: bool):
    """Resolve ``item_index`` against the cache-discovered *entry*.

    Returns ``(item, None)`` on success, ``(None, response)`` on failure:
    missing/non-integer/bool index → 400; negative/out-of-range → 404.
    ``required=False`` (open-folder reveal) allows an absent index.
    """
    if "item_index" not in body or body.get("item_index") is None:
        if required:
            return None, error_response("Missing item_index.", 400)
        return None, None
    index = body.get("item_index")
    if not _is_int(index):  # rejects bools, strings, floats, lists
        return None, error_response("item_index must be an integer.", 400)
    if index < 0 or index >= len(entry.items):
        return None, error_response("Bad episode index.", 404)
    return entry.items[index], None


def register(app, services: TrackerServices) -> None:
    bp = Blueprint("actions", __name__)

    @bp.post("/api/play")
    def play():
        body = json_body()
        # Cache-resolved entry: the same object/version the client saw
        # via /api/library + /api/show (never a fresh re-discovery).
        entry, err = require_entry(services, body.get("key"))
        if err is not None:
            return err
        item, err = _resolve_item(entry, body, required=True)
        if err is not None:
            return err
        try:
            argv = playback.build_player_argv(services.settings, item.path)
        except LookupError as exc:
            return error_response(str(exc), 502)
        # item.path is the disc *folder* for BDMV items, the file for episodes.
        return _launch(
            services, argv, key=tracking.entry_key(entry),
            item_index=body["item_index"],
        )

    @bp.post("/api/open-folder")
    def open_folder():
        body = json_body()
        entry, err = require_entry(services, body.get("key"))
        if err is not None:
            return err
        item, err = _resolve_item(entry, body, required=False)
        if err is not None:
            return err
        reveal = item.path if item is not None else None
        try:
            argv = playback.build_file_manager_argv(
                services.settings, entry.path, reveal=reveal
            )
        except LookupError as exc:
            return error_response(str(exc), 502)
        return _launch(
            services, argv, key=tracking.entry_key(entry),
            item_index=body.get("item_index"),
        )

    @bp.post("/api/open-app-dir")
    def open_app_dir():
        body = json_body()
        which = body.get("which", "data")
        if which not in ("config", "data"):
            return error_response("which must be 'config' or 'data'.", 400)
        target = services.config_dir if which == "config" else services.data_dir
        try:
            argv = playback.build_file_manager_argv(services.settings, target)
        except LookupError as exc:
            return error_response(str(exc), 502)
        except OSError:
            return error_response("Could not launch the program.", 502)
        try:
            services.launcher(argv)
        except LookupError as exc:
            return error_response(str(exc), 502)
        except OSError:
            return error_response("Could not launch the program.", 502)
        # Never return argv or the absolute app-data path.
        return jsonify({"ok": True, "which": which})

    @bp.post("/api/open-url")
    def open_url():
        body = json_body()
        kind = body.get("kind", "anilist")
        if not isinstance(kind, str):
            return error_response("Unknown link kind.", 400)
        query = body.get("query")
        if query is not None and not isinstance(query, str):
            return error_response("Query must be a string.", 400)
        query = (query or "").strip()
        key = body.get("key")
        entry = services.find_entry(key) if isinstance(key, str) else None
        if kind == "livechart":
            return jsonify({"url": "https://www.livechart.me/schedule"})
        if kind == "nyaa":
            q = query
            if not q and entry is not None:
                q = entry_view(services, entry)["title"]
            url = "https://nyaa.si/?f=0&c=0_0&q=" + urllib.parse.quote_plus(q)
            return jsonify({"url": url})
        if kind == "anilist":
            anilist_id = None
            if entry is not None:
                record = services.meta_store.get(tracking.entry_key(entry))
                if record:
                    anilist_id = record.get("pinned_id")
                    if anilist_id is None and isinstance(record.get("meta"), dict):
                        anilist_id = record["meta"].get("anilist_id")
            if _is_int(anilist_id) and anilist_id > 0:
                return jsonify({"url": f"https://anilist.co/anime/{anilist_id}"})
            # Unusable stored id: fall through to the search URL. Error
            # strings below stay generic — no query/paths echoed back.
            q = query
            if not q and entry is not None:
                q = entry_view(services, entry)["title"]
            url = "https://anilist.co/search/anime?search=" + urllib.parse.quote_plus(q)
            return jsonify({"url": url})
        return error_response("Unknown link kind.", 400)

    @bp.post("/api/move")
    def move():
        body = json_body()
        # Held so a delete cannot interleave with the move.
        with services.delete_lock:
            return _move(body)

    def _move(body: dict):
        entry, err = require_entry(services, body.get("key"))
        if err is not None:
            return err
        dest_raw = body.get("dest_root")
        if not isinstance(dest_raw, str) or not dest_raw.strip():
            return error_response("Choose a destination library folder.", 400)
        dest_root = None
        for root in services.settings.roots:
            if root.path == dest_raw or Path(root.path) == Path(dest_raw):
                dest_root = root
                break
        if dest_root is None:
            # Normalized comparison (trailing slash etc.).
            from anime_tracker.picker import normalize_path_str

            wanted = normalize_path_str(dest_raw)
            for root in services.settings.roots:
                if normalize_path_str(root.path) == wanted:
                    dest_root = root
                    break
        if dest_root is None:
            return error_response("Destination is not a registered library folder.", 400)
        if Path(dest_root.path) == Path(entry.root.path):
            return error_response("That entry is already in that library folder.", 400)
        try:
            dest_path, warning = _relocate(entry, dest_root)
        except moves.MoveError as exc:
            return error_response(str(exc), 400)
        folder = dest_path.parent
        reply = {
            "ok": True,
            "key": tracking.entry_key(dest_path),
            "folder": None if folder == Path(dest_root.path) else folder.name,
        }
        if warning is not None:
            reply["warning"] = warning
        return jsonify(reply)

    @bp.post("/api/sort-later")
    def sort_later():
        with services.delete_lock:
            sorted_count, failed, warnings = 0, [], []
            for entry in services.get_entries():
                if not needs_sorting(entry, _saved_meta(entry)):
                    continue
                try:
                    _, warning = _relocate(entry, entry.root)
                except moves.MoveError as exc:
                    failed.append({"name": entry.name, "error": str(exc)})
                    continue
                sorted_count += 1
                if warning is not None and warning not in warnings:
                    warnings.append(warning)
        reply = {"ok": True, "sorted": sorted_count, "failed": failed}
        if warnings:
            reply["warning"] = " ".join(warnings)
        return jsonify(reply)

    def _saved_meta(entry):
        # get() reads a damaged details file as empty, so a move never fails on it.
        record = services.meta_store.get(tracking.entry_key(entry)) or {}
        return metadata.AniListEntry.from_dict(record.get("meta"))

    def _relocate(entry, dest_root: Root) -> tuple[Path, str | None]:
        """Move *entry* into *dest_root*: its new path, and any warning.

        Raises ``moves.MoveError``, with no state carried over.
        """
        if "later" in (entry.root.kind, dest_root.kind):
            _check_keeps_name(entry)
        if dest_root.kind == "later":
            meta_entry = _saved_meta(entry)
            season = meta_entry.season_label if meta_entry else None
            dest_path = moves.move_into_season(entry.path, Path(dest_root.path), season)
        else:
            dest_path = moves.move_entry_files(entry.path, Path(dest_root.path))
        # The folder has moved, so the move succeeded whatever follows.
        warning = _carry_over(tracking.entry_key(entry), tracking.entry_key(dest_path))
        if entry.root.kind == "later":
            moves.remove_empty_season_folder(entry.path.parent, Path(entry.root.path))
        return dest_path, warning

    def _check_keeps_name(entry) -> None:
        """Refuse a move that would leave behind the folder naming the show.

        A move takes only the folder itself, so one such as ``Show/Season 1``
        would arrive without the show's name.
        """
        folder, parent = entry.path, entry.path.parent
        root = Path(entry.root.path)
        if clean_title(folder.name)[0] or parent == root:
            return
        if entry.root.kind == "later" and parent.parent == root and is_season_folder(parent.name):
            return
        raise moves.MoveError(
            f"Moving “{folder.name}” out of “{parent.name}” would lose the show's name. "
            f"Rename the folder first (for example “{parent.name} {folder.name}”)."
        )

    def _carry_over(old_key: str, new_key: str) -> str | None:
        """Re-key the state of a moved entry; the warning if any was not."""
        records_failed = details_failed = False
        try:
            # First: without them, deleted episodes renumber the others.
            try:
                services.deletions.migrate_entry(old_key, new_key)
            except _STATE_ERRORS:
                records_failed = True
                app.logger.warning(
                    "Could not update the deletion records after a move.",
                    exc_info=True,
                )
            try:
                # A background refresh writes the same file.
                with services.meta_store.lock:
                    moves.migrate_entry_state(
                        meta_path=services.meta_path,
                        favorites_path=services.favorites_path,
                        flags_path=services.flags_path,
                        old_key=old_key,
                        new_key=new_key,
                    )
            except _STATE_ERRORS:
                details_failed = True
                app.logger.warning(
                    "Could not carry over details after a move.", exc_info=True
                )
            for log in (services.history_path, services.finished_path):
                try:
                    tracking.rename_in_log(log, old_key, new_key)
                except _STATE_ERRORS:
                    details_failed = True
                    app.logger.warning(
                        "Could not carry over a log after a move.", exc_info=True
                    )
        finally:
            services.invalidate()
        if records_failed and details_failed:
            return _NEITHER_MOVED
        if records_failed:
            return _RECORDS_NOT_MOVED
        return _DETAILS_NOT_MOVED if details_failed else None

    app.register_blueprint(bp)
