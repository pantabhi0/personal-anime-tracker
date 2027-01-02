"""Flask API tests: hermetic (tmp dirs, fake AniList client, stub launcher)."""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

from anime_tracker import app as app_module
from anime_tracker import metadata, tracking
from anime_tracker.library import Entry, PlayableItem
from anime_tracker.settings import Root, Settings
from anime_tracker.trash import LinuxTrash

EP1 = "Show A - 01.mkv"
EP2 = "Show A - 02.mkv"


class FakeClient:
    """Stand-in for AniListClient: canned entries, records calls."""

    def __init__(self, by_id=None, search_results=None):
        self.by_id = dict(by_id or {})
        self.search_results = list(search_results or [])
        self.by_id_calls: list[int] = []
        self.search_calls: list[str] = []
        self.bulk_calls: list[list[int]] = []
        self.last_error = ""

    def fetch_by_id(self, anilist_id):
        self.by_id_calls.append(anilist_id)
        return self.by_id.get(anilist_id)

    def search(self, query):
        self.search_calls.append(query)
        return list(self.search_results)

    def fetch_bulk(self, ids):
        self.bulk_calls.append(list(ids))
        return {i: self.by_id[i] for i in ids if i in self.by_id}


class RecordingLauncher:
    """Launcher stub: records argv lists, pretends to launch."""

    def __init__(self):
        self.calls: list[list[str]] = []

    def __call__(self, argv):
        self.calls.append(list(argv))
        return list(argv)


def meta(anilist_id=1, *, status="FINISHED", total=2, romaji="Show A", season=None):
    return metadata.AniListEntry(
        anilist_id=anilist_id,
        title_romaji=romaji,
        title_english="Show A EN",
        title_native="Show A Native",
        score=82.0,
        year=2024,
        status=status,
        total_episodes=total,
        genres=["Action"],
        cover_url=None,  # hermetic: ensure_cover must not touch the network
        format="TV",
        season=season,
    )


def _trash(tmp_path):
    """A trash under *tmp_path*: no test app may reach the real one."""
    return LinuxTrash(home_trash=tmp_path / "Trash", uid=1000)


@pytest.fixture()
def launcher():
    return RecordingLauncher()


@pytest.fixture()
def client(app_dirs, launcher, tmp_path):
    fake = FakeClient(by_id={1: meta()}, search_results=[meta(), meta(2, romaji="Show A 2")])
    app = app_module.create_app(
        client=fake, launcher=launcher, trash=_trash(tmp_path)
    )
    app.config["TESTING"] = True
    return app.test_client(), fake


@pytest.fixture()
def completed_root(tmp_path, make_files):
    root = tmp_path / "Completed"
    make_files(root, f"Show A/{EP1}", f"Show A/{EP2}")
    return root


@pytest.fixture()
def library_client(client, completed_root):
    """Client with the completed root registered and Show A discovered."""
    http, fake = client
    resp = http.post("/api/roots", json={"path": str(completed_root), "kind": "completed"})
    assert resp.status_code == 200, resp.get_json()
    resp = http.get("/api/library")
    assert resp.status_code == 200
    entries = resp.get_json()["entries"]
    assert len(entries) == 1
    return http, fake, entries[0]["key"]


def _services(http_client):
    return http_client.application.extensions["tracker"]


# ---------------------------------------------------------------------------
# health / static / empty library
# ---------------------------------------------------------------------------


def test_health(client):
    http, _fake = client
    resp = http.get("/api/health")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["ok"] is True
    assert body["version"]


def test_index_placeholder_served(client):
    http, _fake = client
    resp = http.get("/")
    assert resp.status_code == 200
    assert b"Anime Tracker" in resp.data


def test_static_index_mount_points(client):
    http, _fake = client
    resp = http.get("/")
    assert resp.status_code == 200
    assert resp.mimetype == "text/html"
    for mount_id in ("library", "detail", "setup"):
        assert f'id="{mount_id}"' in resp.get_data(as_text=True)


def test_static_app_js_served_with_mount_ids(client):
    http, _fake = client
    resp = http.get("/static/app.js")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    for mount_id in ("#library", "#detail", "#setup"):
        assert mount_id in body


def test_delete_dialog_mount_present(client):
    http, _fake = client
    assert 'id="delete-dialog"' in http.get("/").get_data(as_text=True)
    assert "#delete-dialog" in http.get("/static/app.js").get_data(as_text=True)


def test_empty_dialog_mount_present(client):
    http, _fake = client
    assert 'id="empty-dialog"' in http.get("/").get_data(as_text=True)
    assert "#empty-dialog" in http.get("/static/app.js").get_data(as_text=True)


def test_static_style_css_has_both_themes(client):
    http, _fake = client
    resp = http.get("/static/style.css")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "color-scheme: dark" in body
    assert ':root[data-theme="light"]' in body


def test_theme_switch_mount_present(client):
    http, _fake = client
    page = http.get("/").get_data(as_text=True)
    assert 'id="theme-btn"' in page
    # Set before the styles load, or the wrong theme flashes.
    assert page.index("dataset.theme") < page.index("/static/style.css")
    assert "#theme-btn" in http.get("/static/app.js").get_data(as_text=True)


def test_static_fonts_served(client):
    http, _fake = client
    resp = http.get("/static/fonts/schibsted-grotesk-latin.woff2")
    assert resp.status_code == 200
    assert len(resp.data) > 0


def test_library_empty_before_roots(client):
    http, _fake = client
    resp = http.get("/api/library")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["entries"] == []
    assert body["roots"] == []
    assert body["finished"] == []


def test_version_fingerprint(client):
    http, _fake = client
    body = http.get("/api/version").get_json()
    assert body["version"]
    assert http.get("/api/version").get_json()["version"] == body["version"]


# ---------------------------------------------------------------------------
# root registration + library view
# ---------------------------------------------------------------------------


def test_root_registration_then_library_entries(library_client, completed_root):
    http, _fake, key = library_client
    body = http.get("/api/library").get_json()
    assert body["roots"] == [{"path": str(completed_root), "kind": "completed"}]
    entry = body["entries"][0]
    assert entry["key"] == key
    assert entry["name"] == "Show A"
    assert entry["root_kind"] == "completed"
    assert entry["root_path"] == str(completed_root)
    assert entry["title"] == "Show A"  # folder name_mode default
    assert entry["available"] == 2
    assert entry["watched"] == 0
    assert entry["next_on_disk"] == 1
    assert entry["favorite"] is False
    assert entry["finished"] is False


def test_root_overlap_rejected_400(client, completed_root, tmp_path):
    http, _fake = client
    assert http.post(
        "/api/roots", json={"path": str(completed_root), "kind": "completed"}
    ).status_code == 200
    nested = completed_root / "Show A"
    resp = http.post("/api/roots", json={"path": str(nested), "kind": "ongoing"})
    assert resp.status_code == 400
    assert "overlap" in resp.get_json()["error"].lower()


def test_root_bad_kind_type_is_400_not_500(client, completed_root):
    http, _fake = client
    # Unhashable kind must be a clean 400 (picker raises TypeError).
    resp = http.post("/api/roots", json={"path": str(completed_root), "kind": ["x"]})
    assert resp.status_code == 400
    assert resp.get_json()["error"]


def test_root_missing_path_400(client, tmp_path):
    http, _fake = client
    resp = http.post("/api/roots", json={"path": str(tmp_path / "nope"), "kind": "completed"})
    assert resp.status_code == 400


def test_root_remove(client, library_client):
    http, _fake, _key = library_client
    roots = http.get("/api/library").get_json()["roots"]
    resp = http.post("/api/roots/remove", json={"path": roots[0]["path"]})
    assert resp.status_code == 200
    body = http.get("/api/library").get_json()
    assert body["roots"] == []
    assert body["entries"] == []


def test_bdmv_entry_in_library(client, tmp_path, make_bdmv):
    http, _fake = client
    root = tmp_path / "Discs"
    disc = root / "Movie Disc"
    make_bdmv(disc)
    assert http.post(
        "/api/roots", json={"path": str(root), "kind": "completed"}
    ).status_code == 200
    entries = http.get("/api/library").get_json()["entries"]
    assert len(entries) == 1
    assert entries[0]["available"] == 1
    show = http.get("/api/show", query_string={"key": entries[0]["key"]}).get_json()
    assert show["items"][0]["kind"] == "disc"


