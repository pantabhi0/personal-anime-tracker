"""Hermetic tests for titles + AniList metadata (no network)."""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from anime_tracker import metadata, titles
from anime_tracker.library import Entry
from anime_tracker.settings import Root

COVER_URL = "https://s4.anilist.co/file/anilistcdn/media/anime/cover/large/21.jpg"


def make_entry(name: str, parent: str = "Completed") -> Entry:
    root = Root(path="/library", kind="completed")
    return Entry(path=Path("/library") / parent / name, root=root, name=name)


def media_dict(mid=21, romaji="One Piece", english="One Piece", native="ONE PIECE",
               synonyms=("OP",), score=87, year=1999, status="RELEASING",
               episodes=1100, next_airing_at=1700000000, genres=("Action", "Adventure"),
               description="Pirates.", cover_url=COVER_URL,
               fmt="TV", include_next=True):
    d = {
        "id": mid,
        "title": {"romaji": romaji, "english": english, "native": native},
        "synonyms": list(synonyms),
        "averageScore": score,
        "seasonYear": year,
        "startDate": {"year": year},
        "status": status,
        "episodes": episodes,
        "genres": list(genres),
        "description": description,
        "coverImage": {"extraLarge": cover_url, "large": cover_url},
        "format": fmt,
    }
    if include_next:
        d["nextAiringEpisode"] = {"episode": (episodes or 0) + 1, "airingAt": next_airing_at}
    return d


def gql_media(**kw):
    return {"data": {"Media": media_dict(**kw)}}


class FakeClock:
    def __init__(self, start=1000.0):
        self.now = start
        self.sleeps = []

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def recording_transport(payload_fn):
    calls = []

    def transport(url, payload, timeout):
        calls.append((url, payload, timeout))
        out = payload_fn(payload, len(calls))
        if isinstance(out, Exception):
            raise out
        return out

    transport.calls = calls
    return transport


# ---------------------------------------------------------------- clean_title

@pytest.mark.parametrize("raw,expected_title,expected_season", [
    ("[HorribleSubs] Frieren Beyond Journeys End 1080p", "Frieren Beyond Journeys End", None),
    ("[SubsPlease] Spy x Family Season 2 (2023) 1080p WEB-DL x265", "Spy x Family", 2),
    ("Frieren S02 2160p BluRay REMUX FLAC", "Frieren", 2),
    ("Given.1080p.WEB-DL.x264.AAC", "Given", None),
    ("[Group] Show.Name.S01E01.1080p.mkv", "Show Name", 1),
    ("Show - 2nd Season 720p", "Show", 2),
    ("Show (Season 3)", "Show", 3),
    ("Mushoku Tensei II", "Mushoku Tensei II", 2),  # trailing roman: season extracted, kept in title
    ("The Promised Neverland 2", "The Promised Neverland", 2),
    ("Show 2024 1080p", "Show", None),
])
def test_clean_title(raw, expected_title, expected_season):
    cleaned, season = titles.clean_title(raw)
    assert cleaned == expected_title
    assert season == expected_season


def test_clean_title_superscript_digit_does_not_crash():
    assert titles.clean_title("² 1080p-2") == ("²", 2)


def test_clean_title_keeps_trailing_one():
    cleaned, season = titles.clean_title("Show 1")
    assert season is None
    assert cleaned == "Show 1"


def test_normalize_title_strips_diacritics_and_punctuation():
    assert titles.normalize_title("Shōnen: Café!") == titles.normalize_title("shonen cafe")
    assert titles.normalize_title("  ONE--Piece!! ") == "one piece"


def test_title_candidates_include_parent_and_season_variants():
    entry = make_entry("Spy x Family Season 2", parent="Spy Shows")
    cands = titles.title_candidates(entry)
    assert "Spy x Family" in cands
    assert "Spy Shows" in cands  # parent basename
    assert any(str(c).rstrip().endswith("2") for c in cands)
    # de-duplicated
    assert len(cands) == len(set(cands))


@pytest.mark.parametrize("name, parent, expected", [
    ("Frieren", "Fall 2024", ["Frieren"]),
    ("Season 1", "Fall 2024", []),
])
def test_title_candidates_ignore_season_folder_parent(name, parent, expected):
    assert titles.title_candidates(make_entry(name, parent=parent)) == expected


# ---------------------------------------------------------------- AniListClient

def test_fetch_by_id_maps_fields():
    transport = recording_transport(lambda payload, n: gql_media())
    clock = FakeClock()
    client = metadata.AniListClient(transport=transport, min_interval=0, clock=clock.time, sleep=clock.sleep)
    entry = client.fetch_by_id(21)
    assert entry is not None
    assert entry.anilist_id == 21
    assert entry.title_romaji == "One Piece"
    assert entry.title_native == "ONE PIECE"
    assert entry.synonyms == ["OP"]
    assert entry.score == 87.0
    assert entry.year == 1999
    assert entry.total_episodes == 1100
    assert entry.next_airing_at == 1700000000
    assert entry.cover_url == COVER_URL
    assert client.last_error == ""
    assert "21" not in transport.calls[0][1]["query"]  # id passed as variable, not interpolated


