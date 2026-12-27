"""Progress routes: watched/undo/fav/finish/finish-add/name-mode.

All ``N.txt`` writes go through ``tracking.set_watched`` — the sole
writer. Entry resolution is via the library cache by key only.
"""

from __future__ import annotations

import time
from datetime import datetime

from flask import Blueprint, jsonify

from anime_tracker import metadata, tracking
from anime_tracker.app import (
    NAME_MODES,
    TrackerServices,
    entry_view,
    error_response,
    json_body,
    require_entry,
)


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def register(app, services: TrackerServices) -> None:
    bp = Blueprint("tracking", __name__)

    @bp.post("/api/watched")
    def watched():
        body = json_body()
        entry, err = require_entry(services, body.get("key"))
        if err is not None:
            return err
        count = body.get("count")
        if not _is_int(count):
            return error_response("Count must be an integer.", 400)
        try:
            tracking.set_watched(entry, count, history_path=services.history_path)
        except OSError:
            # Generic message: OS errors embed absolute entry paths.
            return error_response("Could not update progress.", 500)
        services.invalidate()
        # Auto-finish under the T3 guard (status/total/on-disk agreement).
        key = tracking.entry_key(entry)
        view = entry_view(services, entry)
        auto_finished = False
        if tracking.should_auto_finish(
            status=view["status"],
            total=view["total"],
            watched=entry.watched,
            item_count=entry.known,
        ) and not view["finished"]:
            tracking.mark_finished(
                services.finished_path,
                key,
                name=entry.name,
                total=view["total"],
                watched=entry.watched,
                anilist_id=_meta_id(services, key),
                title=view["title"],
                cover=view["cover"],
            )
            auto_finished = True
        return jsonify({"watched": entry.watched, "auto_finished": auto_finished})

    @bp.post("/api/undo")
    def undo():
        body = json_body()
        entry, err = require_entry(services, body.get("key"))
        if err is not None:
            return err
        try:
            restored = tracking.undo_watched(entry, history_path=services.history_path)
        except OSError:
            return error_response("Could not undo progress.", 500)
        if restored is None:
            return error_response("Nothing to undo.", 409)
        services.invalidate()
        return jsonify({"watched": restored})

    @bp.post("/api/fav")
    def fav():
        body = json_body()
        entry, err = require_entry(services, body.get("key"))
        if err is not None:
            return err
        favorite = tracking.toggle_favorite(
            services.favorites_path, tracking.entry_key(entry)
        )
        return jsonify({"favorite": favorite})

    @bp.post("/api/flag")
    def flag():
        body = json_body()
        entry, err = require_entry(services, body.get("key"))
        if err is not None:
            return err
        name, value = body.get("name"), body.get("value")
        if name not in tracking.FLAGS or not isinstance(value, bool):
            return error_response("Unknown flag, or its value is not true or false.", 400)
        tracking.set_flag(services.flags_path, tracking.entry_key(entry), name, value)
        return jsonify({"ok": True})

    @bp.post("/api/finish")
    def finish():
        body = json_body()
        finished_flag = body.get("finished")
        if not isinstance(finished_flag, bool):
            return error_response("Finished must be true or false.", 400)
        raw_key = body.get("key")
        # Folderless (manual) entries have no library entry to resolve:
        # they can be un-finished here, but marking one finished goes
        # through /api/finish-add (which fetches metadata by id).
        if isinstance(raw_key, str) and raw_key.startswith("manual:"):
            try:
                manual_id = int(raw_key[len("manual:"):])
            except ValueError:
                return error_response("Invalid manual finished key.", 400)
            if manual_id <= 0:
                return error_response("Invalid manual finished key.", 400)
            if finished_flag:
                return error_response(
                    "Folderless finished entries are added with an AniList "
                    "URL or id, not marked finished here.",
                    400,
                )
            # Append-only log: unmarking any well-formed manual key is
            # accepted (unknown keys simply record an unfinished event).
            # Canonicalise first so int()-accepted spellings ("manual:1_23",
            # "manual:+123", "manual: 123") hit the canonical log key.
            canonical_key = tracking.manual_finished_key(manual_id)
            tracking.unmark_finished(services.finished_path, canonical_key)
            summary = tracking.finished_summary(
                tracking.read_finished(services.finished_path)
            ).get(canonical_key, {})
            return jsonify(
                {
                    "finished": False,
                    "finished_at": None,
                    "total": None,
                    "rewatches": int(summary.get("rewatches") or 0),
                }
            )
        # Ghost rows: a currently-finished log key whose folder was
        # deleted/renamed outside the app has no live entry to resolve,
        # but un-finishing it is just an append-only log event (same
        # semantics as the manual branch above). Keys that were never
        # finished in the log fall through to require_entry (-> 404).
        if not finished_flag and isinstance(raw_key, str) and raw_key:
            log_entry = tracking.finished_summary(
                tracking.read_finished(services.finished_path)
            ).get(raw_key)
            if log_entry and log_entry.get("finished"):
                tracking.unmark_finished(services.finished_path, raw_key)
                summary = tracking.finished_summary(
                    tracking.read_finished(services.finished_path)
                ).get(raw_key, {})
                return jsonify(
                    {
                        "finished": False,
                        "finished_at": None,
                        "total": None,
                        "rewatches": int(summary.get("rewatches") or 0),
                    }
                )
        entry, err = require_entry(services, raw_key)
        if err is not None:
            return err
        key = tracking.entry_key(entry)
        if finished_flag:
            view = entry_view(services, entry)
            tracking.mark_finished(
                services.finished_path,
                key,
                name=entry.name,
                total=view["total"],
                watched=entry.watched,
                anilist_id=_meta_id(services, key),
                title=view["title"],
                cover=view["cover"],
            )
        else:
            tracking.unmark_finished(services.finished_path, key)
        view = entry_view(services, entry)
        return jsonify(
            {
                "finished": view["finished"],
                "finished_at": view["finished_at"],
                "total": view["total"] if view["finished"] else None,
                "rewatches": view["rewatches"],
            }
        )

    @bp.post("/api/finish-add")
    def finish_add():
        body = json_body()
        raw = body.get("url_or_id")
        if raw is None:
            raw = body.get("url") or body.get("id")
        anilist_id = metadata.anilist_id_from_url(raw)
        if anilist_id is None:
            return error_response("Paste a valid AniList anime URL or id.", 400)
        ts = body.get("date", body.get("ts"))
        ts_value = None
        if ts is not None:
            if isinstance(ts, bool) or not isinstance(ts, (int, float)):
                # Accept an ISO date string too (YYYY-MM-DD).
                try:
                    ts_value = datetime.strptime(str(ts), "%Y-%m-%d").timestamp()
                except (TypeError, ValueError):
                    return error_response("Date must be epoch seconds or YYYY-MM-DD.", 400)
            else:
                ts_value = float(ts)
        fetched = services.client.fetch_by_id(anilist_id)
        if fetched is None:
            message = getattr(services.client, "last_error", "") or "Could not fetch that AniList entry."
            return error_response(message, 502)
        # Seed the meta cache so the finished view can show title/cover,
        # unless a record already exists for the manual key.
        manual_key = tracking.manual_finished_key(anilist_id)
        if services.meta_store.get(manual_key) is None:
            services.meta_store.put(
                manual_key,
                {
                    "pinned_id": anilist_id,
                    "meta": fetched.to_dict(),
                    "fetched_at": ts_value if ts_value is not None else time.time(),
                },
            )
            services.meta_store.ensure_cover(fetched)
        name = fetched.title_romaji or fetched.title_english or f"AniList #{anilist_id}"
        added = tracking.add_manual_finished(
            services.finished_path,
            anilist_id,
            name=name,
            total=fetched.total_episodes,
            ts=ts_value,
        )
        if not added:
            return error_response("That show is already in your finished list.", 409)
        return jsonify(
            {
                "ok": True,
                "key": manual_key,
                "anilist_id": anilist_id,
                "title": name,
                "total": fetched.total_episodes,
            }
        )

    @bp.post("/api/name-mode")
    def name_mode():
        body = json_body()
        mode = body.get("mode")
        if not isinstance(mode, str) or mode not in NAME_MODES:
            return error_response(
                f"Name mode must be one of: {', '.join(NAME_MODES)}.", 400
            )
        services.settings.name_mode = mode
        services.save_settings()
        return jsonify({"name_mode": mode})

    app.register_blueprint(bp)


def _meta_id(services: TrackerServices, key: str) -> int | None:
    record = services.meta_store.get(key)
    if not record:
        return None
    meta_dict = record.get("meta")
    if isinstance(meta_dict, dict) and meta_dict.get("anilist_id") is not None:
        try:
            return int(meta_dict["anilist_id"])
        except (TypeError, ValueError):
            return None
    return None