def test_empty_leaf_folder_is_available_through_show_api(client, tmp_path):
    http, _fake = client
    root = tmp_path / "Library"
    (root / "Upcoming Anime").mkdir(parents=True)
    assert http.post(
        "/api/roots", json={"path": str(root), "kind": "completed"}
    ).status_code == 200

    entries = http.get("/api/library").get_json()["entries"]
    assert len(entries) == 1
    show = http.get("/api/show", query_string={"key": entries[0]["key"]})

    assert show.status_code == 200
    assert show.get_json()["available"] == 0
    assert show.get_json()["items"] == []


# ---------------------------------------------------------------------------
# show detail
# ---------------------------------------------------------------------------


def test_show_unknown_key_404(client):
    http, _fake = client
    resp = http.get("/api/show", query_string={"key": "/no/such/entry"})
    assert resp.status_code == 404
    assert resp.get_json()["error"]


def test_show_items_no_absolute_paths(library_client, completed_root):
    http, _fake, key = library_client
    show = http.get("/api/show", query_string={"key": key}).get_json()
    assert [i["index"] for i in show["items"]] == [0, 1]
    assert show["items"][0]["kind"] == "file"
    assert show["items"][0]["label"] == EP1
    assert show["items"][0]["episode"] == 1
    assert show["items"][0]["group"] == "."
    assert str(completed_root) not in repr(show["items"])


# ---------------------------------------------------------------------------
# watched / undo / auto-finish
# ---------------------------------------------------------------------------


def pin_show_a(http, fake, key):
    resp = http.post("/api/pin", json={"key": key, "anilist_id": 1})
    assert resp.status_code == 200, resp.get_json()
    fake.by_id_calls.clear()


def test_season_in_entry_view(library_client):
    http, fake, key = library_client
    assert http.get("/api/library").get_json()["entries"][0]["season"] is None
    fake.by_id[1] = meta(season="FALL")
    pin_show_a(http, fake, key)
    assert http.get("/api/library").get_json()["entries"][0]["season"] == "Fall 2024"


def test_watched_endpoint_persists_episode_cutoff(library_client, completed_root):
    http, _fake, key = library_client

    resp = http.post("/api/watched", json={"key": key, "count": 10})

    assert resp.status_code == 200
    assert resp.get_json()["watched"] == 10
    assert (completed_root / "Show A" / "10.txt").is_file()
    assert not (completed_root / "Show A" / "1.txt").exists()


def test_watched_writes_marker_and_auto_finishes(library_client, completed_root):
    http, fake, key = library_client
    pin_show_a(http, fake, key)
    resp = http.post("/api/watched", json={"key": key, "count": 2})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["watched"] == 2
    assert body["auto_finished"] is True
    assert (completed_root / "Show A" / "2.txt").is_file()
    entry = http.get("/api/library").get_json()["entries"][0]
    assert entry["finished"] is True
    assert entry["finished_at"] is not None


def test_watched_no_autofinish_when_total_mismatches_disk(library_client):
    # Meta total (3) != on-disk items (2): the T3 guard must not fire.
    http, fake, key = library_client
    fake.by_id[1] = meta(total=3)
    pin_show_a(http, fake, key)
    body = http.post("/api/watched", json={"key": key, "count": 3}).get_json()
    assert body["watched"] == 3
    assert body["auto_finished"] is False
    assert http.get("/api/library").get_json()["entries"][0]["finished"] is False


def test_watched_unknown_key_404(client):
    http, _fake = client
    resp = http.post("/api/watched", json={"key": "/nope", "count": 1})
    assert resp.status_code == 404


def test_undo_roundtrip_and_409_when_nothing(library_client):
    http, _fake, key = library_client
    assert http.post("/api/watched", json={"key": key, "count": 2}).status_code == 200
    body = http.post("/api/undo", json={"key": key}).get_json()
    assert body["watched"] == 0
    assert http.post("/api/undo", json={"key": key}).status_code == 409


def test_fav_toggle(library_client):
    http, _fake, key = library_client
    assert http.post("/api/fav", json={"key": key}).get_json() == {"favorite": True}
    assert http.get("/api/library").get_json()["entries"][0]["favorite"] is True
    assert http.post("/api/fav", json={"key": key}).get_json() == {"favorite": False}


def test_finish_mark_unmark_clean_finished_view(library_client):
    http, _fake, key = library_client
    pin_show_a(http, _fake, key)
    http.post("/api/watched", json={"key": key, "count": 1})
    body = http.post("/api/finish", json={"key": key, "finished": True}).get_json()
    assert body["finished"] is True
    assert body["total"] == 2
    # Unfinish: total must read null in the finished view, not a stale 2.
    body = http.post("/api/finish", json={"key": key, "finished": False}).get_json()
    assert body["finished"] is False
    assert body["total"] is None
    finished = http.get("/api/library").get_json()["finished"]
    assert [f for f in finished if f["key"] == key] == []


def test_history_and_stats(library_client):
    http, _fake, key = library_client
    http.post("/api/watched", json={"key": key, "count": 2})
    hist = http.get("/api/history", query_string={"key": key}).get_json()
    records = hist["entries"] if isinstance(hist, dict) else hist
    assert records and records[0]["to"] == 2
    stats = http.get("/api/stats").get_json()
    assert stats["episodes_this_week"] == 2


def test_name_mode_changes_display_title(library_client):
    http, fake, key = library_client
    pin_show_a(http, fake, key)
    body = http.post("/api/name-mode", json={"mode": "english"}).get_json()
    assert body["name_mode"] == "english"
    entry = http.get("/api/library").get_json()["entries"][0]
    assert entry["title"] == "Show A EN"
    assert entry["title_english"] == "Show A EN"
    assert entry["title_romaji"] == "Show A"
    assert entry["score"] == 82.0
    assert entry["year"] == 2024
    assert entry["status"] == "FINISHED"
    assert entry["total"] == 2
    assert entry["genres"] == ["Action"]


def test_name_mode_bad_value_400(client):
    http, _fake = client
    assert http.post("/api/name-mode", json={"mode": "bogus"}).status_code == 400
    assert http.post("/api/name-mode", json={"mode": ["english"]}).status_code == 400


# ---------------------------------------------------------------------------
# finish-add (manual, folderless)
# ---------------------------------------------------------------------------


def test_finish_add_by_url_then_duplicate_409(library_client):
    http, fake, _key = library_client
    resp = http.post("/api/finish-add", json={"url_or_id": "https://anilist.co/anime/1/Some-Show"})
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert body["key"] == "manual:1"
    finished = http.get("/api/library").get_json()["finished"]
    assert any(f["key"] == "manual:1" and f["finished"] for f in finished)
    dup = http.post("/api/finish-add", json={"url_or_id": 1})
    assert dup.status_code == 409


def test_finish_add_bad_url_400(library_client):
    http, _fake, _key = library_client
    assert http.post(
        "/api/finish-add", json={"url_or_id": "https://example.com/x"}
    ).status_code == 400


def test_finish_add_fetch_failure_502(client, library_client):
    http, _fake, _key = library_client
    # id 99 is unknown to the fake client -> fetch returns None.
    resp = http.post("/api/finish-add", json={"url_or_id": 99})
    assert resp.status_code == 502


def test_anilist_id_from_url_helper():
    assert metadata.anilist_id_from_url("https://anilist.co/anime/21/Cowboy-Bebop") == 21
    assert metadata.anilist_id_from_url("anilist.co/anime/5?x=1") == 5
    assert metadata.anilist_id_from_url("21") == 21
    assert metadata.anilist_id_from_url(21) == 21
    assert metadata.anilist_id_from_url("https://example.com/anime/21") is None
    assert metadata.anilist_id_from_url("") is None
    assert metadata.anilist_id_from_url(None) is None
    assert metadata.anilist_id_from_url(0) is None
    assert metadata.anilist_id_from_url(True) is None
    assert metadata.anilist_id_from_url("²") is None


