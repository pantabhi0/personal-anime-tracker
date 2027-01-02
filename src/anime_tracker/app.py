"""Flask application factory: service wiring, library cache, views.

Services live on ``app.extensions["tracker"]`` (a :class:`TrackerServices`)
so route modules and tests share one wiring point. The library cache
re-discovers entries at most every 2 seconds and immediately after any
mutation via :meth:`TrackerServices.invalidate`. Every API error uses
the ``{"error": "<message>"}`` shape.

Entries are addressed by ``tracking.entry_key(entry)``; routes resolve
keys strictly against cache-discovered entries — a key that is not a
discovered entry path is a 404, never a filesystem probe.
"""

from __future__ import annotations

import hashlib
import logging
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from flask import Flask, current_app, jsonify, request, send_from_directory

from anime_tracker import metadata, paths, settings as settings_mod, state, tracking
from anime_tracker import library as library_mod
from anime_tracker import trash as trash_mod
from anime_tracker.deletions import DeletionStore, active_items
from anime_tracker.folders import FolderIndex

LIBRARY_CACHE_TTL = 2.0
NAME_MODES = ("folder", "english", "romaji")

__all__ = [
    "create_app",
    "TrackerServices",
    "NAME_MODES",
    "error_response",
    "json_body",
    "require_entry",
    "entry_view",
    "needs_sorting",
    "finished_view",
    "get_services",
]

_DIGITS_RE = re.compile(r"\d+")

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_PORT_RE = re.compile(r":\d+$")


def _is_loopback_host(host: str | None) -> bool:
    """True when *host* (a Host header value) names a loopback host.

    Accepts ``127.0.0.1``, ``localhost`` and ``::1`` (the latter in the
    bracketed ``[::1]`` header form), each with an optional ``:<port>``
    suffix; comparison is case-insensitive. Missing/empty and every
    other hostname are rejected.
    """
    if not host:
        return False
    value = host.strip().lower()
    if value.startswith("["):
        end = value.find("]")
        if end < 0:
            return False
        hostname, rest = value[1:end], value[end + 1 :]
        if rest and not _PORT_RE.fullmatch(rest):
            return False
    else:
        hostname = _PORT_RE.sub("", value)
    return hostname in _LOOPBACK_HOSTS


def _is_foreign_request() -> bool:
    """True when a browser says the request came from another page.

    Browsers attach ``Origin`` and/or ``Sec-Fetch-Site`` to every
    cross-origin change request and pages cannot forge them. Requests
    with neither come from non-browser tools (scripts, curl), which a
    web page cannot use, so they stay allowed.
    """
    origin = request.headers.get("Origin")
    if origin is not None and origin.lower() != request.host_url.rstrip("/").lower():
        return True
    return request.headers.get("Sec-Fetch-Site", "same-origin") not in (
        "same-origin",
        "none",
    )


def error_response(message: str, status: int):
    return jsonify({"error": str(message)}), status


def json_body() -> dict:
    """Request JSON object; ``{}`` for missing/non-object bodies."""
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def get_services(app: Flask | None = None) -> "TrackerServices":
    resolved = app if app is not None else current_app._get_current_object()
    return resolved.extensions["tracker"]


def _default_launcher(argv: list[str]) -> list[str]:
    subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return argv