def test_next_episode_parsed_from_next_airing_episode():
    entry = metadata._entry_from_media(media_dict(episodes=10))
    assert entry.next_episode == 11
    assert entry.next_airing_at == 1700000000


def test_next_episode_none_without_next_airing_episode():
    entry = metadata._entry_from_media(media_dict(include_next=False))
    assert entry.next_episode is None


def test_next_episode_dict_roundtrip_and_legacy_cache():
    entry = metadata._entry_from_media(media_dict(episodes=10))
    restored = metadata.AniListEntry.from_dict(entry.to_dict())
    assert restored.next_episode == 11
    legacy = entry.to_dict()
    legacy.pop("next_episode")  # cache written before this field existed
    assert metadata.AniListEntry.from_dict(legacy).next_episode is None


def test_fetch_by_id_missing_fields_never_keyerrors():
    def payload_fn(payload, n):
        return {"data": {"Media": {"id": 5, "title": {"romaji": "X"}}}}
    client = metadata.AniListClient(transport=recording_transport(payload_fn), min_interval=0)
    entry = client.fetch_by_id(5)
    assert entry is not None and entry.anilist_id == 5
    assert entry.title_english is None and entry.score is None
    assert entry.genres == [] and entry.synonyms == []
    assert entry.to_dict()["anilist_id"] == 5
    assert metadata.AniListEntry.from_dict(entry.to_dict()) == entry


def test_throttle_enforces_interval_with_fake_clock():
    transport = recording_transport(lambda payload, n: gql_media())
    clock = FakeClock()
    client = metadata.AniListClient(transport=transport, min_interval=0.8, clock=clock.time, sleep=clock.sleep)
    client.fetch_by_id(21)
    # second call immediately: must sleep ~0.8 before hitting transport
    client.fetch_by_id(22)
    assert clock.sleeps == pytest.approx([0.8])
    assert len(transport.calls) == 2


def test_transport_error_returns_none_and_sets_last_error():
    transport = recording_transport(lambda payload, n: RuntimeError("boom"))
    client = metadata.AniListClient(transport=transport, min_interval=0)
    assert client.fetch_by_id(21) is None
    assert "boom" in client.last_error
    assert client.search("x") == []
    assert client.fetch_bulk([1, 2]) == {}


def test_graphql_error_sets_last_error():
    transport = recording_transport(lambda payload, n: {"errors": [{"message": "Not Found"}]})
    client = metadata.AniListClient(transport=transport, min_interval=0)
    assert client.fetch_by_id(999) is None
    assert client.last_error == "Not Found"


def test_fetch_bulk_paginates_50_per_request():
    def payload_fn(payload, n):
        ids = payload["variables"]["ids"]
        return {"data": {"Page": {"media": [media_dict(mid=i) for i in ids]}}}
    transport = recording_transport(payload_fn)
    clock = FakeClock()
    client = metadata.AniListClient(transport=transport, min_interval=0, clock=clock.time, sleep=clock.sleep)
    result = client.fetch_bulk(list(range(1, 80)))
    assert sorted(result) == list(range(1, 80))
    assert len(transport.calls) == 2
    # Disjoint <=50 chunks: every request must ask for page 1.
    assert [c[1]["variables"].get("page") for c in transport.calls] == [1, 1]
    assert transport.calls[0][1]["variables"]["ids"] == list(range(1, 51))
    assert transport.calls[1][1]["variables"]["ids"] == list(range(51, 80))
    q = transport.calls[0][1]["query"]
    assert "id_in" in q and "Page" in q


def test_search_maps_list():
    def payload_fn(payload, n):
        return {"data": {"Page": {"media": [media_dict(), media_dict(mid=2, romaji="Other")]}}}
    client = metadata.AniListClient(transport=recording_transport(payload_fn), min_interval=0)
    results = client.search("one piece")
    assert [r.anilist_id for r in results] == [21, 2]