# ---------------------------------------------------------------------------
# search / pin / unpin / refresh
# ---------------------------------------------------------------------------


def test_search_shape(client):
    http, _fake = client
    body = http.get("/api/search", query_string={"q": "Show A"}).get_json()
    results = body["results"] if isinstance(body, dict) else body
    assert results[0]["anilist_id"] == 1
    assert set(results[0]) == {
        "anilist_id", "title_romaji", "title_english", "title_native",
        "year", "score", "cover_url",
    }


def fake_search(fake, answers, *, failing=()):
    """Make *fake* know only the searches in *answers*."""
    def search(query):
        fake.search_calls.append(query)
        fake.last_error = "rate limited" if query in failing else ""
        return list(answers.get(query, []))
    fake.search = search


def search_ids(http, q):
    body = http.get("/api/search", query_string={"q": q}).get_json()
    return [r["anilist_id"] for r in body["results"]]


def test_search_restores_lost_apostrophe(client):
    http, fake = client
    fake_search(fake, {"Hell's Paradise": [meta(7, romaji="Jigokuraku")]})
    assert search_ids(http, "Hells Paradise") == [7]
    assert fake.search_calls == ["Hells Paradise", "Hell's Paradise"]


def test_search_with_results_sends_one_request(client):
    http, fake = client
    assert search_ids(http, "Hells Paradise") == [1, 2]
    assert fake.search_calls == ["Hells Paradise"]


@pytest.mark.parametrize("failing,calls", [
    ("Cats Dogs", ["Cats Dogs"]),
    ("Cat's Dogs", ["Cats Dogs", "Cat's Dogs"]),
])
def test_search_stops_on_failure(client, failing, calls):
    http, fake = client
    fake_search(fake, {}, failing={failing})
    assert search_ids(http, "Cats Dogs") == []
    assert fake.search_calls == calls


def test_pin_unpin_roundtrip(library_client):
    http, fake, key = library_client
    pin_show_a(http, fake, key)
    services = _services(http)
    assert services.meta_store.pinned_id(key) == 1
    assert http.post("/api/unpin", json={"key": key}).status_code == 200
    assert services.meta_store.pinned_id(key) is None


def test_pin_bad_id_400(library_client):
    http, _fake, key = library_client
    assert http.post("/api/pin", json={"key": key, "anilist_id": "x"}).status_code == 400
    assert http.post("/api/pin", json={"key": key, "anilist_id": 99}).status_code == 502


def test_pin_by_url_roundtrip(library_client):
    http, fake, key = library_client
    resp = http.post(
        "/api/pin",
        json={"key": key, "url_or_id": "https://anilist.co/anime/1/Some-Show"},
    )
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["anilist_id"] == 1
    assert fake.by_id_calls == [1]
    assert _services(http).meta_store.pinned_id(key) == 1


def test_pin_bad_url_400(library_client):
    http, fake, key = library_client
    for bad in ("https://example.com/anime/1", "https://anilist.co/manga/1", "not a url", ""):
        resp = http.post("/api/pin", json={"key": key, "url_or_id": bad})
        assert resp.status_code == 400, bad
    assert fake.by_id_calls == []
    assert _services(http).meta_store.pinned_id(key) is None


def test_refresh_one_populates_meta(library_client):
    http, fake, key = library_client
    resp = http.post("/api/refresh-one", json={"key": key})
    assert resp.status_code == 200
    entry = http.get("/api/library").get_json()["entries"][0]
    assert entry["total"] == 2
    assert entry["status"] == "FINISHED"


def test_refresh_background_and_sync_status(library_client):
    http, _fake, _key = library_client
    resp = http.post("/api/refresh", json={})
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["syncing"] is True
    deadline = time.time() + 10
    status = {}
    while time.time() < deadline:
        status = http.get("/api/sync").get_json()
        if not status["syncing"]:
            break
        time.sleep(0.05)
    assert status["syncing"] is False
    # done counts entries processed, not fetched (T4 ruling).
    assert status["done"] == 1
    assert status["total"] == 1
    assert "fetched" not in status


# ---------------------------------------------------------------------------
# play / open-folder / open-url
# ---------------------------------------------------------------------------


def test_play_episode_file_via_stub_launcher(library_client, launcher, completed_root):
    http, _fake, key = library_client
    # Custom player so argv building needs no system player.
    services = _services(http)
    services.settings.player_preset = "custom"
    services.settings.player_custom_path = "/fake/player/player bin"
    resp = http.post("/api/play", json={"key": key, "item_index": 0})
    assert resp.status_code == 200, resp.get_json()
    assert launcher.calls == [
        ["/fake/player/player bin", str(completed_root / "Show A" / EP1)]
    ]


def test_play_disc_folder_for_bdmv(client, launcher, tmp_path, make_bdmv):
    http, _fake = client
    root = tmp_path / "Discs"
    disc = root / "Movie Disc"
    make_bdmv(disc)
    http.post("/api/roots", json={"path": str(root), "kind": "completed"})
    key = http.get("/api/library").get_json()["entries"][0]["key"]
    services = _services(http)
    services.settings.player_preset = "custom"
    services.settings.player_custom_path = "/fake/player"
    resp = http.post("/api/play", json={"key": key, "item_index": 0})
    assert resp.status_code == 200
    assert launcher.calls == [["/fake/player", str(disc)]]


def test_play_bad_index_404(library_client):
    http, _fake, key = library_client
    assert http.post("/api/play", json={"key": key, "item_index": 99}).status_code == 404


def test_open_folder_entry_and_item(client, library_client, launcher, completed_root):
    http, _fake, key = library_client
    services = _services(http)
    services.settings.file_manager_preset = "custom"
    services.settings.file_manager_custom_path = "/fake/fm"
    resp = http.post("/api/open-folder", json={"key": key})
    assert resp.status_code == 200
    assert launcher.calls[-1] == ["/fake/fm", str(completed_root / "Show A")]
    resp = http.post("/api/open-folder", json={"key": key, "item_index": 1})
    assert resp.status_code == 200
    # Non-Explorer presets open the entry folder even with an index.
    assert launcher.calls[-1] == ["/fake/fm", str(completed_root / "Show A")]


def test_open_url_bases(client, library_client):
    http, _fake, key = library_client
    resp = http.post("/api/open-url", json={"kind": "anilist", "key": key, "query": "Show A"})
    assert resp.status_code == 200
    assert resp.get_json()["url"].startswith("https://anilist.co/search/anime?search=")
    resp = http.post("/api/open-url", json={"kind": "nyaa", "query": "Show A"})
    assert "nyaa.si" in resp.get_json()["url"] and "Show+A" in resp.get_json()["url"]
    resp = http.post("/api/open-url", json={"kind": "livechart", "query": "x"})
    assert resp.get_json()["url"] == "https://www.livechart.me/schedule"
    assert http.post(
        "/api/open-url", json={"kind": "evil", "query": "x"}
    ).status_code == 400


def test_open_url_anilist_pinned_id(client, library_client):
    http, fake, key = library_client
    pin_show_a(http, fake, key)
    url = http.post("/api/open-url", json={"kind": "anilist", "key": key}).get_json()["url"]
    assert url == "https://anilist.co/anime/1"


# ---------------------------------------------------------------------------
# move
# ---------------------------------------------------------------------------


def test_move_to_second_root_migrates_state(library_client, tmp_path, completed_root):
    http, _fake, key = library_client
    ongoing = tmp_path / "Ongoing"
    ongoing.mkdir()
    http.post("/api/roots", json={"path": str(ongoing), "kind": "ongoing"})
    pin_show_a(http, _fake, key)
    http.post("/api/fav", json={"key": key})
    http.post("/api/watched", json={"key": key, "count": 1})

    resp = http.post("/api/move", json={"key": key, "dest_root": str(ongoing)})
    assert resp.status_code == 200, resp.get_json()
    new_key = resp.get_json()["key"]
    assert new_key != key
    assert (ongoing / "Show A" / EP1).is_file()
    assert (ongoing / "Show A" / "1.txt").is_file()
    assert not (completed_root / "Show A").exists()

    entries = http.get("/api/library").get_json()["entries"]
    moved = [e for e in entries if e["key"] == new_key]
    assert len(moved) == 1
    assert moved[0]["root_kind"] == "ongoing"
    assert moved[0]["watched"] == 1
    assert moved[0]["favorite"] is True
    assert moved[0]["total"] == 2  # meta migrated under the new key
    # Old key no longer resolves.
    assert http.get("/api/show", query_string={"key": key}).status_code == 404


