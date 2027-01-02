"""AniList metadata: client, cache/pins store, covers, matching, sync.

AniList is the only metadata provider in v1. The client is throttled
(>= 2s between calls by default) and never raises: any transport,
HTTP, or GraphQL error returns ``None``/``{}``/``[]`` and sets
``last_error``. A failed fetch therefore cannot overwrite a valid
cached record — ``MetaStore`` records are only replaced on success.

The store is keyed by an entry-key string supplied by the caller
(routes pass ``tracking.entry_key(entry)``), keeping this module free
of a tracking import. Transport, clock, sleep, and cover opener are
injectable so tests stay hermetic (no network).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable

from anime_tracker import state, titles

ANILIST_URL = "https://graphql.anilist.co"
DEFAULT_TIMEOUT = 10.0

_ANILIST_ANIME_RE = re.compile(r"anilist\.co/anime/(\d+)", re.IGNORECASE)


def anilist_id_from_url(value) -> int | None:
    """Extract an AniList anime id from a URL, bare id, or numeric string.

    Accepts ints (``21``), digit strings (``"21"``), and URLs containing
    ``anilist.co/anime/<id>``. Booleans, empty input, non-AniList URLs,
    and ids <= 0 yield ``None``.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    text = str(value or "").strip()
    if not text:
        return None
    if text.isdecimal():
        number = int(text)
        return number if number > 0 else None
    match = _ANILIST_ANIME_RE.search(text)
    if match:
        number = int(match.group(1))
        return number if number > 0 else None
    return None

MATCH_THRESHOLD = 0.62
TTL_AIRING = 6 * 3600
TTL_FINISHED = 30 * 24 * 3600
TTL_FAILURE = 3600  # wait before an automatic refresh tries an entry again

_RATE_LIMIT_WAIT = 60.0  # seconds, when AniList does not say how long
_MAX_RATE_LIMIT_WAIT = 90.0
_GIVE_UP_AFTER = 3  # entries in a row that could not reach AniList

_RELATION_TYPES = ("PREQUEL", "SEQUEL")
_SEASONS = ("WINTER", "SPRING", "SUMMER", "FALL")

_BULK_PAGE_SIZE = 50
_SEARCH_PER_PAGE = 10

_MEDIA_FIELDS = """
      id
      title { romaji english native }
      synonyms
      averageScore
      season
      seasonYear
      startDate { year }
      status
      episodes
      genres
      description(asHtml: false)
      coverImage { extraLarge large }
      format
      nextAiringEpisode { episode airingAt }
      duration
      relations {
        edges {
          relationType(version: 2)
          node { id type format title { romaji english } }
        }
      }
"""

BY_ID_QUERY = f"query ($id: Int) {{ Media(id: $id, type: ANIME) {{{_MEDIA_FIELDS}}} }}"
# Each chunk is disjoint and <= 50 ids, so page 1 is the only page.
BULK_QUERY = f"""query ($ids: [Int]) {{
  Page(page: 1, perPage: 50) {{
    media(id_in: $ids, type: ANIME) {{{_MEDIA_FIELDS}}}
  }}
}}"""
SEARCH_QUERY = f"""query ($search: String, $perPage: Int) {{
  Page(page: 1, perPage: $perPage) {{
    media(search: $search, type: ANIME, sort: SEARCH_MATCH) {{{_MEDIA_FIELDS}}}
  }}
}}"""


# ---------------------------------------------------------------------------
# Safe coercions (one malformed node degrades to None/skipped, never raises)
# ---------------------------------------------------------------------------


def _safe_int(value) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _safe_float(value) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _safe_str_list(value) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [str(v) for v in value if v]


def _as_dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _error_message(errors, fallback: str = "AniList error") -> str:
    if isinstance(errors, (list, tuple)) and errors:
        first = errors[0]
        if isinstance(first, dict) and first.get("message"):
            return str(first["message"])
        if isinstance(first, str) and first:
            return first
    return fallback