def test_malformed_payloads_never_raise():
    # Non-numeric score/year degrade to None on that node, id still maps.
    bad = media_dict(); bad["averageScore"] = "high!"; bad["seasonYear"] = "soon"
    bad["episodes"] = "many"; bad["nextAiringEpisode"] = {"airingAt": "later"}
    bad["synonyms"] = "notalist"; bad["genres"] = 7
    client = metadata.AniListClient(transport=recording_transport(lambda p, n: {"data": {"Media": bad}}), min_interval=0)
    entry = client.fetch_by_id(21)
    assert entry is not None and entry.anilist_id == 21
    assert entry.score is None
    assert entry.year == 1999  # junk seasonYear falls back to startDate.year
    assert entry.total_episodes is None and entry.next_airing_at is None
    assert entry.synonyms == [] and entry.genres == []
    # from_dict likewise tolerates junk numerics.
    junk = metadata.AniListEntry.from_dict({"anilist_id": 3, "score": "x", "year": [], "synonyms": "nope"})
    assert junk is not None and junk.score is None and junk.year is None and junk.synonyms == []
    # String errors entry doesn't raise; message is surfaced.
    client2 = metadata.AniListClient(transport=recording_transport(lambda p, n: {"errors": ["plain failure"]}), min_interval=0)
    assert client2.fetch_by_id(1) is None and "plain failure" in client2.last_error
    client3 = metadata.AniListClient(transport=recording_transport(lambda p, n: {"errors": [42]}), min_interval=0)
    assert client3.fetch_by_id(1) is None and client3.last_error
    # Non-dict Page / media degrades to empty results.
    client4 = metadata.AniListClient(transport=recording_transport(lambda p, n: {"data": {"Page": "nope"}}), min_interval=0)
    assert client4.search("x") == [] and client4.fetch_bulk([1]) == {}
    client5 = metadata.AniListClient(transport=recording_transport(lambda p, n: {"data": {"Page": {"media": ["junk", None, media_dict()]}}}), min_interval=0)
    assert [r.anilist_id for r in client5.search("x")] == [21]
    # Non-dict Media / data degrade to None.
    client6 = metadata.AniListClient(transport=recording_transport(lambda p, n: {"data": {"Media": [1, 2]}}), min_interval=0)
    assert client6.fetch_by_id(1) is None


# ---------------------------------------------------------------- matching

def _entry_obj(mid, romaji, english=None, native=None, synonyms=()):
    return metadata.AniListEntry(
        anilist_id=mid, title_romaji=romaji, title_english=english, title_native=native,
        synonyms=list(synonyms), score=None, year=None, status="FINISHED",
        total_episodes=12, next_airing_at=None, genres=[], description=None,
        cover_url=None, format="TV",
    )


def test_pick_best_match_prefers_season_match():
    entry = make_entry("Spy x Family Season 2")
    s1 = _entry_obj(1, "Spy x Family")
    s2 = _entry_obj(2, "Spy x Family Season 2")
    assert metadata.pick_best_match(entry, [s1, s2]).anilist_id == 2


def test_pick_best_match_penalizes_season_mismatch():
    entry = make_entry("Spy x Family Season 2")
    s1 = _entry_obj(1, "Spy x Family")
    assert metadata.pick_best_match(entry, [s1]) is None


def test_pick_best_match_none_for_gibberish():
    entry = make_entry("Zzqq Xylophone Unrelated")
    cand = _entry_obj(1, "Naruto Shippuden")
    assert metadata.pick_best_match(entry, [cand]) is None
    assert metadata.pick_best_match(entry, []) is None


def test_pick_best_match_uses_synonyms_and_native():
    entry = make_entry("Shingeki no Kyojin")
    cand = _entry_obj(1, "Attack on Titan", synonyms=["Shingeki no Kyojin"])
    assert metadata.pick_best_match(entry, [cand]) is not None


@pytest.mark.parametrize("folder", ["Your Name", "Kimi no Na wa"])
def test_pick_best_match_prefers_real_title_over_equal_synonym(folder):
    # An advert lists the film's titles as synonyms, and AniList returns it first.
    advert = _entry_obj(1, "Suntory Mizu", synonyms=["Kimi no Na wa.", "Your Name."])
    film = _entry_obj(2, "Kimi no Na wa.", "Your Name.")
    assert metadata.pick_best_match(make_entry(folder), [advert, film]).anilist_id == 2
    assert metadata.pick_best_match(make_entry(folder), [film, advert]).anilist_id == 2
    assert metadata.pick_best_match(make_entry(folder), [advert]).anilist_id == 1


def test_pick_best_match_rejects_longer_prefix_titles():
    # Regression: startswith must not accept a different, longer-titled work.
    bleach = _entry_obj(1, "Bleach: Thousand-Year Blood War")
    assert metadata.pick_best_match(make_entry("Bleach"), [bleach]) is None
    naruto = _entry_obj(2, "Naruto Shippuden")
    assert metadata.pick_best_match(make_entry("Naruto"), [naruto]) is None


def test_pick_best_match_trailing_roman_season():
    entry = make_entry("Mushoku Tensei II")
    s1 = _entry_obj(1, "Mushoku Tensei")
    s2 = _entry_obj(2, "Mushoku Tensei II")
    assert metadata.pick_best_match(entry, [s1]) is None
    assert metadata.pick_best_match(entry, [s1, s2]).anilist_id == 2


def test_clean_title_trailing_roman_season():
    assert titles.clean_title("Mushoku Tensei II") == ("Mushoku Tensei II", 2)


# ---------------------------------------------------------------- MetaStore / TTL / covers

def _store(tmp_path):
    return metadata.MetaStore(tmp_path / "meta.json", tmp_path / "covers")


def test_store_roundtrip_and_pin(tmp_path):
    store = _store(tmp_path)
    entry = _entry_obj(21, "One Piece")
    store.set_pin("k1", 21, entry)
    assert store.pinned_id("k1") == 21
    rec = store.get("k1")
    assert rec["pinned_id"] == 21
    assert rec["meta"]["anilist_id"] == 21
    store.clear_pin("k1")
    assert store.pinned_id("k1") is None
    # pin survives reload
    store.set_pin("k1", 21, entry)
    assert _store(tmp_path).pinned_id("k1") == 21