def test_move_same_root_400_and_unregistered_dest_400(library_client, completed_root):
    http, _fake, key = library_client
    resp = http.post("/api/move", json={"key": key, "dest_root": str(completed_root)})
    assert resp.status_code == 400
    resp = http.post("/api/move", json={"key": key, "dest_root": "/not/registered"})
    assert resp.status_code == 400


def test_move_collision_400_no_migration(library_client, tmp_path, completed_root):
    http, _fake, key = library_client
    dest = tmp_path / "Dest"
    (dest / "Show A").mkdir(parents=True)
    http.post("/api/roots", json={"path": str(dest), "kind": "ongoing"})
    resp = http.post("/api/move", json={"key": key, "dest_root": str(dest)})
    assert resp.status_code == 400
    assert "already exists" in resp.get_json()["error"]
    # Source untouched and still the tracked entry.
    assert (completed_root / "Show A" / EP1).is_file()
    assert http.get("/api/show", query_string={"key": key}).status_code == 200


# ---------------------------------------------------------------------------
# settings / picker
# ---------------------------------------------------------------------------


def test_settings_get_and_put_persists(client, app_dirs):
    http, _fake = client
    body = http.get("/api/settings").get_json()
    assert body["open_browser"] is True
    assert body["config_dir"] == str(app_dirs["config"])
    assert body["data_dir"] == str(app_dirs["data"])
    resp = http.put("/api/settings", json={"open_browser": False})
    assert resp.status_code == 200
    assert resp.get_json()["open_browser"] is False
    # Persisted on disk.
    from anime_tracker.settings import load_settings
    assert load_settings(app_dirs["config"] / "settings.json").open_browser is False


def test_settings_put_rejects_bad_types(client):
    http, _fake = client
    assert http.put("/api/settings", json={"open_browser": "yes"}).status_code == 400
    assert http.put("/api/settings", json={"player_preset": 3}).status_code == 400
    # roots are not edited through PUT /api/settings
    assert http.put("/api/settings", json={"roots": []}).status_code == 400


def test_picker_lists_home_children(client, tmp_path):
    http, _fake = client
    base = tmp_path / "pick"
    (base / "Alpha").mkdir(parents=True)
    (base / "beta").mkdir()
    (base / "file.txt").touch()
    body = http.get("/api/picker", query_string={"path": str(base)}).get_json()
    assert body["current"] == str(base)
    assert [d["name"] for d in body["dirs"]] == ["Alpha", "beta"]
    if sys.platform == "win32":
        # Windows picker exposes drive roots alongside child dirs.
        assert body["drives"] and all(d.endswith("\\") for d in body["drives"])
    else:
        assert body["drives"] == []
    assert http.get("/api/picker", query_string={"path": str(base / "missing")}).status_code == 404


def test_picker_no_path_defaults(client, app_dirs, monkeypatch):
    http, _fake = client
    app_dirs["config"].mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(app_dirs["config"]))
    monkeypatch.setenv("USERPROFILE", str(app_dirs["config"]))
    body = http.get("/api/picker").get_json()
    if sys.platform == "win32":
        # Windows picker starts at the drive list, not the home dir.
        assert body["current"] == ""
        assert body["drives"]
    else:
        assert body["current"] == str(app_dirs["config"])


# ---------------------------------------------------------------------------
# covers route
# ---------------------------------------------------------------------------


def test_covers_route_serves_existing(client, app_dirs):
    http, _fake = client
    covers = app_dirs["covers"]
    covers.mkdir(parents=True, exist_ok=True)
    (covers / "42.jpg").write_bytes(b"\xff\xd8fakejpeg")
    resp = http.get("/covers/42")
    assert resp.status_code == 200
    assert resp.data == b"\xff\xd8fakejpeg"


@pytest.mark.parametrize("bad", ["../settings", "abc", "12x", "..%2f42", "42.jpg%00"])
def test_covers_route_rejects_bad_ids(client, bad):
    http, _fake = client
    resp = http.get(f"/covers/{bad}", follow_redirects=False)
    assert resp.status_code in (400, 404)


def test_covers_route_missing_404(client):
    http, _fake = client
    assert http.get("/covers/999").status_code == 404


def test_cover_url_in_entry_view(client, library_client, app_dirs):
    http, fake, key = library_client
    pin_show_a(http, fake, key)
    covers = app_dirs["covers"]
    covers.mkdir(parents=True, exist_ok=True)
    (covers / "1.jpg").write_bytes(b"x")
    entry = http.get("/api/library").get_json()["entries"][0]
    assert entry["cover"] == "/covers/1"


# ---------------------------------------------------------------------------
# startup resilience / config_path injection
# ---------------------------------------------------------------------------


def test_corrupt_settings_falls_back_to_defaults(app_dirs, tmp_path):
    app_dirs["config"].mkdir(parents=True, exist_ok=True)
    (app_dirs["config"] / "settings.json").write_text("{not json", encoding="utf-8")
    app = app_module.create_app(
        client=FakeClient(), launcher=RecordingLauncher(), trash=_trash(tmp_path)
    )
    app.config["TESTING"] = True
    http = app.test_client()
    assert http.get("/api/health").status_code == 200
    body = http.get("/api/settings").get_json()
    assert isinstance(body.get("settings_error"), str) and body["settings_error"]


def test_config_path_injection(tmp_path):
    cfg = tmp_path / "cfg" / "settings.json"
    data = tmp_path / "data"
    cfg.parent.mkdir(parents=True)
    from anime_tracker.settings import save_settings
    save_settings(cfg, Settings(roots=[Root(path=str(tmp_path), kind="ongoing")], open_browser=False))
    app = app_module.create_app(config_path=cfg, data_dir=data, client=FakeClient(),
                                launcher=RecordingLauncher(), trash=_trash(tmp_path))
    app.config["TESTING"] = True
    http = app.test_client()
    body = http.get("/api/settings").get_json()
    assert body["open_browser"] is False
    assert body["data_dir"] == str(data)


def test_launcher_lookup_error_is_502_not_500(library_client):
    http, _fake, key = library_client
    services = _services(http)
    services.settings.player_preset = "custom"
    services.settings.player_custom_path = None
    resp = http.post("/api/play", json={"key": key, "item_index": 0})
    assert resp.status_code == 502
    assert resp.get_json()["error"]


def test_watched_rejects_bool_and_non_int(library_client):
    http, _fake, key = library_client
    assert http.post("/api/watched", json={"key": key, "count": True}).status_code == 400
    assert http.post("/api/watched", json={"key": key, "count": "2"}).status_code == 400
    assert http.post("/api/watched", json={"key": key}).status_code == 400


# ---------------------------------------------------------------------------
# Fix round 1 (review findings)
# ---------------------------------------------------------------------------


def test_play_response_has_no_argv_leak(library_client, launcher):
    http, _fake, key = library_client
    services = _services(http)
    services.settings.player_preset = "custom"
    services.settings.player_custom_path = "/fake/player/player bin"
    resp = http.post("/api/play", json={"key": key, "item_index": 0})
    assert resp.status_code == 200
    body = resp.get_json()
    assert "argv" not in body
    assert "/fake/player/player bin" not in resp.get_data(as_text=True)
    assert body["ok"] is True
    assert body["key"] == key
    assert body["item_index"] == 0
    # The launcher still received the full argv internally.
    assert launcher.calls and launcher.calls[0][0] == "/fake/player/player bin"


def test_open_folder_response_has_no_argv_leak(library_client, launcher):
    http, _fake, key = library_client
    services = _services(http)
    services.settings.file_manager_preset = "custom"
    services.settings.file_manager_custom_path = "/fake/fm"
    resp = http.post("/api/open-folder", json={"key": key, "item_index": 0})
    assert resp.status_code == 200
    body = resp.get_json()
    assert "argv" not in body
    assert body["ok"] is True
    assert launcher.calls