def _page_media(data) -> list:
    media = _as_dict(_as_dict(data).get("Page")).get("media")
    return media if isinstance(media, list) else []


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class AniListEntry:
    anilist_id: int
    title_romaji: str | None = None
    title_english: str | None = None
    title_native: str | None = None
    synonyms: list[str] = field(default_factory=list)
    score: float | None = None
    year: int | None = None
    status: str | None = None
    total_episodes: int | None = None
    next_airing_at: int | None = None
    next_episode: int | None = None
    genres: list[str] = field(default_factory=list)
    description: str | None = None
    cover_url: str | None = None
    format: str | None = None
    duration: int | None = None  # minutes per episode
    relations: list[dict] = field(default_factory=list)  # prequels and sequels
    season: str | None = None  # of the first airing, as AniList names it

    @property
    def season_label(self) -> str | None:
        """``"Fall 2024"``, or None unless both season and year are known."""
        if self.season is None or self.year is None:
            return None
        return f"{self.season.title()} {self.year}"

    def to_dict(self) -> dict:
        return {
            "anilist_id": self.anilist_id,
            "title_romaji": self.title_romaji,
            "title_english": self.title_english,
            "title_native": self.title_native,
            "synonyms": list(self.synonyms),
            "score": self.score,
            "year": self.year,
            "status": self.status,
            "total_episodes": self.total_episodes,
            "next_airing_at": self.next_airing_at,
            "next_episode": self.next_episode,
            "genres": list(self.genres),
            "description": self.description,
            "cover_url": self.cover_url,
            "format": self.format,
            "duration": self.duration,
            "relations": [dict(r) for r in self.relations],
            "season": self.season,
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> "AniListEntry | None":
        if not isinstance(data, dict) or data.get("anilist_id") is None:
            return None
        anilist_id = _safe_int(data.get("anilist_id"))
        if anilist_id is None:
            return None
        return cls(
            anilist_id=anilist_id,
            title_romaji=data.get("title_romaji"),
            title_english=data.get("title_english"),
            title_native=data.get("title_native"),
            synonyms=_safe_str_list(data.get("synonyms")),
            score=_safe_float(data.get("score")),
            year=_safe_int(data.get("year")),
            status=data.get("status"),
            total_episodes=_safe_int(data.get("total_episodes")),
            next_airing_at=_safe_int(data.get("next_airing_at")),
            next_episode=_safe_int(data.get("next_episode")),
            genres=_safe_str_list(data.get("genres")),
            description=data.get("description"),
            cover_url=data.get("cover_url"),
            format=data.get("format"),
            duration=_safe_int(data.get("duration")),
            relations=_safe_relations(data.get("relations")),
            season=_safe_season(data.get("season")),
        )


def _safe_season(value) -> str | None:
    return value if value in _SEASONS else None


def _safe_relations(value) -> list[dict]:
    if not isinstance(value, list):
        return []
    return [
        r for r in value
        if isinstance(r, dict)
        and r.get("type") in _RELATION_TYPES
        and _safe_int(r.get("anilist_id")) is not None
    ]


def _relations_from_media(media: dict) -> list[dict]:
    """Prequels, then sequels. Spin-offs, summaries and manga are left out."""
    edges = _as_dict(media.get("relations")).get("edges")
    out = []
    for edge in edges if isinstance(edges, list) else []:
        node = _as_dict(_as_dict(edge).get("node"))
        anilist_id = _safe_int(node.get("id"))
        kind = _as_dict(edge).get("relationType")
        if node.get("type") != "ANIME" or anilist_id is None or kind not in _RELATION_TYPES:
            continue
        title = _as_dict(node.get("title"))
        out.append(
            {
                "type": kind,
                "anilist_id": anilist_id,
                "title_romaji": title.get("romaji"),
                "title_english": title.get("english"),
                "format": node.get("format"),
            }
        )
    return sorted(out, key=lambda r: _RELATION_TYPES.index(r["type"]))


def _entry_from_media(media) -> AniListEntry | None:
    """Normalize one AniList Media node defensively (malformed -> None)."""
    if not isinstance(media, dict):
        return None
    anilist_id = _safe_int(media.get("id"))
    if anilist_id is None:
        return None
    title = _as_dict(media.get("title"))
    cover = _as_dict(media.get("coverImage"))
    next_airing = _as_dict(media.get("nextAiringEpisode"))
    year = _safe_int(media.get("seasonYear"))
    if year is None:
        year = _safe_int(_as_dict(media.get("startDate")).get("year"))
    return AniListEntry(
        anilist_id=anilist_id,
        title_romaji=title.get("romaji"),
        title_english=title.get("english"),
        title_native=title.get("native"),
        synonyms=_safe_str_list(media.get("synonyms")),
        score=_safe_float(media.get("averageScore")),
        year=year,
        status=media.get("status"),
        total_episodes=_safe_int(media.get("episodes")),
        next_airing_at=_safe_int(next_airing.get("airingAt")),
        next_episode=_safe_int(next_airing.get("episode")),
        genres=_safe_str_list(media.get("genres")),
        description=media.get("description"),
        cover_url=cover.get("extraLarge") or cover.get("large"),
        format=media.get("format"),
        duration=_safe_int(media.get("duration")),
        relations=_relations_from_media(media),
        season=_safe_season(media.get("season")),
    )


# ---------------------------------------------------------------------------
# Transport / client
# ---------------------------------------------------------------------------


def _retry_after(headers) -> float:
    """Seconds to wait after HTTP 429, from its ``Retry-After`` header."""
    seconds = _safe_int(headers.get("Retry-After")) if headers is not None else None
    if seconds is None or seconds <= 0:
        return _RATE_LIMIT_WAIT
    return min(float(seconds), _MAX_RATE_LIMIT_WAIT)


def _default_transport(url: str, payload: dict, timeout: float) -> dict:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "anime-tracker/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


class AniListClient:
    """Throttled AniList GraphQL client. Never raises; see ``last_error``."""

    def __init__(
        self,
        min_interval: float = 2.0,  # AniList allows 30 requests a minute
        transport: Callable[[str, dict, float], dict] | None = None,
        *,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], None] | None = None,
        url: str = ANILIST_URL,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.min_interval = float(min_interval)
        self._transport = transport or _default_transport
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._url = url
        self._timeout = float(timeout)
        self.last_error = ""
        self.outage = False  # last call failed for reasons other than its id
        self.retry_after = 0.0  # seconds to wait if the last call was rate limited
        self._last_call_at: float | None = None
        self._lock = threading.Lock()

    # -- throttle ---------------------------------------------------------
    def _throttle(self) -> None:
        with self._lock:
            now = self._clock()
            if self._last_call_at is not None:
                wait = self.min_interval - (now - self._last_call_at)
                if wait > 0:
                    self._sleep(wait)
                    now = self._clock()
            self._last_call_at = now

    def wait(self, seconds: float) -> None:
        self._sleep(seconds)

    # -- raw call ---------------------------------------------------------
    def _call(self, query: str, variables: dict) -> dict | None:
        """Return the GraphQL ``data`` dict, or None (setting last_error)."""
        self._throttle()
        self.outage = False
        self.retry_after = 0.0
        payload = {"query": query, "variables": variables}
        try:
            result = self._transport(self._url, payload, self._timeout)
        except urllib.error.HTTPError as exc:
            message = ""
            try:
                raw = exc.read()
                parsed = json.loads(raw.decode("utf-8", "replace")) if raw else {}
                message = _error_message(_as_dict(parsed).get("errors"), "")
            except Exception:
                message = ""
            code = getattr(exc, "code", None)
            self.outage = code != 404
            if code == 429:
                self.retry_after = _retry_after(exc.headers)
            self.last_error = message or (f"AniList HTTP {code}" if code is not None else "AniList HTTP error")
            return None
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            self.outage = True
            self.last_error = "Could not reach AniList."
            return None
        except Exception as exc:  # bad JSON, fake-transport errors
            self.outage = True
            self.last_error = str(exc) or exc.__class__.__name__
            return None
        if not isinstance(result, dict):
            self.last_error = "AniList error"
            return None
        data = result.get("data")
        if data is None:
            self.last_error = _error_message(result.get("errors"))
            return None
        self.last_error = ""
        return data if isinstance(data, dict) else {}

    # -- public API -------------------------------------------------------
    def fetch_by_id(self, anilist_id: int) -> AniListEntry | None:
        mid = _safe_int(anilist_id)
        if mid is None:
            self.last_error = "invalid AniList id"
            return None
        data = self._call(BY_ID_QUERY, {"id": mid})
        if data is None:
            return None
        return _entry_from_media(data.get("Media"))

    def fetch_bulk(self, ids: list[int]) -> dict[int, AniListEntry]:
        out: dict[int, AniListEntry] = {}
        unique = []
        seen: set[int] = set()
        for raw in ids or []:
            mid = _safe_int(raw)
            if mid is None or mid in seen:
                continue
            seen.add(mid)
            unique.append(mid)
        for start in range(0, len(unique), _BULK_PAGE_SIZE):
            chunk = unique[start:start + _BULK_PAGE_SIZE]
            # Disjoint <=50-id chunk: page 1 holds the whole filtered result.
            data = self._call(BULK_QUERY, {"ids": chunk, "page": 1})
            if data is None:
                continue
            for node in _page_media(data):
                entry = _entry_from_media(node)
                if entry is not None:
                    out[entry.anilist_id] = entry
        return out

    def search(self, query: str) -> list[AniListEntry]:
        data = self._call(SEARCH_QUERY, {"search": query, "perPage": _SEARCH_PER_PAGE})
        if data is None:
            return []
        results = []
        for node in _page_media(data):
            entry = _entry_from_media(node)
            if entry is not None:
                results.append(entry)
        return results


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------