@dataclass
class TrackerServices:
    """All long-lived wiring for one app instance."""

    settings: settings_mod.Settings
    settings_path: Path
    config_dir: Path
    data_dir: Path
    covers_dir: Path
    meta_store: metadata.MetaStore
    client: metadata.AniListClient
    trash: trash_mod.LinuxTrash | trash_mod.WindowsTrash
    deletions: DeletionStore
    folders: FolderIndex
    launcher: Callable = _default_launcher
    settings_error: str | None = None

    # Held while entry files are deleted or moved, so the two never mix.
    delete_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    # Library cache (2s TTL, invalidated on any mutation).
    _cache_entries: list = field(default_factory=list, repr=False)
    _cache_at: float = 0.0
    _cache_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    # Background sync state (routes_meta owns the thread lifecycle).
    sync_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    sync_event: threading.Event = field(default_factory=threading.Event, repr=False)
    sync_done: int = 0
    sync_total: int = 0
    sync_failed: int = 0
    sync_error: str = ""
    sync_forced: bool = False  # the running sync covers every entry
    sync_rerun: bool = False  # a full refresh was asked for during a partial one
    sync_attempts: dict[str, float] = field(default_factory=dict, repr=False)

    @property
    def meta_path(self) -> Path:
        return self.data_dir / "meta.json"

    @property
    def favorites_path(self) -> Path:
        return self.data_dir / "favorites.json"

    @property
    def flags_path(self) -> Path:
        return self.data_dir / "flags.json"

    @property
    def history_path(self) -> Path:
        return self.data_dir / "history.jsonl"

    @property
    def finished_path(self) -> Path:
        return self.data_dir / "finished.jsonl"

    # -- library cache -----------------------------------------------------
    def invalidate(self) -> None:
        with self._cache_lock:
            self._cache_at = 0.0
            self._cache_entries = []

    def get_entries(self) -> list:
        now = time.monotonic()
        with self._cache_lock:
            if self._cache_at and (now - self._cache_at) < LIBRARY_CACHE_TTL:
                return list(self._cache_entries)
            entries = self._scan()
            if self._follow_renames(entries):
                entries = self._scan()  # deletion records have new keys
            self._cache_entries = entries
            self._cache_at = now
            return list(entries)

    def _scan(self) -> list:
        records: dict[str, list] = {}
        for record in self.deletions.records():
            records.setdefault(record.entry_key, []).append(record)
        # A folder emptied by deletions must keep its card.
        keep = frozenset(Path(key) for key in records)
        entries: list = []
        for root in self.settings.roots:
            try:
                found = library_mod.discover_entries(root, keep=keep)
            except OSError:
                continue
            for entry in found:
                entry.deleted = active_items(
                    records.get(tracking.entry_key(entry), []), entry.items
                )
            entries.extend(found)
        return entries

    def _follow_renames(self, entries: list) -> bool:
        """Carry over the state of folders renamed outside the app."""
        if self.delete_lock.locked():
            return False  # the app is moving a folder, and carries it over itself
        try:
            return self.folders.update(entries, self._carry_over_rename)
        except OSError:
            logging.getLogger(__name__).warning(
                "Could not save the list of show folders.", exc_info=True
            )
            return False

    def _carry_over_rename(self, old_key: str, new_key: str) -> None:
        """Re-key everything saved about a renamed show, its logs included.

        Damaged files are skipped. An ``OSError`` is raised, and repeating the
        call then finishes the job.
        """
        self.deletions.migrate_entry(old_key, new_key)
        try:
            with self.meta_store.lock:  # a background refresh writes the same file
                state.migrate_entry_key(
                    {state.META_KEY: self.meta_path}, old_key, new_key, merge=True
                )
        except (ValueError, RecursionError):
            pass  # damaged: the library shows a warning about it
        tracking.rename_favorite_and_flags(
            self.favorites_path, self.flags_path, old_key, new_key
        )
        for log in (self.history_path, self.finished_path):
            try:
                tracking.rename_in_log(log, old_key, new_key)
            except ValueError:
                pass  # not text

    def entries_by_key(self) -> dict[str, object]:
        return {tracking.entry_key(e): e for e in self.get_entries()}

    def find_entry(self, key: str):
        """Cached entry for *key*, or None (never probes the filesystem)."""
        if not isinstance(key, str) or not key:
            return None
        return self.entries_by_key().get(key)

    def version_fingerprint(self) -> str:
        parts: list[str] = []
        for root in self.settings.roots:
            parts.append(f"root:{root.path}|{root.kind}")
        for entry in self.get_entries():
            parts.append(
                f"{tracking.entry_key(entry)}|{entry.watched}|{entry.available}"
            )
        digest = hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()
        return digest[:16]

    # -- settings ----------------------------------------------------------
    def save_settings(self) -> None:
        settings_mod.save_settings(self.settings_path, self.settings)