def test_play_missing_index_400(library_client):
    http, _fake, key = library_client
    resp = http.post("/api/play", json={"key": key})
    assert resp.status_code == 400
    assert resp.get_json()["error"]


@pytest.mark.parametrize("bad_index", ["0", True, False, 1.5, [0], {"i": 0}])
def test_play_non_integer_index_400(library_client, bad_index):
    http, _fake, key = library_client
    resp = http.post("/api/play", json={"key": key, "item_index": bad_index})
    assert resp.status_code == 400
    assert "error" in resp.get_json()


@pytest.mark.parametrize("bad_index", [-1, 2, 99])
def test_play_out_of_range_index_404(library_client, bad_index):
    http, _fake, key = library_client
    resp = http.post("/api/play", json={"key": key, "item_index": bad_index})
    assert resp.status_code == 404
    assert "error" in resp.get_json()


@pytest.mark.parametrize("bad_index", ["0", True, 1.5])
def test_open_folder_bad_index_types_400(library_client, bad_index):
    http, _fake, key = library_client
    resp = http.post("/api/open-folder", json={"key": key, "item_index": bad_index})
    assert resp.status_code == 400
    assert "error" in resp.get_json()


@pytest.mark.parametrize("bad_index", [-1, 99])
def test_open_folder_out_of_range_404(library_client, bad_index):
    http, _fake, key = library_client
    resp = http.post("/api/open-folder", json={"key": key, "item_index": bad_index})
    assert resp.status_code == 404


def test_stale_index_after_cache_refresh_clean_4xx(library_client, completed_root):
    """Index seen via /api/show, then the cache refreshes to fewer items:
    play with the now-stale index must be a clean 4xx, not a 500/wrong file."""
    http, _fake, key = library_client
    services = _services(http)
    services.settings.player_preset = "custom"
    services.settings.player_custom_path = "/fake/player"
    show = http.get("/api/show", query_string={"key": key}).get_json()
    assert len(show["items"]) == 2
    # Remove episode 2 from disk and force re-discovery (cache refresh).
    (completed_root / "Show A" / EP2).unlink()
    services.invalidate()
    resp = http.post("/api/play", json={"key": key, "item_index": 1})
    assert resp.status_code == 404
    assert "error" in resp.get_json()
    # And index 0 still resolves against the refreshed cache entry.
    resp = http.post("/api/play", json={"key": key, "item_index": 0})
    assert resp.status_code == 200


def test_put_settings_mixed_valid_invalid_leaves_everything_unchanged(client, app_dirs):
    http, _fake = client
    assert http.put("/api/settings", json={"name_mode": "romaji"}).status_code == 200
    settings_path = app_dirs["config"] / "settings.json"
    before_text = settings_path.read_text(encoding="utf-8")
    before = http.get("/api/settings").get_json()
    # Valid field + invalid field in one payload: nothing may change.
    resp = http.put(
        "/api/settings",
        json={"open_browser": False, "name_mode": "bogus"},
    )
    assert resp.status_code == 400
    assert settings_path.read_text(encoding="utf-8") == before_text
    after = http.get("/api/settings").get_json()
    assert after["open_browser"] == before["open_browser"] is True
    assert after["name_mode"] == "romaji"


def test_put_settings_rejects_coercion_traps_and_bad_presets(client, app_dirs):
    http, _fake = client
    assert http.put("/api/settings", json={"player_preset": "bogus-preset"}).status_code == 400
    assert http.put("/api/settings", json={"open_browser": "false"}).status_code == 400
    assert http.put("/api/settings", json={"open_browser": 0}).status_code == 400
    assert http.put("/api/settings", json={"player_custom_path": 42}).status_code == 400
    assert http.put("/api/settings", json={"file_manager_preset": ["x"]}).status_code == 400
    # Valid preset ids and null resets still work.
    resp = http.put("/api/settings", json={"player_preset": "vlc", "player_custom_path": None})
    assert resp.status_code == 200
    assert resp.get_json()["player_preset"] == "vlc"
    resp = http.put("/api/settings", json={"player_preset": None})
    assert resp.get_json()["player_preset"] == "auto"


def test_history_payloads_strip_raw_key(library_client):
    http, _fake, key = library_client
    http.post("/api/watched", json={"key": key, "count": 1})
    show = http.get("/api/show", query_string={"key": key}).get_json()
    assert show["history"]
    assert all("key" not in rec for rec in show["history"])
    assert show["history"][0]["to"] == 1
    hist = http.get("/api/history", query_string={"key": key}).get_json()
    assert all("key" not in rec for rec in hist["entries"])


# ---------------------------------------------------------------------------
# Fix round 1: entry_view synopsis/airing fields, manual un-finish,
# open-app-dir
# ---------------------------------------------------------------------------


def test_entry_view_description_and_next_airing(library_client):
    http, fake, key = library_client
    fake.by_id[1] = metadata.AniListEntry(
        anilist_id=1,
        title_romaji="Show A",
        title_english="Show A EN",
        score=82.0,
        year=2024,
        status="RELEASING",
        total_episodes=12,
        description="A synopsis with <markup> & entities.",
        next_airing_at=1797000000,
        cover_url=None,
    )
    pin_show_a(http, fake, key)
    entry = http.get("/api/library").get_json()["entries"][0]
    assert entry["description"] == "A synopsis with <markup> & entities."
    assert entry["next_airing_at"] == 1797000000
    show = http.get("/api/show", query_string={"key": key}).get_json()
    assert show["description"] == "A synopsis with <markup> & entities."
    assert show["next_airing_at"] == 1797000000


def test_entry_view_description_and_next_airing_none_without_meta(library_client):
    http, _fake, _key = library_client
    entry = http.get("/api/library").get_json()["entries"][0]
    assert entry["description"] is None
    assert entry["next_airing_at"] is None


def test_manual_unfinish_via_finish_route(library_client):
    http, _fake, _key = library_client
    resp = http.post("/api/finish-add", json={"url_or_id": 1})
    assert resp.status_code == 200, resp.get_json()
    finished = http.get("/api/library").get_json()["finished"]
    assert any(f["key"] == "manual:1" and f["finished"] for f in finished)

    resp = http.post("/api/finish", json={"key": "manual:1", "finished": False})
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert body["finished"] is False
    assert body["finished_at"] is None
    assert body["total"] is None
    assert body["rewatches"] == 0
    finished = http.get("/api/library").get_json()["finished"]
    assert [f for f in finished if f["key"] == "manual:1"] == []


def test_manual_mark_finished_true_is_400(library_client):
    http, _fake, _key = library_client
    resp = http.post("/api/finish", json={"key": "manual:1", "finished": True})
    assert resp.status_code == 400
    assert "AniList URL" in resp.get_json()["error"]


def test_manual_unfinish_unknown_wellformed_key_succeeds(library_client):
    # Append-only log semantics: unmarking a well-formed manual key that
    # was never added records an unfinished event and succeeds.
    http, _fake, _key = library_client
    resp = http.post("/api/finish", json={"key": "manual:99", "finished": False})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["finished"] is False


@pytest.mark.parametrize("bad_key", ["manual:abc", "manual:", "manual:0", "manual:-3"])
def test_manual_bad_shape_keys_400(library_client, bad_key):
    http, _fake, _key = library_client
    resp = http.post("/api/finish", json={"key": bad_key, "finished": False})
    assert resp.status_code == 400
    assert resp.get_json()["error"]


def test_finish_unknown_garbage_key_still_404(client):
    http, _fake = client
    resp = http.post("/api/finish", json={"key": "/no/such/entry", "finished": False})
    assert resp.status_code == 404


def test_unfinish_ghost_finished_key_without_live_entry(library_client, tmp_path):
    http, _fake, _key = library_client
    services = _services(http)
    ghost_key = str(tmp_path / "gone" / "Ghost Show")
    tracking.mark_finished(
        services.finished_path, ghost_key, name="Ghost Show", total=3, watched=3
    )
    assert [f["key"] for f in http.get("/api/library").get_json()["finished"]] == [ghost_key]
    resp = http.post("/api/finish", json={"key": ghost_key, "finished": False})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["finished"] is False
    assert http.get("/api/library").get_json()["finished"] == []