def _record(store, key, entry, fetched_at):
    store.put(key, {"pinned_id": None, "meta": entry.to_dict(), "fetched_at": fetched_at})


def test_is_fresh_ttls(tmp_path):
    store = _store(tmp_path)
    now = 1_000_000.0
    airing = _entry_obj(1, "A", )
    airing.status = "RELEASING"; airing.genres = ["Action"]; airing.cover_url = "https://x/1.jpg"
    fin = _entry_obj(2, "B"); fin.genres = ["Action"]; fin.cover_url = "https://x/2.jpg"
    _record(store, "a", airing, now - 7 * 3600)
    _record(store, "b", fin, now - 29 * 86400)
    assert store.is_fresh(store.get("a"), now) is False
    # cover FILE absent -> stale despite cover_url + TTL
    assert store.is_fresh(store.get("b"), now) is False
    (tmp_path / "covers").mkdir(parents=True, exist_ok=True)
    (tmp_path / "covers" / "2.jpg").write_bytes(b"x")
    assert store.is_fresh(store.get("b"), now) is True
    # missing cover -> stale even when finished & recent
    nocover = _entry_obj(3, "C"); nocover.genres = ["Action"]; nocover.cover_url = None
    _record(store, "c", nocover, now)
    assert store.is_fresh(store.get("c"), now) is False
    # missing genres -> stale
    nogenre = _entry_obj(4, "D"); nogenre.cover_url = "https://x/4.jpg"
    _record(store, "d", nogenre, now)
    assert store.is_fresh(store.get("d"), now) is False
    assert store.is_fresh(None, now) is False
    # deleting the cover file makes a TTL-fresh record stale again
    (tmp_path / "covers" / "2.jpg").unlink()
    assert store.is_fresh(store.get("b"), now) is False


def test_cover_download_and_no_op(tmp_path):
    calls = []

    def opener(url, timeout=10):
        calls.append(url)
        return b"\xff\xd8\xff\xe0fake-jpeg-data"

    store = metadata.MetaStore(tmp_path / "meta.json", tmp_path / "covers", opener=opener)
    entry = _entry_obj(21, "One Piece")
    entry.cover_url = COVER_URL
    assert store.ensure_cover(entry) is True
    p = metadata.cover_path(tmp_path / "covers", 21)
    assert p is not None and p.read_bytes().startswith(b"\xff\xd8")
    assert store.ensure_cover(entry) is True
    assert len(calls) == 1  # second call no-op
    assert metadata.cover_path(tmp_path / "covers", 999) is None
    assert metadata.cover_path(tmp_path / "covers", None) is None


@pytest.mark.parametrize(
    "url",
    [
        "https://img.example/21.jpg",
        "http://s4.anilist.co/21.jpg",
        "http://127.0.0.1:8080/21.jpg",
        "file:///etc/passwd",
        "https://anilist.co.evil.example/21.jpg",
        "https://evilanilist.co/21.jpg",
        "https://s4.anilist.co@evil.example/21.jpg",
        "https://[broken/21.jpg",
        12345,
    ],
)
def test_cover_from_other_address_is_not_downloaded(tmp_path, url):
    calls = []

    def opener(url, timeout=10):
        calls.append(url)
        return b"jpeg"

    store = metadata.MetaStore(tmp_path / "meta.json", tmp_path / "covers", opener=opener)
    entry = _entry_obj(21, "One Piece"); entry.cover_url = url
    assert store.ensure_cover(entry) is False
    assert calls == []


def _redirect_cover(location):
    """What the cover downloader does when AniList redirects to *location*."""
    req = urllib.request.Request(COVER_URL)
    return metadata._CoverRedirectHandler().redirect_request(
        req, io.BytesIO(), 302, "Found", {}, location
    )


def test_cover_redirect_to_other_address_is_refused():
    with pytest.raises(urllib.error.HTTPError):
        _redirect_cover("http://127.0.0.1:8080/21.jpg")


def test_cover_redirect_within_anilist_is_followed():
    url = "https://s5.anilist.co/21.jpg"
    assert _redirect_cover(url).full_url == url


def test_cover_failure_is_false_and_no_file(tmp_path):
    def opener(url, timeout=10):
        raise RuntimeError("nope")
    store = metadata.MetaStore(tmp_path / "meta.json", tmp_path / "covers", opener=opener)
    entry = _entry_obj(21, "One Piece"); entry.cover_url = COVER_URL
    assert store.ensure_cover(entry) is False
    assert metadata.cover_path(tmp_path / "covers", 21) is None
    entry2 = _entry_obj(22, "X"); entry2.cover_url = None
    assert store.ensure_cover(entry2) is False


# ---------------------------------------------------------------- sync

