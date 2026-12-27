"""Metadata routes: search/pin/unpin/refresh/refresh-one/sync status.

Background sync runs in one daemon thread guarded by a lock+event pair
on the services object (start-or-join). ``done`` counts entries
processed, not fetched (T4 ruling) — labels must not say "fetched".
"""

from __future__ import annotations

import logging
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


def _pairs(services: TrackerServices, force: bool) -> list:
    """Entries to refresh, as ``(entry, key)``: all of them, or those due.

    Due means out of date and not already tried within the last hour, so an
    unmatched folder or an outage does not cause a request on every page load.
    """
    pairs = [(e, tracking.entry_key(e)) for e in services.get_entries()]
    if force:
        return pairs
    try:
        records = services.meta_store.records()
    except (ValueError, RecursionError):
        records = {}  # damaged: set aside by the first write
    now = time.time()
    return [
        (entry, key)
        for entry, key in pairs
        if now - services.sync_attempts.get(key, 0.0) >= metadata.TTL_FAILURE
        and not services.meta_store.is_fresh(records.get(key), now)
    ]


def _run_sync(services: TrackerServices, pairs: list | None) -> None:
    def _progress(done: int, total: int) -> None:
        with services.sync_lock:
            services.sync_done = done
            services.sync_total = total

    while True:
        try:
            if pairs is None:
                pairs = _pairs(services, True)
            now = time.time()
            services.sync_attempts.update((key, now) for _entry, key in pairs)
            _progress(0, len(pairs))
            # The pairs are already the ones to refresh.
            result = metadata.sync_all(
                services.client, services.meta_store, pairs,
                force=True, now=now, on_progress=_progress,
            )
        except Exception:
            # Sync must never kill the request thread or wedge the event;
            # failures leave cached meta untouched (metadata.sync_all).
            logging.getLogger(__name__).warning("Refresh failed.", exc_info=True)
            result = {
                "done": 0, "total": len(pairs or []), "failed": len(pairs or [1]),
                "error": "Something went wrong while saving them.",
            }
        with services.sync_lock:
            services.sync_done = result["done"]
            services.sync_total = result["total"]
            services.sync_failed = result["failed"]
            services.sync_error = result["error"]
            if not services.sync_rerun:
                services.sync_event.clear()
                return
            services.sync_rerun = False
            services.sync_forced = True
        pairs = None


def _start_sync(services: TrackerServices, force: bool) -> bool:
    """Start the background sync unless one is running or nothing is due."""
    pairs = _pairs(services, force)
    if not pairs and not force:
        return False
    with services.sync_lock:
        if services.sync_event.is_set():
            if force and not services.sync_forced:
                services.sync_rerun = True
            return False
        services.sync_event.set()
        services.sync_forced = force
        services.sync_done = 0
        services.sync_total = len(pairs)
        services.sync_failed = 0
        services.sync_error = ""
    thread = threading.Thread(
        target=_run_sync, args=(services, pairs), daemon=True, name="anime-tracker-sync"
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
        errors: list[str] = []
        found = metadata.sync_entry(
            services.client, services.meta_store, entry, key=key, force=True,
            errors=errors,
        )
        if errors:
            return error_response(f"Details not refreshed: {errors[-1]}", 502)
        return jsonify({"ok": True, "key": key, "matched": found is not None})

    @bp.post("/api/refresh")
    def refresh():
        """Refresh every entry, or with ``stale_only`` those out of date."""
        force = json_body().get("stale_only") is not True
        started = _start_sync(services, force=force)
        with services.sync_lock:
            return jsonify(
                {
                    "syncing": started or services.sync_event.is_set(),
                    "started": started,
                    "total": services.sync_total,
                }
            )

    @bp.get("/api/sync")
    def sync_status():
        with services.sync_lock:
            return jsonify(
                {
                    "syncing": services.sync_event.is_set(),
                    "done": services.sync_done,
                    "total": services.sync_total,
                    "failed": services.sync_failed,
                    "error": services.sync_error,
                }
            )

    app.register_blueprint(bp)