def require_entry(services: TrackerServices, key):
    """Resolve *key* to a cached entry: ``(entry, None)`` or ``(None, response)``."""
    if not isinstance(key, str) or not key:
        return None, error_response("Missing entry key.", 400)
    entry = services.find_entry(key)
    if entry is None:
        return None, error_response("Entry not found.", 404)
    return entry, None


# ---------------------------------------------------------------------------
# View models
# ---------------------------------------------------------------------------


_FAVORITES_UNREADABLE = (
    "Your favorites could not be read, so none are shown. A damaged file is kept "
    "as favorites.json.damaged when you next add a favorite."
)
_DETAILS_UNREADABLE = (
    "The saved show details could not be read, so they will be downloaded again. "
    "Shows you pinned may need pinning again. A damaged file is kept as "
    "meta.json.damaged."
)
_FLAGS_UNREADABLE = (
    "The list of shows on hold could not be read, so none are marked. A damaged "
    "file is kept as flags.json.damaged when you next put a show on hold."
)
_READ_ERRORS = (OSError, ValueError, RecursionError)


@dataclass
class ViewState:
    """State files read once, for building any number of entry views."""

    records: dict
    finished: dict[str, dict]
    favorites: set[str]
    flags: dict[str, dict]
    warnings: list[str]


def read_view_state(services: TrackerServices) -> ViewState:
    warnings = []
    try:
        records = services.meta_store.records()
    except _READ_ERRORS:
        records = {}
        warnings.append(_DETAILS_UNREADABLE)
    try:
        favorites = tracking.load_favorites(services.favorites_path)
    except _READ_ERRORS:
        favorites = set()
        warnings.append(_FAVORITES_UNREADABLE)
    try:
        flags = tracking.load_flags(services.flags_path)
    except _READ_ERRORS:
        flags = {}
        warnings.append(_FLAGS_UNREADABLE)
    finished = tracking.finished_summary(tracking.read_finished(services.finished_path))
    return ViewState(records, finished, favorites, flags, warnings)


def _minutes_left(meta_entry, watched: int) -> int | None:
    """Minutes needed for the unwatched episodes, or None when not known."""
    if meta_entry is None or not meta_entry.duration or not meta_entry.total_episodes:
        return None
    return max(0, meta_entry.total_episodes - watched) * meta_entry.duration


def related_view(services: TrackerServices, entry) -> list[dict]:
    """Prequels and sequels of *entry*; ``key`` is None for those not in the library."""
    view_state = read_view_state(services)

    def meta_of(key):
        record = view_state.records.get(key)
        return metadata.AniListEntry.from_dict(record.get("meta")) if isinstance(record, dict) else None

    meta_entry = meta_of(tracking.entry_key(entry))
    if meta_entry is None or not meta_entry.relations:
        return []
    owned = {}
    for key, other in services.entries_by_key().items():
        other_meta = meta_of(key)
        if other_meta is not None:
            owned.setdefault(
                other_meta.anilist_id, (key, _display_title(services, other, other_meta))
            )
    out = []
    for rel in meta_entry.relations:
        titles = [rel.get("title_romaji"), rel.get("title_english")]
        if services.settings.name_mode == "english":
            titles.reverse()
        title = titles[0] or titles[1] or f"AniList {rel['anilist_id']}"
        key, title = owned.get(rel["anilist_id"], (None, title))
        out.append({"type": rel["type"], "format": rel.get("format"), "title": title, "key": key})
    return out


def _display_title(services: TrackerServices, entry, meta_entry) -> str:
    mode = services.settings.name_mode
    if meta_entry is not None:
        if mode == "english":
            return meta_entry.title_english or meta_entry.title_romaji or entry.name
        if mode == "romaji":
            return meta_entry.title_romaji or meta_entry.title_english or entry.name
    return entry.name


def needs_sorting(entry, meta_entry) -> bool:
    """True for a show directly inside a Later folder whose season is known."""
    return (
        entry.root.kind == "later"
        and entry.path.parent == Path(entry.root.path)
        and meta_entry is not None
        and meta_entry.season_label is not None
    )