def _candidate_titles(candidate: AniListEntry) -> list[str]:
    titles_list = [
        candidate.title_romaji,
        candidate.title_english,
        candidate.title_native,
        *(candidate.synonyms or []),
    ]
    return [t for t in titles_list if t]


def _title_score(query_norm: str, candidate_norm: str) -> float:
    if not query_norm or not candidate_norm:
        return 0.0
    # Pure ratio, no startswith floor: "Bleach" must not accept
    # "Bleach: Thousand-Year Blood War" merely for sharing a prefix.
    return SequenceMatcher(None, query_norm, candidate_norm).ratio()


def _candidate_season(candidate: AniListEntry) -> int | None:
    for title in (candidate.title_romaji, candidate.title_english, candidate.title_native):
        season = titles.season_of_title(title)
        if season is not None:
            return season
    return None


def _entry_season(entry) -> int | None:
    """Folder-entry season; trailing roman/digit fallback covers names
    like ``Mushoku Tensei II`` that clean_title keeps intact."""
    folder_name = getattr(entry, "name", None) or Path(entry.path).name
    _cleaned, season = titles.clean_title(folder_name)
    if season is not None:
        return season
    return titles.season_of_title(folder_name)


def pick_best_match(entry, candidates: list[AniListEntry]) -> AniListEntry | None:
    """Best candidate for *entry* at/above ``MATCH_THRESHOLD``, else None.

    Scores normalized candidate titles against ``title_candidates(entry)``.
    Season agreement is heavily weighted: a known season mismatch is
    penalized so a season-less first-season entry cannot beat the exact
    season entry, and a lone wrong-season candidate stays unmatched.
    On equal scores, a candidate's own title beats a synonym.
    """
    if not candidates:
        return None
    entry_season = _entry_season(entry)
    queries = titles.title_candidates(entry)
    query_norms = [titles.normalize_title(q) for q in queries]
    query_norms = [q for q in query_norms if q]
    if not query_norms:
        return None

    best: AniListEntry | None = None
    best_score = 0.0
    best_is_synonym = False
    for candidate in candidates:
        score = 0.0
        is_synonym = False
        best_pair: tuple[str, str] | None = None  # (query_norm, cand_norm)
        for cand_title in _candidate_titles(candidate):
            cand_norm = titles.normalize_title(cand_title)
            if not cand_norm:
                continue
            for query_norm in query_norms:
                pair_score = _title_score(query_norm, cand_norm)
                if pair_score > score:
                    score = pair_score
                    best_pair = (query_norm, cand_norm)
                    is_synonym = cand_title not in (
                        candidate.title_romaji, candidate.title_english, candidate.title_native
                    )
        if score == 0.0 or best_pair is None:
            continue
        cand_season = _candidate_season(candidate)
        if entry_season is not None and cand_season is not None:
            if cand_season == entry_season:
                score += 0.15
            else:
                score *= 0.5
        elif entry_season is not None and cand_season is None:
            # Entry wants a later season; this candidate looks like season 1.
            score *= 0.5 if entry_season > 1 else 1.0
        elif entry_season is None and cand_season is not None and cand_season > 1:
            # Season-less folder must not accept a distinctly later-season
            # title (e.g. folder "Show" vs candidate "Show II").
            score *= 0.5
        # A candidate title much longer than every query is a different
        # (subtitled/sequel) work sharing a prefix, e.g. folder "Bleach"
        # vs "Bleach Thousand-Year Blood War", "Naruto" vs
        # "Naruto Shippuden": heavily penalize unless a season agreement
        # above already explained the extra length.
        if not (entry_season is not None and cand_season == entry_season):
            query_norm, cand_norm = best_pair
            # Length ratio vs the *best-scoring* query (which may be a
            # season-suffixed variant); >1.5x means extra words beyond a
            # modest season suffix.
            if len(query_norm) and len(cand_norm) / len(query_norm) > 1.5:
                score *= 0.5
        if score > best_score or (score == best_score and best_is_synonym and not is_synonym):
            best = candidate
            best_score = score
            best_is_synonym = is_synonym
    if best is None or best_score < MATCH_THRESHOLD:
        return None
    return best


