"""Metadata routes: search/pin/unpin/refresh/refresh-one/sync status.

Background sync runs in one daemon thread guarded by a lock+event pair
on the services object (start-or-join). ``done`` counts entries
processed, not fetched (T4 ruling) — labels must not say "fetched".
"""

from __future__ import annotations

import threading
import time

from flask import Blueprint, jsonify, request

from anime_tracker import metadata, titles, tracking
from anime_tracker.app import (
    TrackerServices,
    error_response,
    json_body,
    require_entry,
)


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _search_view(entry: metadata.AniListEntry) -> dict:
    return {
        "anilist_id": entry.anilist_id,
        "title_romaji": entry.title_romaji,
        "title_english": entry.title_english,
        "title_native": entry.title_native,
        "year": entry.year,
        "score": entry.score,
        "cover_url": entry.cover_url,
    }


def _run_sync(services: TrackerServices, force: bool) -> None:
    try:
        pairs = [(e, tracking.entry_key(e)) for e in services.get_entries()]
        with services.sync_lock:
            services.sync_total = len(pairs)
            services.sync_done = 0

        def _progress(done: int, total: int) -> None:
            with services.sync_lock:
                services.sync_done = done
                services.sync_total = total

        result = metadata.sync_all(
            services.client, services.meta_store, pairs,
            force=force, now=time.time(),
        )
        _progress(result.get("done", 0), result.get("total", len(pairs)))
    except Exception:
        # Sync must never kill the request thread or wedge the event;
        # failures leave cached meta untouched (metadata.sync_all).
        pass
    finally:
        services.sync_event.clear()


def _start_sync(services: TrackerServices, force: bool) -> bool:
    """Start the background sync unless one is already running."""
    with services.sync_lock:
        if services.sync_event.is_set():
            return False
        services.sync_event.set()
        services.sync_done = 0
        services.sync_total = 0
    thread = threading.Thread(
        target=_run_sync, args=(services, force), daemon=True, name="anime-tracker-sync"
    )
    thread.start()
    return True


def register(app, services: TrackerServices) -> None:
    bp = Blueprint("meta", __name__)

    @bp.get("/api/search")
    def search():
        q = (request.args.get("q") or "").strip()
        if len(q) < 2:
            return jsonify({"results": []})
        results = services.client.search(q)
        if not results and not services.client.last_error:
            # The dialog is prefilled with the folder name, which may have
            # lost an apostrophe.
            for variant in titles.apostrophe_variants(q):
                results = services.client.search(variant)
                if results or services.client.last_error:
                    break
        return jsonify({"results": [_search_view(r) for r in results]})

    @bp.post("/api/pin")
    def pin():
        body = json_body()
        entry, err = require_entry(services, body.get("key"))
        if err is not None:
            return err
        if body.get("url_or_id") is not None:
            anilist_id = metadata.anilist_id_from_url(body.get("url_or_id"))
            if anilist_id is None:
                return error_response("Provide a valid AniList anime URL or id.", 400)
        else:
            anilist_id = body.get("anilist_id")
            if not _is_int(anilist_id) or anilist_id <= 0:
                return error_response("AniList id must be a positive integer.", 400)
        fetched = services.client.fetch_by_id(anilist_id)
        if fetched is None:
            message = getattr(services.client, "last_error", "") or "Could not fetch that AniList entry."
            return error_response(message, 502)
        key = tracking.entry_key(entry)
        services.meta_store.set_pin(key, anilist_id, fetched)
        services.meta_store.ensure_cover(fetched)
        return jsonify({"ok": True, "key": key, "anilist_id": anilist_id})

    @bp.post("/api/unpin")
    def unpin():
        body = json_body()
        entry, err = require_entry(services, body.get("key"))
        if err is not None:
            return err
        services.meta_store.clear_pin(tracking.entry_key(entry))
        return jsonify({"ok": True})

    @bp.post("/api/refresh-one")
    def refresh_one():
        body = json_body()
        entry, err = require_entry(services, body.get("key"))
        if err is not None:
            return err
        key = tracking.entry_key(entry)
        metadata.sync_entry(
            services.client, services.meta_store, entry, key=key, force=True
        )
        return jsonify({"ok": True, "key": key})

    @bp.post("/api/refresh")
    def refresh():
        started = _start_sync(services, force=True)
        with services.sync_lock:
            total = services.sync_total
        return jsonify({"syncing": True, "started": started, "total": total})

    @bp.get("/api/sync")
    def sync_status():
        with services.sync_lock:
            return jsonify(
                {
                    "syncing": services.sync_event.is_set(),
                    "done": services.sync_done,
                    "total": services.sync_total,
                }
            )

    app.register_blueprint(bp)