def entry_view(services: TrackerServices, entry, view_state: ViewState | None = None) -> dict:
    if view_state is None:
        view_state = read_view_state(services)
    key = tracking.entry_key(entry)
    record = view_state.records.get(key)
    meta_entry = (
        metadata.AniListEntry.from_dict(record.get("meta"))
        if isinstance(record, dict)
        else None
    )
    finished = view_state.finished.get(key)
    is_finished = bool(finished and finished.get("finished"))
    cover = None
    if meta_entry is not None and metadata.cover_path(
        services.covers_dir, meta_entry.anilist_id
    ) is not None:
        cover = f"/covers/{meta_entry.anilist_id}"
    watched = entry.watched
    available = entry.available
    episodes = [
        item.episode
        for item in (*entry.items, *entry.deleted)
        if item.episode is not None
    ]
    latest_downloaded = max(episodes) if episodes else None
    numbers = entry.numbers
    next_number = min((n for n in numbers if n > watched), default=None)
    total = meta_entry.total_episodes if meta_entry else None
    flags = view_state.flags.get(key, {})
    return {
        "key": key,
        "name": entry.name,
        "root_kind": entry.root.kind,
        "root_path": entry.root.path,
        "title": _display_title(services, entry, meta_entry),
        "title_romaji": meta_entry.title_romaji if meta_entry else None,
        "title_english": meta_entry.title_english if meta_entry else None,
        "title_native": meta_entry.title_native if meta_entry else None,
        "score": meta_entry.score if meta_entry else None,
        "year": meta_entry.year if meta_entry else None,
        "season": meta_entry.season_label if meta_entry else None,
        "status": meta_entry.status if meta_entry else None,
        "description": meta_entry.description if meta_entry else None,
        "next_airing_at": meta_entry.next_airing_at if meta_entry else None,
        "next_episode": meta_entry.next_episode if meta_entry else None,
        "total": total,
        "minutes_left": _minutes_left(meta_entry, watched),
        "genres": list(meta_entry.genres) if meta_entry else [],
        "watched": watched,
        "available": available,
        "known": entry.known,
        "latest_downloaded": latest_downloaded,
        "size": sum(item.size for item in entry.items),
        "missing": library_mod.missing_episodes(entry, total),
        "hide_missing": bool(flags.get("hide_missing")),
        "on_hold": bool(flags.get("on_hold")),
        "numbers": numbers,  # episode number of each item, by item index
        "next_on_disk": next_number,
        "next_index": numbers.index(next_number) if next_number is not None else None,
        "cover": cover,
        "favorite": key in view_state.favorites,
        "needs_sorting": needs_sorting(entry, meta_entry),
        "finished": is_finished,
        "finished_at": finished.get("finished_at") if is_finished else None,
        "rewatches": int(finished.get("rewatches") or 0) if finished else 0,
    }


def finished_view(services: TrackerServices) -> list[dict]:
    """Clean finished-log view.

    Only currently-finished keys appear. ``total`` is the total recorded
    at the latest finish event (``None`` once unfinished — a stale total
    is never presented as current). Manual (folderless) entries carry
    their AniList id/title/cover from the log record.
    """
    records = tracking.read_finished(services.finished_path)
    summary = tracking.finished_summary(records)
    latest_by_key: dict[str, dict] = {}
    for rec in records:
        k = rec.get("key") or rec.get("name")
        if k:
            latest_by_key[str(k)] = rec
    out: list[dict] = []
    for key, state_entry in summary.items():
        if not state_entry.get("finished"):
            continue
        rec = latest_by_key.get(key, {})
        anilist_id = rec.get("anilist_id")
        if anilist_id is None and isinstance(key, str):
            anilist_id = metadata.anilist_id_from_url(key)
        cover = None
        if anilist_id is not None:
            try:
                aid = int(anilist_id)
            except (TypeError, ValueError):
                aid = None
            if aid is not None and metadata.cover_path(services.covers_dir, aid) is not None:
                cover = f"/covers/{aid}"
        if cover is None and rec.get("cover"):
            cover = str(rec["cover"])
        out.append(
            {
                "key": key,
                "name": state_entry.get("name"),
                "title": rec.get("title") or state_entry.get("name"),
                "finished": True,
                "finished_at": state_entry.get("finished_at"),
                "total": state_entry.get("total") if state_entry.get("finished") else None,
                "rewatches": int(state_entry.get("rewatches") or 0),
                "anilist_id": anilist_id,
                "cover": cover,
            }
        )
    out.sort(key=lambda v: v["finished_at"] or 0, reverse=True)
    return out


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------