# ---------------------------------------------------------------------------
# Covers
# ---------------------------------------------------------------------------


def cover_path(covers_dir: Path, anilist_id: int | None) -> Path | None:
    """Existing local cover for *anilist_id*, else None."""
    if anilist_id is None:
        return None
    try:
        path = Path(covers_dir) / f"{int(anilist_id)}.jpg"
    except (TypeError, ValueError):
        return None
    try:
        if path.is_file() and path.stat().st_size > 0:
            return path
    except OSError:
        return None
    return None


def _is_anilist_cover_url(url) -> bool:
    """True for an https address on ``anilist.co`` or one of its subdomains.

    Covers currently come from ``s4.anilist.co``; accepting its siblings
    keeps them working if AniList moves to another numbered server.
    """
    if not isinstance(url, str):
        return False
    try:
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return False
    return parts.scheme == "https" and (
        host == "anilist.co" or host.endswith(".anilist.co")
    )


class _CoverRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse redirects that lead away from AniList."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _is_anilist_cover_url(newurl):
            raise urllib.error.HTTPError(
                newurl, code, "Cover redirected away from AniList", headers, fp
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_cover_opener = urllib.request.build_opener(_CoverRedirectHandler)


def _default_opener(url: str, timeout: float = 10.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "anime-tracker/1.0"})
    with _cover_opener.open(req, timeout=timeout) as resp:
        return resp.read(4 * 1024 * 1024 + 1)


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------


