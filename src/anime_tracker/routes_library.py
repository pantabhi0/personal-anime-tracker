"""Read routes: health, version, library, show, history, stats."""

from __future__ import annotations

import time

from flask import Blueprint, jsonify, request

from anime_tracker import tracking
from anime_tracker.app import (
    TrackerServices,
    entry_view,
    error_response,
    finished_view,
    read_view_state,
    related_view,
    require_entry,
)
from anime_tracker.routes_delete import delete_refusal
from anime_tracker import __version__


def _history_view(records) -> list[dict]:
    """History records for the UI: drop the raw path-based ``key`` field."""
    return [
        {k: v for k, v in rec.items() if k != "key"} if isinstance(rec, dict) else rec
        for rec in records
    ]


def register(app, services: TrackerServices) -> None:
    bp = Blueprint("library", __name__)

    @bp.get("/api/health")
    def health():
        return jsonify({"ok": True, "version": __version__})

    @bp.get("/api/version")
    def version():
        return jsonify({"version": services.version_fingerprint()})

    @bp.get("/api/library")
    def library():
        found = services.get_entries()  # first: it may carry over state
        view_state = read_view_state(services)
        entries = [entry_view(services, e, view_state) for e in found]
        return jsonify(
            {
                "roots": [
                    {"path": r.path, "kind": r.kind} for r in services.settings.roots
                ],
                "entries": entries,
                "finished": finished_view(services),
                "warnings": view_state.warnings,
            }
        )

    @bp.get("/api/show")
    def show():
        entry, err = require_entry(services, request.args.get("key", ""))
        if err is not None:
            return err
        view = entry_view(services, entry)
        numbers = entry.numbers
        view["items"] = [
            {
                "index": i,
                "kind": item.kind,
                "label": item.label,
                "group": item.group,
                "size": item.size,
                "episode": item.episode,
                "number": numbers[i],
                "special": item.season == 0,
                "deletable": delete_refusal(entry, item) is None,
            }
            for i, item in enumerate(entry.items)
        ]
        view["related"] = related_view(services, entry)
        view["history"] = _history_view(
            tracking.read_history(services.history_path, key=view["key"], limit=10)
        )
        return jsonify(view)

    @bp.get("/api/history")
    def history():
        key = request.args.get("key") or None
        raw_limit = request.args.get("limit", "50")
        try:
            limit = int(raw_limit)
        except (TypeError, ValueError):
            return error_response("Limit must be an integer.", 400)
        limit = max(0, min(500, limit))
        return jsonify(
            {
                "entries": _history_view(
                    tracking.read_history(services.history_path, key=key, limit=limit)
                )
            }
        )

    @bp.get("/api/stats")
    def stats():
        result = tracking.compute_stats(
            tracking.read_history(services.history_path, limit=None),
            tracking.read_finished(services.finished_path),
            now=time.time(),
        )
        return jsonify(result)

    app.register_blueprint(bp)
