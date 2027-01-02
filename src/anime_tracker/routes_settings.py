"""Settings + picker routes.

``PUT /api/settings`` edits preferences only — roots are managed via
``/api/roots``. ``kind`` from JSON is type-checked as ``str`` before
``picker.validate_new_root`` (which raises TypeError on unhashable
kinds; routes must answer 400, never 500).
"""

from __future__ import annotations

import sys
from pathlib import Path

from flask import Blueprint, jsonify, request

from anime_tracker import picker, playback
from anime_tracker.app import (
    NAME_MODES,
    TrackerServices,
    error_response,
    json_body,
)

_ALLOWED_FIELDS = {
    "player_preset",
    "player_custom_path",
    "file_manager_preset",
    "file_manager_custom_path",
    "open_browser",
    "resume_playback",
    "name_mode",
}


def _settings_payload(services: TrackerServices) -> dict:
    s = services.settings
    payload = {
        "roots": [{"path": r.path, "kind": r.kind} for r in s.roots],
        "player_preset": s.player_preset,
        "player_custom_path": s.player_custom_path,
        "file_manager_preset": s.file_manager_preset,
        "file_manager_custom_path": s.file_manager_custom_path,
        "open_browser": s.open_browser,
        "resume_playback": s.resume_playback,
        "name_mode": s.name_mode,
        "config_dir": str(services.config_dir),
        "data_dir": str(services.data_dir),
    }
    if services.settings_error:
        payload["settings_error"] = services.settings_error
    return payload


def register(app, services: TrackerServices) -> None:
    bp = Blueprint("settings", __name__)

    @bp.get("/api/settings")
    def get_settings():
        return jsonify(_settings_payload(services))

    @bp.put("/api/settings")
    def put_settings():
        body = json_body()
        # --- validate the ENTIRE payload first; mutate nothing on error ---
        unknown = set(body) - _ALLOWED_FIELDS
        if unknown:
            return error_response(
                f"Unknown setting(s): {', '.join(sorted(unknown))}.", 400
            )
        updates: dict = {}
        # Preset ids: "auto", "custom", or a known preset id. Accept any
        # platform's presets (settings files move between OSes); null resets.
        _player_ids = set(playback.PLAYER_PRESETS.get("windows", {})) | set(
            playback.PLAYER_PRESETS.get("linux", {})
        )
        _fm_ids = set(playback.FILE_MANAGER_PRESETS.get("windows", {})) | set(
            playback.FILE_MANAGER_PRESETS.get("linux", {})
        )
        for field_name, valid_ids in (
            ("player_preset", _player_ids),
            ("file_manager_preset", _fm_ids),
        ):
            if field_name in body:
                value = body[field_name]
                if value is None:
                    updates[field_name] = "auto"
                elif not isinstance(value, str):
                    return error_response(f"{field_name} must be a string.", 400)
                elif value not in ("auto", "custom") and value not in valid_ids:
                    return error_response(
                        f"Unknown {field_name} {value!r}: choose 'auto', "
                        f"'custom', or one of: {', '.join(sorted(valid_ids))}.",
                        400,
                    )
                else:
                    updates[field_name] = value
        for field_name in ("player_custom_path", "file_manager_custom_path"):
            if field_name in body:
                value = body[field_name]
                if value is not None and not isinstance(value, str):
                    return error_response(f"{field_name} must be a string or null.", 400)
                updates[field_name] = value
        for field_name in ("open_browser", "resume_playback"):
            if field_name in body:
                # Real bool only — reject coercion traps like "false"/1/0.
                if not isinstance(body[field_name], bool):
                    return error_response(f"{field_name} must be true or false.", 400)
                updates[field_name] = body[field_name]
        if "name_mode" in body:
            mode = body["name_mode"]
            if not isinstance(mode, str) or mode not in NAME_MODES:
                return error_response(
                    f"Name mode must be one of: {', '.join(NAME_MODES)}.", 400
                )
            updates["name_mode"] = mode
        # --- payload fully valid: apply + persist --------------------------
        for field_name, value in updates.items():
            setattr(services.settings, field_name, value)
        services.save_settings()
        return jsonify(_settings_payload(services))

    @bp.post("/api/roots")
    def add_root():
        body = json_body()
        raw_path = body.get("path")
        kind = body.get("kind")
        if not isinstance(raw_path, str) or not raw_path.strip():
            return error_response("Choose a folder for the library root.", 400)
        if not isinstance(kind, str):
            return error_response("Root kind must be 'completed', 'ongoing' or 'later'.", 400)
        try:
            root = picker.validate_new_root(raw_path, kind, services.settings.roots)
        except ValueError as exc:
            return error_response(str(exc), 400)
        except TypeError as exc:  # defensive: unhashable kind etc.
            return error_response(str(exc), 400)
        services.settings.roots.append(root)
        services.save_settings()
        services.invalidate()
        return jsonify(
            {
                "ok": True,
                "root": {"path": root.path, "kind": root.kind},
                "roots": [
                    {"path": r.path, "kind": r.kind} for r in services.settings.roots
                ],
            }
        )

    @bp.post("/api/roots/remove")
    def remove_root():
        body = json_body()
        raw_path = body.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            return error_response("Choose a library folder to remove.", 400)
        wanted = picker.normalize_path_str(raw_path)
        before = len(services.settings.roots)
        services.settings.roots = [
            r for r in services.settings.roots
            if picker.normalize_path_str(r.path) != wanted
        ]
        if len(services.settings.roots) == before:
            return error_response("That folder is not a registered library root.", 404)
        services.save_settings()
        services.invalidate()
        return jsonify(
            {
                "ok": True,
                "roots": [
                    {"path": r.path, "kind": r.kind} for r in services.settings.roots
                ],
            }
        )

    @bp.get("/api/picker")
    def picker_route():
        raw = request.args.get("path")
        is_windows = sys.platform == "win32"
        drives = [str(p) for p in picker.list_drives()] if is_windows else []
        if raw is None or raw == "":
            if is_windows:
                return jsonify(
                    {"current": "", "parent": None, "drives": drives, "dirs": []}
                )
            current = picker.default_start()
        else:
            current = Path(raw).expanduser()
        try:
            dirs = picker.list_child_dirs(current)
        except ValueError:
            # Generic: picker-internal messages embed the absolute path;
            # the caller already knows the path it asked for.
            return error_response("Folder does not exist or is not a folder.", 404)
        parent = current.parent
        return jsonify(
            {
                "current": str(current),
                "parent": str(parent) if parent != current else None,
                "drives": drives,
                "dirs": [{"name": d.name, "path": str(d)} for d in dirs],
            }
        )

    app.register_blueprint(bp)