def test_failed_sync_preserves_record_byte_identical(tmp_path):
    store = _store(tmp_path)
    cached = _entry_obj(21, "One Piece"); cached.genres = ["Action"]; cached.cover_url = "https://x/21.jpg"
    _record(store, "k1", cached, fetched_at=500.0)
    meta_file = tmp_path / "meta.json"
    before = meta_file.read_bytes()
    transport = recording_transport(lambda payload, n: RuntimeError("outage"))
    client = metadata.AniListClient(transport=transport, min_interval=0)
    result = metadata.sync_entry(client, store, make_entry("One Piece"), key="k1", force=True, now=2000.0)
    assert result is not None and result.anilist_id == 21  # cached returned
    assert meta_file.read_bytes() == before


def test_pinned_sync_fetches_by_id_not_search(tmp_path):
    store = _store(tmp_path)
    pinned = _entry_obj(21, "Wrong Name")
    store.set_pin("k1", 21, pinned)
    queries = []

    def payload_fn(payload, n):
        queries.append(payload["query"])
        return gql_media(mid=21, romaji="One Piece")
    client = metadata.AniListClient(transport=recording_transport(payload_fn), min_interval=0)
    result = metadata.sync_entry(client, store, make_entry("Totally Different"), key="k1", force=True, now=2000.0)
    assert result.anilist_id == 21 and result.title_romaji == "One Piece"
    assert any("Media(id:" in q or "$id" in q for q in queries)
    assert not any("search:" in q for q in queries)


def test_unpinned_sync_searches_and_stores(tmp_path):
    store = _store(tmp_path)
    def op(url, timeout=10):
        return b"jpeg-bytes"
    store._opener = op

    def payload_fn(payload, n):
        if "search:" in payload["query"]:
            return {"data": {"Page": {"media": [media_dict(romaji="One Piece")]}}}
        return gql_media()
    client = metadata.AniListClient(transport=recording_transport(payload_fn), min_interval=0)
    result = metadata.sync_entry(client, store, make_entry("One Piece"), key="k1", now=2000.0)
    assert result is not None and result.anilist_id == 21
    rec = store.get("k1")
    assert rec["meta"]["anilist_id"] == 21
    assert rec["fetched_at"] == 2000.0
    assert metadata.cover_path(tmp_path / "covers", 21) is not None


def test_sync_entry_fresh_record_skips_fetch(tmp_path):
    store = _store(tmp_path)
    cached = _entry_obj(21, "One Piece"); cached.genres = ["Action"]; cached.cover_url = "https://x/21.jpg"
    _record(store, "k1", cached, fetched_at=1999.0)
    (tmp_path / "covers").mkdir(parents=True, exist_ok=True)
    (tmp_path / "covers" / "21.jpg").write_bytes(b"x")  # fresh requires cover file
    def payload_fn(payload, n):
        raise AssertionError("should not be called")
    client = metadata.AniListClient(transport=recording_transport(payload_fn), min_interval=0)
    result = metadata.sync_entry(client, store, make_entry("One Piece"), key="k1", now=2000.0)
    assert result.anilist_id == 21


def test_set_pin_stamps_fresh_fetched_at(tmp_path):
    store = _store(tmp_path)
    entry = _entry_obj(21, "One Piece")
    store.set_pin("k1", 21, entry, now=1234.0)
    assert store.get("k1")["fetched_at"] == 1234.0
    # Re-pinning refreshes the timestamp rather than preserving the old one.
    store.set_pin("k1", 21, entry, now=9999.0)
    assert store.get("k1")["fetched_at"] == 9999.0


def test_ensure_cover_fs_failure_returns_false(tmp_path):
    # covers_dir path is a regular file -> mkdir/mkstemp fail with OSError.
    blocker = tmp_path / "blocker"; blocker.write_text("x")
    store = metadata.MetaStore(tmp_path / "meta.json", blocker / "covers",
                               opener=lambda url, timeout=10: b"jpeg")
    entry = _entry_obj(21, "One Piece"); entry.cover_url = COVER_URL
    assert store.ensure_cover(entry) is False


def test_sync_entry_does_not_lock_in_seasonless_early_hit(tmp_path):
    # First query returns only a season-less S1 candidate; a later
    # season-variant query surfaces the S2 entry, which must win.
    store = _store(tmp_path)
    store._opener = lambda url, timeout=10: b"jpeg"
    def payload_fn(payload, n):
        q = payload["variables"].get("search", "")
        if str(q).rstrip().endswith("2"):
            return {"data": {"Page": {"media": [media_dict(mid=2, romaji="Spy x Family Season 2")]}}}
        return {"data": {"Page": {"media": [media_dict(mid=1, romaji="Spy x Family")]}}}
    client = metadata.AniListClient(transport=recording_transport(payload_fn), min_interval=0)
    result = metadata.sync_entry(client, store, make_entry("Spy x Family Season 2"), key="k1", now=2000.0)
    assert result is not None and result.anilist_id == 2