class MetaStore:
    """JSON cache keyed by entry-key string.

    Record shape: ``{"pinned_id": int|None, "meta": dict|None,
    "fetched_at": float}``. Writes go through
    ``state.atomic_write_json``; failures during sync never mutate it.
    """

    def __init__(
        self,
        path: Path,
        covers_dir: Path,
        *,
        opener: Callable[..., bytes] | None = None,
    ) -> None:
        self.path = Path(path)
        self.covers_dir = Path(covers_dir)
        self._opener = opener or _default_opener
        self.lock = threading.Lock()

    # -- raw record access ------------------------------------------------
    def _load(self) -> dict:
        try:
            data = state.read_json(self.path, {})
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}

    def _load_for_update(self) -> dict:
        """Like ``_load``, but never lets a write replace an unread file.

        A damaged file is set aside; an unreadable one raises ``OSError``.
        """
        try:
            data = state.read_json(self.path, {})
        except (ValueError, RecursionError):
            data = None
        if isinstance(data, dict):
            return data
        state.set_aside(self.path)
        return {}

    def records(self) -> dict:
        """All records in one read. Raises when the file cannot be read."""
        with self.lock:
            data = state.read_json(self.path, {})
        if not isinstance(data, dict):
            raise ValueError("not a JSON object")
        return data

    def _save(self, data: dict) -> None:
        state.atomic_write_json(self.path, data)

    def get(self, key: str) -> dict | None:
        with self.lock:
            record = self._load().get(str(key))
        return record if isinstance(record, dict) else None

    def put(self, key: str, record: dict) -> None:
        with self.lock:
            data = self._load_for_update()
            data[str(key)] = record
            self._save(data)

    def put_fetched(self, key: str, entry: AniListEntry, now: float, pinned_id: int | None) -> bool:
        """Store *entry*, unless the pin changed while it was being fetched."""
        with self.lock:
            data = self._load_for_update()
            record = data.get(str(key))
            current = _safe_int(record.get("pinned_id")) if isinstance(record, dict) else None
            if current != pinned_id:
                return False
            data[str(key)] = {
                "pinned_id": pinned_id,
                "meta": entry.to_dict(),
                "fetched_at": float(now),
            }
            self._save(data)
            return True

    # -- pins -------------------------------------------------------------
    def pinned_id(self, key: str) -> int | None:
        record = self.get(key)
        if not record:
            return None
        # A corrupt (non-numeric) stored pin degrades to "unpinned".
        return _safe_int(record.get("pinned_id"))

    def set_pin(self, key: str, anilist_id: int, entry: AniListEntry, *, now: float | None = None) -> None:
        with self.lock:
            data = self._load_for_update()
            data[str(key)] = {
                "pinned_id": int(anilist_id),
                "meta": entry.to_dict() if entry is not None else None,
                "fetched_at": float(now if now is not None else time.time()),
            }
            self._save(data)

    def clear_pin(self, key: str) -> None:
        record = self.get(key)
        if record is None:
            return
        record = dict(record)
        record["pinned_id"] = None
        self.put(key, record)

    # -- freshness --------------------------------------------------------
    def is_fresh(self, record: dict | None, now: float | None = None) -> bool:
        """Air-ing 6h / finished 30d; missing genres or cover → stale."""
        if not isinstance(record, dict):
            return False
        meta = AniListEntry.from_dict(record.get("meta"))
        if meta is None:
            return False
        if "relations" not in record["meta"]:
            return False  # saved before relations and duration were fetched
        if "season" not in record["meta"]:
            return False  # saved before the season was fetched
        if not meta.genres or not meta.cover_url:
            return False
        if cover_path(self.covers_dir, meta.anilist_id) is None:
            return False
        if now is None:
            now = time.time()
        try:
            age = float(now) - float(record.get("fetched_at") or 0)
        except (TypeError, ValueError):
            return False
        if meta.status in ("RELEASING", "NOT_YET_RELEASED"):
            return age < TTL_AIRING
        return age < TTL_FINISHED

    # -- covers -----------------------------------------------------------
    def ensure_cover(self, entry_meta: AniListEntry) -> bool:
        """Download ``cover_url`` to ``covers_dir/<id>.jpg`` (temp+rename).

        No-op (True) when a non-empty cover already exists. False on any
        failure, when there is nothing to download, or when the address
        is not AniList's.
        """
        if entry_meta is None or not getattr(entry_meta, "cover_url", None):
            return False
        existing = cover_path(self.covers_dir, entry_meta.anilist_id)
        if existing is not None:
            return True
        if not _is_anilist_cover_url(entry_meta.cover_url):
            return False
        try:
            data = self._opener(entry_meta.cover_url, timeout=10.0)
        except TypeError:
            # Injected openers may accept only the URL.
            try:
                data = self._opener(entry_meta.cover_url)  # type: ignore[call-arg]
            except Exception:
                return False
        except Exception:
            return False
        if not data or len(data) > 4 * 1024 * 1024:
            return False
        if isinstance(data, str):
            data = data.encode("utf-8")
        tmp_name = None
        try:
            self.covers_dir.mkdir(parents=True, exist_ok=True)
            dest = self.covers_dir / f"{int(entry_meta.anilist_id)}.jpg"
            fd, tmp_name = tempfile.mkstemp(
                dir=str(self.covers_dir), prefix=f".{dest.name}.", suffix=".tmp"
            )
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.replace(tmp_name, dest)
        except OSError:
            if tmp_name is not None:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
            return False
        return True