def test_ghost_key_cannot_be_marked_finished(library_client, tmp_path):
    http, _fake, _key = library_client
    services = _services(http)
    ghost_key = str(tmp_path / "gone" / "Ghost Show")
    tracking.mark_finished(
        services.finished_path, ghost_key, name="Ghost Show", total=3, watched=3
    )
    resp = http.post("/api/finish", json={"key": ghost_key, "finished": True})
    assert resp.status_code == 404, resp.get_json()


def test_open_app_dir_launches_file_manager(client, launcher, app_dirs):
    http, _fake = client
    services = _services(http)
    services.settings.file_manager_preset = "custom"
    services.settings.file_manager_custom_path = "/fake/fm"
    resp = http.post("/api/open-app-dir", json={"which": "data"})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json() == {"ok": True, "which": "data"}
    assert launcher.calls[-1] == ["/fake/fm", str(app_dirs["data"])]
    # No argv / absolute path leak in the response body.
    assert str(app_dirs["data"]) not in resp.get_data(as_text=True)
    assert "argv" not in resp.get_json()
    resp = http.post("/api/open-app-dir", json={"which": "config"})
    assert resp.status_code == 200
    assert launcher.calls[-1] == ["/fake/fm", str(app_dirs["config"])]


def test_open_app_dir_bad_which_400(client):
    http, _fake = client
    for bad in ("bogus", "", 3, ["data"], None):
        body = {} if bad is None else {"which": bad}
        resp = http.post("/api/open-app-dir", json=body) if bad is not None else http.post("/api/open-app-dir", json={"which": None})
        assert resp.status_code == 400, (bad, resp.get_json())


def test_error_messages_do_not_embed_absolute_paths(library_client, completed_root):
    http, _fake, key = library_client
    # Picker 404 for a nonexistent folder: generic message.
    resp = http.get("/api/picker", query_string={"path": str(completed_root / "missing")})
    assert resp.status_code == 404
    assert str(completed_root) not in resp.get_json()["error"]
    # Open-url with junk query/key types: generic, no echo of the query.
    resp = http.post("/api/open-url", json={"kind": "bogus", "query": str(completed_root)})
    assert resp.status_code == 400
    assert str(completed_root) not in resp.get_json()["error"]


# ---------------------------------------------------------------------------
# Final fix round: Host-header validation, corrupt JSONL, manual keys
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/api/health", "/"])
def test_non_loopback_host_rejected_403(client, path):
    http, _fake = client
    resp = http.get(path, headers={"Host": "evil.example.com"})
    assert resp.status_code == 403
    assert resp.get_json()["error"]


def test_non_loopback_host_rejected_on_post(client):
    http, _fake = client
    resp = http.post(
        "/api/fav", json={"key": "/whatever"}, headers={"Host": "evil.example.com"}
    )
    assert resp.status_code == 403
    assert resp.get_json()["error"]


def test_empty_host_rejected_403(client):
    http, _fake = client
    resp = http.get("/api/health", headers={"Host": ""})
    assert resp.status_code == 403
    assert resp.get_json()["error"]


@pytest.mark.parametrize(
    "host", ["localhost", "localhost:8765", "127.0.0.1", "127.0.0.1:8765", "[::1]:8765", "[::1]"]
)
def test_loopback_hosts_allowed(client, host):
    http, _fake = client
    resp = http.get("/api/health", headers={"Host": host})
    assert resp.status_code == 200, host


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example.com"},
        {"Origin": "http://localhost:3000"},  # another app on this computer
        {"Origin": "https://localhost"},
        {"Origin": "null"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
    ],
)
def test_change_request_from_another_page_rejected(library_client, headers):
    http, _fake, key = library_client
    resp = http.post("/api/watched", json={"key": key, "count": 1}, headers=headers)
    assert resp.status_code == 403
    assert resp.get_json()["error"]
    assert http.get("/api/library").get_json()["entries"][0]["watched"] == 0


def test_settings_change_from_another_page_rejected(client):
    http, _fake = client
    resp = http.put(
        "/api/settings", json={}, headers={"Origin": "https://evil.example.com"}
    )
    assert resp.status_code == 403


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1:8765", "[::1]:8765"])
def test_change_request_from_own_page_allowed(library_client, host):
    http, _fake, key = library_client
    resp = http.post(
        "/api/watched",
        json={"key": key, "count": 1},
        headers={
            "Host": host,
            "Origin": f"http://{host}",
            "Sec-Fetch-Site": "same-origin",
        },
    )
    assert resp.status_code == 200, resp.get_json()


def test_link_from_another_page_still_opens_app(client):
    http, _fake = client
    resp = http.get("/", headers={"Sec-Fetch-Site": "cross-site"})
    assert resp.status_code == 200


def test_corrupt_finished_jsonl_still_serves_library(library_client):
    http, _fake, _key = library_client
    services = _services(http)
    services.finished_path.parent.mkdir(parents=True, exist_ok=True)
    services.finished_path.write_text(
        '{"key": "manual:1", "name": "X", "kind": "finished", "total": 2, "ts": 1.0}\n'
        '{"key": "manual:1", "kind": "finis\n'  # torn line
        "not json at all\n",
        encoding="utf-8",
    )
    resp = http.get("/api/library")
    assert resp.status_code == 200
    finished = resp.get_json()["finished"]
    assert any(f["key"] == "manual:1" for f in finished)


def test_manual_unfinish_canonicalizes_underscore_key(library_client):
    http, fake, _key = library_client
    fake.by_id[123] = meta(123, romaji="Show 123")
    resp = http.post("/api/finish-add", json={"url_or_id": 123})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["key"] == "manual:123"
    finished = http.get("/api/library").get_json()["finished"]
    assert any(f["key"] == "manual:123" for f in finished)

    # int("1_23") == 123, but the raw key is not the canonical log key.
    resp = http.post("/api/finish", json={"key": "manual:1_23", "finished": False})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["finished"] is False
    finished = http.get("/api/library").get_json()["finished"]
    assert [f for f in finished if f["key"] == "manual:123"] == []


# ---------------------------------------------------------------------------
# latest_downloaded (highest episode number on disk)
# ---------------------------------------------------------------------------


def test_latest_downloaded_contiguous(library_client):
    http, _fake, _key = library_client
    entry = http.get("/api/library").get_json()["entries"][0]
    assert entry["available"] == 2
    assert entry["latest_downloaded"] == 2


def test_latest_downloaded_gap_beats_count(client, tmp_path, make_files):
    http, _fake = client
    root = tmp_path / "Ongoing"
    make_files(root, "Gap Show/Gap Show - 01.mkv", "Gap Show/Gap Show - 02.mkv",
               "Gap Show/Gap Show - 04.mkv")
    resp = http.post("/api/roots", json={"path": str(root), "kind": "ongoing"})
    assert resp.status_code == 200, resp.get_json()
    entry = http.get("/api/library").get_json()["entries"][0]
    assert entry["available"] == 3
    assert entry["latest_downloaded"] == 4


def test_latest_downloaded_none_without_episode_numbers(client, tmp_path, make_bdmv):
    http, _fake = client
    root = tmp_path / "Discs"
    make_bdmv(root / "Disc Show")
    resp = http.post("/api/roots", json={"path": str(root), "kind": "completed"})
    assert resp.status_code == 200, resp.get_json()
    entry = http.get("/api/library").get_json()["entries"][0]
    assert entry["available"] == 1
    assert entry["latest_downloaded"] is None


def test_latest_downloaded_ignores_unnumbered_items(client, tmp_path, make_files, make_bdmv):
    http, _fake = client
    root = tmp_path / "Mixed"
    make_bdmv(root / "Mixed Show" / "Disc")
    make_files(root, "Mixed Show/Mixed Show - 07.mkv")
    resp = http.post("/api/roots", json={"path": str(root), "kind": "ongoing"})
    assert resp.status_code == 200, resp.get_json()
    entry = http.get("/api/library").get_json()["entries"][0]
    assert entry["available"] == 2
    assert entry["latest_downloaded"] == 7