def test_sync_all_bulk_and_progress(tmp_path):
    store = _store(tmp_path)
    e1 = _entry_obj(1, "One Piece"); e1.genres = ["A"]; e1.cover_url = "https://x/1.jpg"
    store.set_pin("k1", 1, e1)
    # stale record so sync_all refreshes it (set_pin stamps wall-clock)
    rec = store.get("k1"); rec["fetched_at"] = 3000.0 - 31 * 86400; store.put("k1", rec)
    def payload_fn(payload, n):
        ids = payload["variables"].get("ids") or []
        return {"data": {"Page": {"media": [media_dict(mid=i) for i in ids]}}}
    client = metadata.AniListClient(transport=recording_transport(payload_fn), min_interval=0)
    store._opener = lambda url, timeout=10: b"jpeg"
    progress = metadata.sync_all(client, store, [(make_entry("One Piece"), "k1")], now=3000.0)
    assert progress == {"done": 1, "total": 1, "failed": 0, "error": ""}
    assert store.get("k1")["fetched_at"] == 3000.0
    assert metadata.sync_all(client, store, []) == {"done": 0, "total": 0, "failed": 0, "error": ""}


def test_corrupt_pinned_id_is_none_not_raise(tmp_path):
    store = _store(tmp_path)
    entry = _entry_obj(21, "One Piece")
    store.put("k1", {"pinned_id": "abc", "meta": entry.to_dict(), "fetched_at": 1000.0})
    assert store.pinned_id("k1") is None
    # Numeric strings still parse (safe-int semantics preserved).
    store.put("k2", {"pinned_id": "21", "meta": entry.to_dict(), "fetched_at": 1000.0})
    assert store.pinned_id("k2") == 21


def test_sync_entry_corrupt_pin_falls_back_to_search(tmp_path):
    store = _store(tmp_path)
    store._opener = lambda url, timeout=10: b"jpeg"
    cached = _entry_obj(21, "One Piece")
    store.put("k1", {"pinned_id": "abc", "meta": cached.to_dict(), "fetched_at": 1000.0})

    def payload_fn(payload, n):
        assert "search:" in payload["query"]  # fell back to fuzzy matching
        return {"data": {"Page": {"media": [media_dict()]}}}

    client = metadata.AniListClient(transport=recording_transport(payload_fn), min_interval=0)
    result = metadata.sync_entry(client, store, make_entry("One Piece"), key="k1", force=True, now=2000.0)
    assert result is not None and result.anilist_id == 21


def test_sync_all_corrupt_pin_and_meta_id_do_not_raise(tmp_path):
    store = _store(tmp_path)
    store._opener = lambda url, timeout=10: b"jpeg"
    entry = _entry_obj(21, "One Piece")
    meta_dict = entry.to_dict()
    meta_dict["anilist_id"] = "xyz"
    store.put("k1", {"pinned_id": "abc", "meta": meta_dict, "fetched_at": 1000.0})

    def payload_fn(payload, n):
        if "search:" in payload["query"]:
            return {"data": {"Page": {"media": [media_dict()]}}}
        ids = payload["variables"].get("ids") or []
        return {"data": {"Page": {"media": [media_dict(mid=i) for i in ids]}}}

    client = metadata.AniListClient(transport=recording_transport(payload_fn), min_interval=0)
    progress = metadata.sync_all(client, store, [(make_entry("One Piece"), "k1")], now=3000.0)
    assert progress == {"done": 1, "total": 1, "failed": 0, "error": ""}
    assert store.get("k1")["meta"]["anilist_id"] == 21


# ---------------------------------------------------------------- lost apostrophes

@pytest.mark.parametrize("text,expected", [
    ("Hells Paradise", ["Hell's Paradise"]),
    ("Dont Toy With Me Miss Nagatoro", ["Don't Toy With Me Miss Nagatoro"]),
    ("DONT Stop", ["DON'T Stop"]),
    ("Im the Evil Lord", ["I'm the Evil Lord"]),
    ("Hells, Paradise", ["Hell's, Paradise"]),
    ("Hells: Paradise", ["Hell's: Paradise"]),
    ("Youre Under Arrest", ["You're Under Arrest"]),
    ("Ive Been Killing Slimes for 300 Years", [
        "I've Been Killing Slimes for 300 Years",
        "I've Been Killing Slime's for 300 Years",
        "I've Been Killing Slimes for 300 Year's",
    ]),
    ("Cats Dogs Rats Bats", [
        "Cat's Dogs Rats Bats", "Cats Dog's Rats Bats", "Cats Dogs Rat's Bats",
    ]),
    ("We Were Well Ill Shell Id", []),
    ("Miss Kiss is 90s", []),
    ("Hell's Paradise", []),
    ("Frieren", []),
    ("", []),
])
def test_apostrophe_variants(text, expected):
    assert titles.apostrophe_variants(text) == expected


def fake_anilist(answers, *, failing=()):
    """Client over a fake AniList that knows only the searches in *answers*."""
    queries = []

    def payload_fn(payload, n):
        query = payload["variables"]["search"]
        queries.append(query)
        if query in failing:
            return RuntimeError("rate limited")
        return {"data": {"Page": {"media": answers.get(query, [])}}}

    client = metadata.AniListClient(transport=recording_transport(payload_fn), min_interval=0)
    client.queries = queries
    return client


def show(mid, title):
    return media_dict(mid=mid, romaji=title, english=title, native=None, synonyms=(), cover_url=None)