# ---------------------------------------------------------------------------
# Sync
# ---------------------------------------------------------------------------


def _cached_entry(store: MetaStore, key: str) -> AniListEntry | None:
    record = store.get(key)
    if not record:
        return None
    return AniListEntry.from_dict(record.get("meta"))


def _match_restoring_apostrophes(client: AniListClient, entry) -> AniListEntry | None:
    """Retry an unmatched entry with lost apostrophes put back in its name."""
    folder_name = getattr(entry, "name", None) or Path(entry.path).name
    name = titles.clean_title(folder_name)[0]
    entry_season = _entry_season(entry)
    candidates: list[AniListEntry] = []
    for query in titles.apostrophe_variants(name):
        results = client.search(query)
        if client.last_error:
            break
        # Only titles that actually restore a word count, so "Girlfriends"
        # cannot fuzzy-match "Girlfriend".
        candidates.extend(
            r for r in results
            if any(titles.restores_apostrophe(t, name) for t in _candidate_titles(r))
        )
        picked = pick_best_match(entry, candidates)
        if picked is not None and (entry_season is None or _candidate_season(picked) == entry_season):
            return picked
    return pick_best_match(entry, candidates)


def sync_entry(
    client: AniListClient,
    store: MetaStore,
    entry,
    *,
    key: str,
    force: bool = False,
    now: float | None = None,
    errors: list[str] | None = None,
) -> AniListEntry | None:
    """Refresh one entry's metadata.

    Pinned → fetch by id (never fuzzy fallback). Unpinned → search the
    title candidates and pick the best match, then retry with lost
    apostrophes restored if nothing matched. On success the record is
    stored and the cover ensured. On failure the existing cached meta
    (if any) is returned, the store is left untouched, and the reason is
    appended to *errors*. Finding no match is not a failure.
    """
    if now is None:
        now = time.time()
    record = store.get(key)
    if not force and store.is_fresh(record, now):
        return AniListEntry.from_dict(record.get("meta")) if record else None

    pinned = store.pinned_id(key)
    fetched: AniListEntry | None = None
    error = ""
    if pinned is not None:
        fetched = client.fetch_by_id(pinned)
        error = client.last_error
    else:
        seen_queries: set[str] = set()
        candidates: list[AniListEntry] = []
        for query in titles.title_candidates(entry):
            norm = titles.normalize_title(query)
            if norm in seen_queries:
                continue
            seen_queries.add(norm)
            results = client.search(query)
            error = client.last_error or error
            if getattr(client, "retry_after", 0):
                break  # sync_all waits, then tries this entry again
            if results:
                candidates.extend(results)
                picked = pick_best_match(entry, candidates)
                if picked is not None:
                    # Don't lock in an early prefix hit while the entry
                    # wants a specific season the pick doesn't show:
                    # later season-variant queries may surface it.
                    entry_season = _entry_season(entry)
                    if entry_season is not None and _candidate_season(picked) != entry_season:
                        continue
                    fetched = picked
                    break
        if fetched is None and candidates:
            fetched = pick_best_match(entry, candidates)
        if fetched is None and not error:
            fetched = _match_restoring_apostrophes(client, entry)
            error = client.last_error

    if fetched is None:
        if error and errors is not None:
            errors.append(error)
        return _cached_entry(store, key)

    if not store.put_fetched(key, fetched, now, pinned):
        return _cached_entry(store, key)  # pinned by the user meanwhile
    store.ensure_cover(fetched)
    return fetched