# ---------------------------------------------------------------------------
# automatic refresh, damaged files, next episode
# ---------------------------------------------------------------------------


def _wait_for_sync(http):
    deadline = time.time() + 10
    while time.time() < deadline:
        status = http.get("/api/sync").get_json()
        if not status["syncing"]:
            return status
        time.sleep(0.02)
    raise AssertionError("sync did not finish")


def test_stale_refresh_fetches_new_folder_then_waits(library_client):
    http, fake, _key = library_client
    assert http.post("/api/refresh", json={"stale_only": True}).get_json()["started"] is True
    _wait_for_sync(http)
    assert http.get("/api/library").get_json()["entries"][0]["total"] == 2
    # Still lacks a cover, so it is not fresh, but was tried within the hour.
    calls = len(fake.search_calls) + len(fake.bulk_calls)
    body = http.post("/api/refresh", json={"stale_only": True}).get_json()
    assert body["started"] is False and body["syncing"] is False
    attempts = _services(http).sync_attempts
    for key in attempts:
        attempts[key] -= metadata.TTL_FAILURE
    assert http.post("/api/refresh", json={"stale_only": True}).get_json()["started"] is True
    _wait_for_sync(http)
    assert len(fake.search_calls) + len(fake.bulk_calls) > calls


def test_stale_refresh_leaves_fresh_details_alone(library_client):
    http, _fake, key = library_client
    services = _services(http)
    entry = meta()
    entry.cover_url = "https://x/1.jpg"
    services.covers_dir.mkdir(parents=True, exist_ok=True)
    (services.covers_dir / "1.jpg").write_bytes(b"x")
    services.meta_store.set_pin(key, 1, entry)
    assert http.post("/api/refresh", json={"stale_only": True}).get_json()["started"] is False


def test_full_refresh_during_a_partial_one_runs_afterwards(library_client, monkeypatch):
    http, _fake, _key = library_client
    release = threading.Event()
    runs = []

    def slow_sync(client, store, pairs, **kwargs):
        runs.append(len(pairs))
        assert release.wait(10)
        return {"done": len(pairs), "total": len(pairs), "failed": 0, "error": ""}

    monkeypatch.setattr(metadata, "sync_all", slow_sync)
    http.post("/api/refresh", json={"stale_only": True})
    assert http.post("/api/refresh", json={}).get_json()["started"] is False
    release.set()
    _wait_for_sync(http)
    assert runs == [1, 1]


def test_sync_status_reports_failures(library_client, monkeypatch):
    http, fake, _key = library_client
    fake.search_results = []
    fake.last_error = "Could not reach AniList."
    http.post("/api/refresh", json={})
    status = _wait_for_sync(http)
    assert (status["failed"], status["error"]) == (1, "Could not reach AniList.")

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(metadata, "sync_all", broken)
    http.post("/api/refresh", json={})
    assert _wait_for_sync(http)["failed"] == 1


def test_refresh_one_reports_failure_and_missing_match(library_client):
    http, fake, key = library_client
    fake.search_results = []
    resp = http.post("/api/refresh-one", json={"key": key})
    assert resp.status_code == 200 and resp.get_json()["matched"] is False
    fake.last_error = "Could not reach AniList."
    resp = http.post("/api/refresh-one", json={"key": key})
    assert resp.status_code == 502
    assert "Could not reach AniList." in resp.get_json()["error"]


@pytest.mark.parametrize("name", ["favorites.json", "meta.json", "flags.json"])
def test_damaged_state_file_warns_but_serves_library(library_client, name):
    http, _fake, key = library_client
    assert http.get("/api/library").get_json()["warnings"] == []
    data_dir = _services(http).data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / name).write_text("{bad", encoding="utf-8")
    body = http.get("/api/library").get_json()
    assert len(body["entries"]) == 1
    assert len(body["warnings"]) == 1 and f"{name}.damaged" in body["warnings"][0]
    assert http.get("/api/show", query_string={"key": key}).status_code == 200


def test_next_index_plays_the_next_unwatched_episode(library_client, launcher):
    http, _fake, key = library_client
    http.post("/api/watched", json={"key": key, "count": 1})
    entry = http.get("/api/library").get_json()["entries"][0]
    assert (entry["next_on_disk"], entry["next_index"]) == (2, 1)
    assert entry["numbers"][entry["next_index"]] == entry["next_on_disk"]
    http.put("/api/settings", json={"player_preset": "custom", "player_custom_path": sys.executable})
    resp = http.post("/api/play", json={"key": key, "item_index": entry["next_index"]})
    assert resp.status_code == 200
    assert launcher.calls[-1][-1].endswith(EP2)
    http.post("/api/watched", json={"key": key, "count": 2})
    entry = http.get("/api/library").get_json()["entries"][0]
    assert entry["next_on_disk"] is None and entry["next_index"] is None


def test_flags_set_clear_and_follow_a_move(library_client, tmp_path):
    http, _fake, key = library_client
    entry = http.get("/api/library").get_json()["entries"][0]
    assert entry["on_hold"] is False and entry["hide_missing"] is False
    for name in ("on_hold", "hide_missing"):
        assert http.post("/api/flag", json={"key": key, "name": name, "value": True}).status_code == 200
    http.post("/api/flag", json={"key": key, "name": "hide_missing", "value": False})
    other = tmp_path / "Ongoing"
    other.mkdir()
    http.post("/api/roots", json={"path": str(other), "kind": "ongoing"})
    assert http.post("/api/move", json={"key": key, "dest_root": str(other)}).status_code == 200
    entry = http.get("/api/library").get_json()["entries"][0]
    assert entry["key"] != key
    assert entry["on_hold"] is True and entry["hide_missing"] is False


@pytest.mark.parametrize("change", [{"name": "nope"}, {"name": ["on_hold"]}, {"value": "true"}, {"value": None}])
def test_flag_rejects_bad_input(library_client, change):
    http, _fake, key = library_client
    body = {"key": key, "name": "on_hold", "value": True, **change}
    assert http.post("/api/flag", json=body).status_code == 400