def sync_folder(tmp_path, client, name):
    return metadata.sync_entry(client, _store(tmp_path), make_entry(name), key="k1", now=2000.0)


@pytest.mark.parametrize("folder,restored", [
    ("Hells Paradise", "Hell's Paradise"),
    ("JoJos Bizarre Adventure", "JoJo's Bizarre Adventure"),
    ("Dont Toy With Me Miss Nagatoro", "Don't Toy With Me Miss Nagatoro"),
])
def test_sync_finds_show_under_restored_apostrophe(tmp_path, folder, restored):
    client = fake_anilist({restored: [show(7, restored)]})
    result = sync_folder(tmp_path, client, folder)
    assert result is not None and result.anilist_id == 7
    assert _store(tmp_path).get("k1")["meta"]["anilist_id"] == 7


def test_sync_restored_apostrophe_matches_typographic_title(tmp_path):
    client = fake_anilist({
        "Frieren Beyond Journey's End": [show(7, "Frieren: Beyond Journey’s End")],
    })
    result = sync_folder(tmp_path, client, "Frieren Beyond Journeys End")
    assert result is not None and result.anilist_id == 7


def test_sync_restored_apostrophe_picks_wanted_season(tmp_path):
    client = fake_anilist({
        "Hell's Paradise": [show(1, "Hell's Paradise"), show(2, "Hell's Paradise Season 2")],
    })
    result = sync_folder(tmp_path, client, "Hells Paradise Season 2")
    assert result is not None and result.anilist_id == 2


def test_sync_sends_contraction_fix_first(tmp_path):
    client = fake_anilist({})
    sync_folder(tmp_path, client, "Ive Been Killing Slimes for 300 Years")
    restored = [q for q in client.queries if "'" in q]
    assert restored[0] == "I've Been Killing Slimes for 300 Years"
    assert len(restored) == 3


def test_sync_restored_apostrophe_stops_at_first_match(tmp_path):
    name = "Ive Been Killing Slimes for 300 Years"
    first = "I've Been Killing Slimes for 300 Years"
    client = fake_anilist({first: [show(7, first)]})
    assert sync_folder(tmp_path, client, name).anilist_id == 7
    assert client.queries[-1] == first


def test_sync_ignores_candidate_without_the_restored_word(tmp_path):
    client = fake_anilist({"Girlfriend's": [show(7, "Girlfriend (♪)")]})
    assert sync_folder(tmp_path, client, "Girlfriends") is None
    assert "Girlfriend's" in client.queries
    assert _store(tmp_path).get("k1") is None


def test_sync_normal_match_sends_no_extra_requests(tmp_path):
    client = fake_anilist({"Hells Paradise": [show(7, "Hells Paradise")]})
    assert sync_folder(tmp_path, client, "Hells Paradise").anilist_id == 7
    assert client.queries == ["Hells Paradise"]


@pytest.mark.parametrize("failing", ["Hells Paradise", "Completed"])
def test_sync_failed_search_sends_no_variants_and_keeps_cache(tmp_path, failing):
    store = _store(tmp_path)
    _record(store, "k1", _entry_obj(21, "Cached"), fetched_at=500.0)
    before = (tmp_path / "meta.json").read_bytes()
    client = fake_anilist({"Hell's Paradise": [show(7, "Hell's Paradise")]}, failing={failing})
    result = sync_folder(tmp_path, client, "Hells Paradise")
    assert result.anilist_id == 21
    assert client.queries == ["Hells Paradise", "Completed"]
    assert (tmp_path / "meta.json").read_bytes() == before


def test_sync_failed_variant_search_stops(tmp_path):
    client = fake_anilist({}, failing={"Cat's Dogs"})
    assert sync_folder(tmp_path, client, "Cats Dogs") is None
    assert client.queries[-1] == "Cat's Dogs"


# ---------------------------------------------------------------- failures while syncing

def _http_error(code, headers=None):
    return urllib.error.HTTPError("https://x", code, "err", headers or {}, None)


def _pairs(*names):
    return [(make_entry(name), name) for name in names]


def test_sync_entry_reports_failure_but_not_a_missing_match(tmp_path):
    errors = []
    down = metadata.AniListClient(
        transport=recording_transport(lambda p, n: urllib.error.URLError("dns")), min_interval=0)
    assert metadata.sync_entry(down, _store(tmp_path), make_entry("One Piece"), key="k", errors=errors) is None
    assert errors == ["Could not reach AniList."]
    empty = metadata.AniListClient(
        transport=recording_transport(lambda p, n: {"data": {"Page": {"media": []}}}), min_interval=0)
    errors.clear()
    assert metadata.sync_entry(empty, _store(tmp_path), make_entry("One Piece"), key="k", errors=errors) is None
    assert errors == []