def _wait_out_rate_limit(client) -> bool:
    """Sleep if the last call was rate limited; True when it is worth a retry."""
    seconds = getattr(client, "retry_after", 0)
    if not seconds:
        return False
    client.wait(seconds)
    return True


def sync_all(
    client: AniListClient,
    store: MetaStore,
    entries_with_keys,
    *,
    force: bool = False,
    now: float | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> dict:
    """Bulk-refresh known ids, sync the rest individually.

    ``entries_with_keys`` is an iterable of ``(entry, key)`` pairs.
    Returns ``{"done", "total", "failed", "error"}``: ``done`` counts entries
    processed, ``error`` is the last failure's message. Runs synchronously in
    the calling thread; a failed bulk fetch degrades to per-entry
    ``sync_entry`` (which itself never overwrites on failure). Rate limits
    are waited out, and after a few entries in a row that could not reach
    AniList the rest are not tried.
    """
    if now is None:
        now = time.time()
    pairs = list(entries_with_keys or [])
    total = len(pairs)

    known_ids: list[int] = []
    for _entry, key in pairs:
        record = store.get(key)
        if force or not store.is_fresh(record, now):
            mid = store.pinned_id(key)
            if mid is None and record and isinstance(record.get("meta"), dict):
                mid = record["meta"].get("anilist_id")
            if mid is not None:
                try:
                    known_ids.append(int(mid))
                except (TypeError, ValueError):
                    pass

    bulk: dict[int, AniListEntry] = {}
    if known_ids:
        try:
            bulk = client.fetch_bulk(known_ids)
            if _wait_out_rate_limit(client):
                bulk.update(client.fetch_bulk([i for i in known_ids if i not in bulk]))
        except Exception:
            bulk = {}

    failed = 0
    error = ""
    outages = 0
    for done, (entry, key) in enumerate(pairs):
        if on_progress is not None:
            on_progress(done, total)
        record = store.get(key)
        if not force and store.is_fresh(record, now):
            continue
        pinned = store.pinned_id(key)
        mid = pinned
        if mid is None and record and isinstance(record.get("meta"), dict):
            mid = _safe_int(record["meta"].get("anilist_id"))
        fresh = bulk.get(mid) if mid is not None else None
        if fresh is not None:
            if store.put_fetched(key, fresh, now, pinned):
                store.ensure_cover(fresh)
            continue
        if outages >= _GIVE_UP_AFTER:
            failed += 1
            continue
        # Unknown id, or bulk missed it: individual sync (pinned entries
        # retry by id; never overwrites cached data on failure).
        errors: list[str] = []
        sync_entry(client, store, entry, key=key, force=True, now=now, errors=errors)
        if errors and _wait_out_rate_limit(client):
            errors.clear()
            sync_entry(client, store, entry, key=key, force=True, now=now, errors=errors)
        if errors:
            failed += 1
            error = errors[-1]
            outages = outages + 1 if getattr(client, "outage", False) else 0
        else:
            outages = 0
    return {"done": total, "total": total, "failed": failed, "error": error}