def create_app(
    *,
    config_path: Path | None = None,
    data_dir: Path | None = None,
    client: metadata.AniListClient | None = None,
    launcher=None,
    trash=None,
) -> Flask:
    config_dir = Path(config_path).parent if config_path is not None else paths.config_dir()
    resolved_config_path = (
        Path(config_path) if config_path is not None else config_dir / "settings.json"
    )
    resolved_data_dir = Path(data_dir) if data_dir is not None else paths.data_dir()
    covers_dir = resolved_data_dir / "covers"

    # Corrupt/unreadable settings must not crash-loop startup: fall back
    # to defaults and surface the problem via the settings payload.
    settings_error: str | None = None
    try:
        loaded = settings_mod.load_settings(resolved_config_path)
    except Exception as exc:  # malformed JSON in the settings file
        loaded = settings_mod.Settings()
        settings_error = f"Could not read settings ({exc}); using defaults."

    services = TrackerServices(
        settings=loaded,
        settings_path=resolved_config_path,
        config_dir=config_dir,
        data_dir=resolved_data_dir,
        covers_dir=covers_dir,
        meta_store=metadata.MetaStore(resolved_data_dir / "meta.json", covers_dir),
        client=client if client is not None else metadata.AniListClient(),
        launcher=launcher if launcher is not None else _default_launcher,
        trash=trash if trash is not None else trash_mod.default_trash(),
        deletions=DeletionStore(resolved_data_dir / "deletions.json"),
        folders=FolderIndex(resolved_data_dir / "folders.json"),
        settings_error=settings_error,
    )

    static_dir = Path(__file__).parent / "static"
    app = Flask(__name__, static_folder=str(static_dir), static_url_path="/static")
    app.extensions["tracker"] = services

    @app.before_request
    def _require_loopback_host():
        # DNS-rebinding guard: the loopback socket alone does not stop a
        # hostile site from reaching us via the victim's browser, so any
        # non-loopback Host (incl. missing/empty) is rejected up front —
        # before routing, so every route incl. / and /covers is covered.
        if not _is_loopback_host(request.host):
            return error_response("Invalid host.", 403)
        return None

    @app.before_request
    def _require_own_page_for_changes():
        # CSRF guard: any site open in the browser can send requests to
        # the loopback port, so only the app's own page may change things.
        # Reads stay open so links to the app keep working.
        if request.method not in ("GET", "HEAD", "OPTIONS") and _is_foreign_request():
            return error_response("This request came from another page.", 403)
        return None

    @app.errorhandler(404)
    def _not_found(_exc):
        if request.path.startswith("/api/") or request.path.startswith("/covers/"):
            return error_response("Not found.", 404)
        return error_response("Not found.", 404)

    @app.errorhandler(405)
    def _method_not_allowed(_exc):
        return error_response("Method not allowed.", 405)

    @app.route("/")
    def index():
        return send_from_directory(str(static_dir), "index.html")

    @app.route("/covers/<anilist_id>")
    def cover(anilist_id: str):
        if not _DIGITS_RE.fullmatch(anilist_id or ""):
            return error_response("Invalid cover id.", 404)
        covers = services.covers_dir
        filename = f"{anilist_id}.jpg"
        # Digits-only id, resolved under the covers dir: no traversal.
        candidate = (covers / filename).resolve()
        try:
            candidate.relative_to(covers.resolve())
        except ValueError:
            return error_response("Not found.", 404)
        if not candidate.is_file():
            return error_response("Cover not found.", 404)
        return send_from_directory(str(covers), filename)

    from anime_tracker import (
        routes_actions,
        routes_delete,
        routes_library,
        routes_meta,
        routes_settings,
        routes_tracking,
    )

    for module in (
        routes_library,
        routes_tracking,
        routes_meta,
        routes_actions,
        routes_delete,
        routes_settings,
    ):
        module.register(app, services)

    return app