def test_sync_all_waits_out_a_rate_limit(tmp_path):
    clock = FakeClock()
    def payload_fn(payload, n):
        return _http_error(429, {"Retry-After": "30"}) if n == 1 else {"data": {"Page": {"media": [media_dict()]}}}
    client = metadata.AniListClient(
        transport=recording_transport(payload_fn), min_interval=0, clock=clock.time, sleep=clock.sleep)
    store = _store(tmp_path)
    store._opener = lambda url, timeout=10: b"jpeg"
    result = metadata.sync_all(client, store, _pairs("One Piece"))
    assert clock.sleeps == [30.0]
    assert result["failed"] == 0
    assert store.get("One Piece")["meta"]["anilist_id"] == 21


def test_sync_all_gives_up_when_anilist_is_down(tmp_path):
    transport = recording_transport(lambda p, n: urllib.error.URLError("dns"))
    client = metadata.AniListClient(transport=transport, min_interval=0)
    result = metadata.sync_all(client, _store(tmp_path), _pairs("A", "B", "C", "D", "E", "F"))
    assert result == {"done": 6, "total": 6, "failed": 6, "error": "Could not reach AniList."}
    assert len(transport.calls) == 6  # two searches each for three entries


def test_sync_all_keeps_going_past_ids_anilist_does_not_know(tmp_path):
    store = _store(tmp_path)
    names = ["A", "B", "C", "D"]
    for i, name in enumerate(names):
        store.set_pin(name, i + 1, _entry_obj(i + 1, name), now=0)
    def payload_fn(payload, n):
        return {"data": {"Page": {"media": []}}} if "ids" in payload["variables"] else _http_error(404)
    transport = recording_transport(payload_fn)
    client = metadata.AniListClient(transport=transport, min_interval=0)
    result = metadata.sync_all(client, store, _pairs(*names))
    assert result["failed"] == 4
    assert len(transport.calls) == 5  # one bulk, then every pin


def test_sync_does_not_undo_a_pin_made_meanwhile(tmp_path):
    store = _store(tmp_path)
    def payload_fn(payload, n):
        store.set_pin("k", 99, _entry_obj(99, "Chosen"))
        return {"data": {"Page": {"media": [media_dict()]}}}
    client = metadata.AniListClient(transport=recording_transport(payload_fn), min_interval=0)
    result = metadata.sync_entry(client, store, make_entry("One Piece"), key="k", force=True)
    assert store.pinned_id("k") == 99
    assert result.anilist_id == 99


def test_damaged_store_is_set_aside_not_overwritten(tmp_path):
    store = _store(tmp_path)
    store.path.write_text("{bad", encoding="utf-8")
    store.put("k", {"pinned_id": 1})
    assert store.get("k") == {"pinned_id": 1}
    assert (tmp_path / "meta.json.damaged").read_text(encoding="utf-8") == "{bad"


def test_relations_keep_only_anime_prequels_and_sequels():
    def edge(kind, mid, node_type="ANIME"):
        return {"relationType": kind, "node": {
            "id": mid, "type": node_type, "format": "TV",
            "title": {"romaji": f"R{mid}", "english": None}}}

    media = media_dict()
    media["duration"] = 24
    media["relations"] = {"edges": [
        edge("SEQUEL", 3), edge("SPIN_OFF", 4), edge("SEQUEL", 5, "MANGA"),
        edge("PREQUEL", 2), {"relationType": "SEQUEL", "node": None}, None,
    ]}
    entry = metadata._entry_from_media(media)
    assert entry.duration == 24
    assert [(r["type"], r["anilist_id"]) for r in entry.relations] == [("PREQUEL", 2), ("SEQUEL", 3)]
    assert metadata.AniListEntry.from_dict(entry.to_dict()) == entry
    for junk in ("x", {"edges": "x"}, None):
        assert metadata._entry_from_media({"id": 1, "relations": junk}).relations == []
    assert metadata.AniListEntry.from_dict({"anilist_id": 1, "relations": ["x", {}]}).relations == []


def test_season_is_read_saved_and_labelled():
    media = {**media_dict(), "season": "FALL", "seasonYear": 2026}
    entry = metadata._entry_from_media(media)
    assert entry.season_label == "Fall 2026"
    assert metadata.AniListEntry.from_dict(entry.to_dict()) == entry
    assert "season\n" in metadata._MEDIA_FIELDS


@pytest.mark.parametrize("season, year", [(None, 2026), ("MONSOON", 2026), (["FALL"], 2026), ("FALL", None)])
def test_unknown_season_has_no_label(season, year):
    data = {"anilist_id": 1, "season": season, "year": year}
    assert metadata.AniListEntry.from_dict(data).season_label is None


@pytest.mark.parametrize("field", ["relations", "season"])
def test_records_saved_without_relations_are_stale(tmp_path, field):
    store = _store(tmp_path)
    entry = _entry_obj(2, "B")
    entry.genres, entry.cover_url = ["Action"], "https://x/2.jpg"
    (tmp_path / "covers").mkdir()
    (tmp_path / "covers" / "2.jpg").write_bytes(b"x")
    _record(store, "k", entry, 1000.0)
    record = store.get("k")
    assert store.is_fresh(record, 1001.0) is True
    del record["meta"][field]
    assert store.is_fresh(record, 1001.0) is False


def test_default_interval_respects_anilist_limit():
    assert metadata.AniListClient().min_interval >= 60 / 30