def test_damaged_flags_file_is_set_aside(library_client):
    http, _fake, key = library_client
    path = _services(http).flags_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{bad", encoding="utf-8")
    assert http.post("/api/flag", json={"key": key, "name": "on_hold", "value": True}).status_code == 200
    assert http.get("/api/library").get_json()["entries"][0]["on_hold"] is True
    assert path.with_name("flags.json.damaged").read_text(encoding="utf-8") == "{bad"


def test_library_reports_size_and_missing(library_client, completed_root):
    http, _fake, _key = library_client
    (completed_root / "Show A" / EP1).write_bytes(b"x" * 1500)
    (completed_root / "Show A" / "Show A - 04.mkv").write_bytes(b"x" * 500)
    _services(http).invalidate()
    entry = http.get("/api/library").get_json()["entries"][0]
    assert entry["size"] == 2000
    assert entry["missing"] == [3]


def test_resume_setting_round_trips(library_client):
    http, _fake, _key = library_client
    assert http.get("/api/settings").get_json()["resume_playback"] is True
    assert http.put("/api/settings", json={"resume_playback": False}).get_json()["resume_playback"] is False
    assert http.put("/api/settings", json={"resume_playback": "no"}).status_code == 400


def test_show_lists_related_and_time_left(library_client, completed_root, make_files):
    http, _fake, key = library_client
    make_files(completed_root, "Show B/Show B - 01.mkv")
    services = _services(http)
    services.invalidate()
    keys = {e["name"]: e["key"] for e in http.get("/api/library").get_json()["entries"]}
    first = meta(1, total=12)
    first.duration = 24
    first.relations = [
        {"type": "SEQUEL", "anilist_id": 2, "title_romaji": "B2", "title_english": "B2 EN", "format": "TV"},
        {"type": "SEQUEL", "anilist_id": 3, "title_romaji": "C", "title_english": "C EN", "format": "MOVIE"},
    ]
    services.meta_store.set_pin(key, 1, first)
    services.meta_store.set_pin(keys["Show B"], 2, meta(2))

    show = http.get("/api/show", query_string={"key": key}).get_json()
    assert show["minutes_left"] == 12 * 24
    assert show["related"] == [
        {"type": "SEQUEL", "format": "TV", "title": "Show B", "key": keys["Show B"]},
        {"type": "SEQUEL", "format": "MOVIE", "title": "C", "key": None},
    ]
    http.post("/api/watched", json={"key": key, "count": 11})
    assert http.get("/api/show", query_string={"key": key}).get_json()["minutes_left"] == 24
    # No episode length: unknown, not zero.
    other = http.get("/api/show", query_string={"key": keys["Show B"]}).get_json()
    assert other["minutes_left"] is None and other["related"] == []


# ---------------------------------------------------------------------------
# Later folder: season folders
# ---------------------------------------------------------------------------


@pytest.fixture()
def later(library_client, tmp_path):
    """Show A (Fall 2024) in Completed, and an empty Later folder."""
    http, fake, key = library_client
    fake.by_id[1] = meta(season="FALL")
    pin_show_a(http, fake, key)
    root = tmp_path / "Later"
    root.mkdir()
    assert http.post("/api/roots", json={"path": str(root), "kind": "later"}).status_code == 200
    return http, key, root


def _save_details(http, path, **kwargs):
    _services(http).meta_store.put(
        tracking.entry_key(path),
        {"pinned_id": None, "meta": meta(**kwargs).to_dict(), "fetched_at": time.time()},
    )


def test_move_to_later_and_back_keeps_everything(later, completed_root):
    http, key, root = later
    http.post("/api/watched", json={"key": key, "count": 1})
    http.post("/api/fav", json={"key": key})
    http.post("/api/flag", json={"key": key, "name": "on_hold", "value": True})
    http.post("/api/finish", json={"key": key, "finished": True})

    reply = http.post("/api/move", json={"key": key, "dest_root": str(root)}).get_json()
    assert reply["folder"] == "Fall 2024"
    assert (root / "Fall 2024" / "Show A" / "1.txt").is_file()
    entry = http.get("/api/library").get_json()["entries"][0]
    assert (entry["key"], entry["root_kind"], entry["needs_sorting"]) == (reply["key"], "later", False)

    back = http.post("/api/move", json={"key": reply["key"], "dest_root": str(completed_root)}).get_json()
    assert (back["key"], back["folder"]) == (key, None)
    assert list(root.iterdir()) == []  # the empty season folder is gone
    entry = http.get("/api/library").get_json()["entries"][0]
    assert (entry["watched"], entry["favorite"], entry["on_hold"], entry["finished"]) == (1, True, True, True)
    assert entry["season"] == "Fall 2024"
    assert _services(http).meta_store.pinned_id(key) == 1
    assert {r["key"] for r in tracking.read_history(_services(http).history_path)} == {key}


def test_move_to_later_collision_leaves_everything(later, completed_root, make_files):
    http, key, root = later
    make_files(root, f"Fall 2024/Show A/{EP1}")
    assert http.post("/api/move", json={"key": key, "dest_root": str(root)}).status_code == 400
    assert (completed_root / "Show A" / EP1).is_file()


def test_move_to_later_with_damaged_details_goes_directly_in(later):
    http, key, root = later
    _services(http).meta_path.write_text("{not json")
    reply = http.post("/api/move", json={"key": key, "dest_root": str(root)}).get_json()
    assert reply["folder"] is None
    assert (root / "Show A" / EP1).is_file()


def test_sort_later_sorts_loose_shows_and_names_failures(later, make_files):
    http, _key, root = later
    make_files(root, "B/B - 01.mkv", "C/C - 01.mkv", "Fall 2024/C/C - 01.mkv",
               "No Details/x - 01.mkv", "Maybe/E/E - 01.mkv")
    for name in ("B", "C", "Maybe/E"):
        _save_details(http, root / name, season="FALL")
    _services(http).invalidate()
    entries = http.get("/api/library").get_json()["entries"]
    assert sorted(e["name"] for e in entries if e["needs_sorting"]) == ["B", "C"]
    old_key = tracking.entry_key(root / "B")
    assert http.post("/api/watched", json={"key": old_key, "count": 1}).status_code == 200
    assert http.post("/api/fav", json={"key": old_key}).status_code == 200

    foreign = http.post("/api/sort-later", headers={"Origin": "http://evil.example"})
    assert foreign.status_code == 403
    assert (root / "B").is_dir()

    reply = http.post("/api/sort-later").get_json()
    assert reply["sorted"] == 1
    assert [f["name"] for f in reply["failed"]] == ["C"]
    assert (root / "Fall 2024" / "B" / "B - 01.mkv").is_file()
    for untouched in ("C", "No Details", "Maybe/E"):
        assert (root / untouched).is_dir()
    new_key = tracking.entry_key(root / "Fall 2024" / "B")
    entries = http.get("/api/library").get_json()["entries"]
    moved = next(e for e in entries if e["key"] == new_key)
    assert (moved["watched"], moved["favorite"]) == (1, True)


@pytest.mark.parametrize("source, dest", [("ongoing", "later"), ("later", "ongoing")])
def test_move_that_would_lose_the_show_name_is_refused(later, tmp_path, make_files, source, dest):
    http, _key, later_root = later
    ongoing = tmp_path / "Ongoing"
    ongoing.mkdir()
    http.post("/api/roots", json={"path": str(ongoing), "kind": "ongoing"})
    roots = {"ongoing": ongoing, "later": later_root}
    make_files(roots[source], "Frieren/Season 1/x - 01.mkv")
    _services(http).invalidate()
    key = tracking.entry_key(roots[source] / "Frieren" / "Season 1")

    resp = http.post("/api/move", json={"key": key, "dest_root": str(roots[dest])})
    assert resp.status_code == 400
    error = resp.get_json()["error"]
    assert "Season 1" in error and "Frieren" in error and "ename" in error
    assert http.get("/api/show", query_string={"key": key}).status_code == 200
    assert (roots[source] / "Frieren" / "Season 1" / "x - 01.mkv").is_file()


@pytest.mark.parametrize("folder, source, dest", [
    ("Maybe/Show A2", "ongoing", "later"),
    ("Fall 2024/Season 1", "later", "ongoing"),
    ("Season 1", "ongoing", "later"),
    ("Frieren/Season 1", "ongoing", "completed"),
])
def test_moves_that_keep_working_for_subfolders(later, completed_root, tmp_path, make_files, folder, source, dest):
    http, _key, later_root = later
    ongoing = tmp_path / "Ongoing"
    ongoing.mkdir()
    http.post("/api/roots", json={"path": str(ongoing), "kind": "ongoing"})
    roots = {"ongoing": ongoing, "later": later_root, "completed": completed_root}
    make_files(roots[source], f"{folder}/x - 01.mkv")
    _services(http).invalidate()
    key = tracking.entry_key(roots[source] / folder)

    resp = http.post("/api/move", json={"key": key, "dest_root": str(roots[dest])})
    assert resp.status_code == 200, resp.get_json()


@pytest.mark.parametrize("season, status", [(None, 400), ("FALL", 200)])
def test_move_season_named_show_to_later_stays_listed(later, completed_root, make_files, season, status):
    http, _key, root = later
    make_files(completed_root, "Fall 2024/x - 01.mkv")
    _save_details(http, completed_root / "Fall 2024", season=season)
    _services(http).invalidate()
    key = tracking.entry_key(completed_root / "Fall 2024")

    assert http.post("/api/move", json={"key": key, "dest_root": str(root)}).status_code == status
    entries = http.get("/api/library").get_json()["entries"]
    assert "Fall 2024" in [e["name"] for e in entries]


def test_later_tab_and_folder_type_present(client):
    http, _fake = client
    page = http.get("/").get_data(as_text=True)
    assert page.index('data-tab="ongoing"') < page.index('data-tab="later" hidden') < page.index('data-tab="completed"')
    assert "kind-later" in http.get("/static/app.js").get_data(as_text=True)


def test_move_to_later_controls_present(client):
    http, _fake = client
    script = http.get("/static/app.js").get_data(as_text=True)
    for part in ("card-move", "Move to Later", "Move to Ongoing", "/api/sort-later"):
        assert part in script
