/* Anime Tracker SPA — vanilla JS, no framework, no build step.
   Consumes the Task 8 JSON contract exactly. Every server/user string
   rendered into HTML passes through esc() first. */
(function () {
  "use strict";

  // ---------- helpers ----------
  function esc(value) {
    if (value === null || value === undefined) return "";
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/\"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeDescriptionHtml(description) {
    if (description === null || description === undefined || description === "") return "";

    var allowedTags = { BR: true, I: true, B: true, EM: true, STRONG: true };
    var droppedTags = {
      SCRIPT: true, STYLE: true, IFRAME: true, OBJECT: true,
      EMBED: true, SVG: true, MATH: true
    };
    var template = document.createElement("template");
    template.innerHTML = String(description);

    function renderNode(node) {
      if (node.nodeType === Node.TEXT_NODE) return esc(node.nodeValue);
      if (node.nodeType !== Node.ELEMENT_NODE) return "";

      var tag = node.tagName;
      if (droppedTags[tag]) return "";

      var children = "";
      node.childNodes.forEach(function (child) { children += renderNode(child); });
      if (tag === "BR") return "<br>";
      if (allowedTags[tag]) {
        var safeTag = tag.toLowerCase();
        return "<" + safeTag + ">" + children + "</" + safeTag + ">";
      }
      return children;
    }

    var result = "";
    template.content.childNodes.forEach(function (child) { result += renderNode(child); });
    return result;
  }

  function $(selector, root) {
    return (root || document).querySelector(selector);
  }

  async function api(path, options) {
    var opts = options || {};
    opts.headers = Object.assign({ "Content-Type": "application/json" }, opts.headers || {});
    if (opts.body && typeof opts.body !== "string") opts.body = JSON.stringify(opts.body);
    var resp = await fetch(path, opts);
    var data = null;
    try { data = await resp.json(); } catch (e) { data = null; }
    if (!resp.ok) {
      var message = (data && data.error) || ("Request failed (" + resp.status + ").");
      var err = new Error(message);
      err.status = resp.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  var toastTimer = null;
  function toast(message, isError) {
    var el = $("#toast");
    el.textContent = message || "";
    el.className = isError ? "toast error" : "toast";
    if (toastTimer) clearTimeout(toastTimer);
    if (message) {
      toastTimer = setTimeout(function () { el.textContent = ""; }, 6000);
    }
  }
  function toastError(err) {
    toast(err && err.message ? err.message : "Something went wrong.", true);
  }

  function fmtDate(ts) {
    if (ts === null || ts === undefined) return "";
    var d = new Date(Number(ts) * 1000);
    if (isNaN(d.getTime())) return "";
    return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
  }
  function fmtDateTime(ts) {
    if (ts === null || ts === undefined) return "";
    var d = new Date(Number(ts) * 1000);
    if (isNaN(d.getTime())) return "";
    return d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  }
  function fmtSize(bytes) {
    if (bytes === null || bytes === undefined) return "";
    var n = Number(bytes);
    if (isNaN(n)) return "";
    if (n >= 1099511627776) return (n / 1099511627776).toFixed(2) + " TB";
    if (n >= 1073741824) return (n / 1073741824).toFixed(1) + " GB";
    if (n >= 1048576) return (n / 1048576).toFixed(0) + " MB";
    if (n >= 1024) return (n / 1024).toFixed(0) + " KB";
    return n + " B";
  }
  function fmtScore(score) {
    if (score === null || score === undefined) return "";
    var n = Number(score);
    return isNaN(n) ? "" : n.toFixed(1);
  }
  function initialOf(title) {
    var t = String(title || "?").trim();
    return t ? t.charAt(0).toUpperCase() : "?";
  }

  // ---------- remembered sort ----------
  // Storage can be blocked by the browser; the sort then just resets.
  function savedSort() {
    try {
      var saved = JSON.parse(localStorage.getItem("sort")) || {};
      var known = Array.prototype.some.call($("#sort-select").options, function (o) {
        return o.value === saved.by;
      });
      return { by: known ? saved.by : "title", dir: saved.dir === -1 ? -1 : 1 };
    } catch (e) { return { by: "title", dir: 1 }; }
  }
  function saveSort() {
    try {
      localStorage.setItem("sort", JSON.stringify({ by: state.sort, dir: state.sortDir }));
    } catch (e) { /* see above */ }
  }

  // ---------- state ----------
  var initialSort = savedSort();
  var state = {
    roots: [],
    entries: [],
    finished: [],
    tab: "all",
    query: "",
    sort: initialSort.by,
    sortDir: initialSort.dir, // 1 asc, -1 desc
    nameMode: "folder",
    lastWatchedByName: {}, // name -> newest ts, from /api/history
    selectedKey: null, // keyboard selection in the grid
    detailKey: null,
    detail: null,
    deleteTicks: {}, // tickKey(item) -> true, for the open show only
    version: null,
    setupRoots: [], // roots added during the setup wizard
    pickerContext: null, // {onAdd(root), container} while a picker is mounted
  };

  var NAME_MODES = ["folder", "english", "romaji"];
  var NAME_MODE_LABELS = { folder: "folder", english: "English", romaji: "romaji" };

  var PLAYER_PRESETS = [
    ["auto", "Auto-detect"],
    ["mpv", "mpv"],
    ["vlc", "VLC media player"],
    ["mpc-hc", "MPC-HC"],
    ["mpc-be", "MPC-BE"],
    ["potplayer", "PotPlayer"],
    ["smplayer", "SMPlayer"],
    ["haruna", "Haruna"],
    ["custom", "Custom…"],
  ];
  var FILE_MANAGER_PRESETS = [
    ["auto", "Auto-detect"],
    ["explorer", "Windows Explorer"],
    ["dolphin", "Dolphin"],
    ["nautilus", "Nautilus (Files)"],
    ["thunar", "Thunar"],
    ["nemo", "Nemo"],
    ["xdg-open", "xdg-open"],
    ["custom", "Custom…"],
  ];

  // ---------- view switching ----------
  var libraryEl = $("#library");
  var detailEl = $("#detail");
  var setupEl = $("#setup");

  function showView(which) {
    libraryEl.hidden = which !== "library";
    detailEl.hidden = which !== "detail";
    setupEl.hidden = which !== "setup";
    $("#tabs").style.visibility = which === "setup" ? "hidden" : "";
    $("#search").disabled = which === "setup";
  }

  // ---------- data loading ----------
  function loadLibrary() {
    return api("/api/library").then(function (data) {
      state.roots = data.roots || [];
      state.entries = data.entries || [];
      state.finished = data.finished || [];
      showLibraryWarnings(data.warnings || []);
      if (state.roots.length === 0) {
        renderSetupRoots();
        showView("setup");
        state.setupPicker = initPicker($("#setup-picker"), handleSetupRootAdded, $("#setup-error"));
      } else {
        showView(state.detailKey ? "detail" : "library");
        renderLibrary();
        // Refresh the name→last-watched map so the last-watched sort
        // stays current (history payloads strip entry keys, so the map
        // is keyed by entry name).
        loadLastWatched().then(function () {
          if (!state.detailKey && state.roots.length) renderLibrary();
        });
        if (state.detailKey) refreshDetail(false);
        refreshStale();
      }
      loadStats();
      return data;
    }).catch(function (err) {
      toastError(err);
    });
  }

  var shownWarnings = {}; // the library reloads often; say each thing once
  function showLibraryWarnings(warnings) {
    var fresh = warnings.filter(function (w) { return !shownWarnings[w]; });
    if (!fresh.length) return;
    fresh.forEach(function (w) { shownWarnings[w] = true; });
    toast(fresh.join(" "), true);
  }

  function loadStats() {
    return api("/api/stats").then(function (s) {
      var parts = [];
      parts.push(s.episodes_this_week + " episode" + (s.episodes_this_week === 1 ? "" : "s") + " this week");
      parts.push(s.shows_touched_this_week + " show" + (s.shows_touched_this_week === 1 ? "" : "s") + " touched");
      parts.push("streak: " + s.streak_days + "d");
      parts.push(s.finished_this_year + " finished this year");
      var size = state.entries.reduce(function (sum, e) { return sum + e.size; }, 0);
      if (size) parts.push(fmtSize(size) + " on disk");
      $("#stats-line").textContent = parts.join(" · ");
    }).catch(function () { /* status line is non-critical */ });
  }

  function loadLastWatched() {
    return api("/api/history?limit=500").then(function (data) {
      var map = {};
      (data.entries || []).forEach(function (rec) {
        if (rec && rec.name && typeof rec.ts === "number") {
          if (!map[rec.name] || rec.ts > map[rec.name]) map[rec.name] = rec.ts;
        }
      });
      state.lastWatchedByName = map;
    }).catch(function () { /* sort falls back gracefully */ });
  }

  // ---------- counts / filtering / sorting ----------
  // Started, with an episode ready to play, and not put on hold.
  function isWatching(e) {
    return e.watched > 0 && !!e.next_on_disk && !e.finished && !e.on_hold;
  }

  function counts() {
    var c = { all: state.entries.length, watching: 0, ongoing: 0, completed: 0, favorites: 0, finished: state.finished.length };
    state.entries.forEach(function (e) {
      if (e.root_kind === "ongoing") c.ongoing += 1;
      else if (e.root_kind === "completed") c.completed += 1;
      if (e.favorite) c.favorites += 1;
      if (isWatching(e)) c.watching += 1;
    });
    return c;
  }

  function matchesQuery(e) {
    if (!state.query) return true;
    var hay = [e.name, e.title, e.title_romaji, e.title_english, e.title_native]
      .filter(Boolean).join(" ").toLowerCase();
    return hay.indexOf(state.query.toLowerCase()) !== -1;
  }

  function filteredEntries() {
    var list = state.entries.filter(function (e) {
      if (state.tab === "watching" && !isWatching(e)) return false;
      if (state.tab === "ongoing" && e.root_kind !== "ongoing") return false;
      if (state.tab === "completed" && e.root_kind !== "completed") return false;
      if (state.tab === "favorites" && !e.favorite) return false;
      return matchesQuery(e);
    });
    var dir = state.sortDir;
    function totalOf(e) { return progressOf(e).total; }
    var comparators = {
      "title": function (a, b) {
        return String(a.title || a.name).toLowerCase().localeCompare(String(b.title || b.name).toLowerCase());
      },
      "score": function (a, b) { return (a.score || -1) - (b.score || -1); },
      "size": function (a, b) { return a.size - b.size; },
      "year": function (a, b) { return (a.year || 0) - (b.year || 0); },
      "airing": function (a, b) {
        // Soonest next-aired first; entries with no upcoming airing
        // (null) sort last, title breaks ties.
        var na = (a.next_airing_at === null || a.next_airing_at === undefined) ? Infinity : a.next_airing_at;
        var nb = (b.next_airing_at === null || b.next_airing_at === undefined) ? Infinity : b.next_airing_at;
        if (na !== nb) return na - nb;
        return String(a.title || a.name).toLowerCase().localeCompare(String(b.title || b.name).toLowerCase());
      },
      "last-watched": function (a, b) {
        var la = state.lastWatchedByName[a.name] || 0;
        var lb = state.lastWatchedByName[b.name] || 0;
        if (la !== lb) return la - lb;
        return String(a.title || a.name).toLowerCase().localeCompare(String(b.title || b.name).toLowerCase());
      },
      "most-behind": function (a, b) {
        var ba = Math.max(0, (totalOf(a) || 0) - a.watched);
        var bb = Math.max(0, (totalOf(b) || 0) - b.watched);
        if (ba !== bb) return ba - bb;
        return String(a.title || a.name).toLowerCase().localeCompare(String(b.title || b.name).toLowerCase());
      },
    };
    if (state.tab === "watching") { // always the most recent first
      return list.sort(function (a, b) { return -comparators["last-watched"](a, b); });
    }
    var cmp = comparators[state.sort] || comparators.title;
    list.sort(function (a, b) { return dir * cmp(a, b); });
    return list;
  }

  // ---------- library rendering ----------
  function progressOf(e) {
    var total = e.total !== null && e.total !== undefined ? e.total : e.known;
    return { watched: e.watched, total: total };
  }

  function metaLine(e) {
    var parts = [];
    if (e.year) parts.push(String(e.year));
    if (e.score !== null && e.score !== undefined) parts.push("★ " + fmtScore(e.score));
    if (e.status) parts.push(String(e.status).toLowerCase());
    if (e.root_kind) parts.push(e.root_kind);
    var p = progressOf(e);
    parts.push(p.watched + "/" + (p.total === null || p.total === undefined ? "?" : p.total));
    if (e.status === "RELEASING" && e.next_episode) {
      var released = e.next_episode - 1;
      if (released >= 1) {
        var downloaded =
          e.latest_downloaded === null || e.latest_downloaded === undefined
            ? e.known
            : e.latest_downloaded;
        parts.push("⬇ " + downloaded + "/" + released);
      }
    }
    if (e.size) parts.push(fmtSize(e.size));
    if (timeLeft(e)) parts.push(timeLeft(e));
    return parts.join(" · ");
  }

  function timeLeft(e) {
    if (!e.minutes_left || e.finished) return "";
    var hours = Math.round(e.minutes_left / 60);
    return e.minutes_left < 60 ? "about " + e.minutes_left + " min left"
      : "about " + hours + (hours === 1 ? " hour left" : " hours left");
  }

  function relatedHtml(show) {
    if (!show.related.length) return "";
    return '<ul class="related" aria-label="Prequels and sequels">' + show.related.map(function (r) {
      var kind = r.type === "SEQUEL" ? "Sequel" : "Prequel";
      if (r.format && r.format !== "TV") {
        kind += " (" + (r.format === "OVA" || r.format === "ONA" ? r.format : String(r.format).replace(/_/g, " ").toLowerCase()) + ")";
      }
      return '<li><span class="muted">' + esc(kind) + ":</span> " + (r.key
        ? '<button type="button" class="related-open" data-key="' + esc(r.key) + '">' + esc(r.title) + "</button>"
        : esc(r.title) + ' <span class="muted">— not in your library</span>') + "</li>";
    }).join("") + "</ul>";
  }

  // [3, 4, 5, 9] -> "episodes 3–5, 9 are missing"
  function missingText(e) {
    var ranges = [];
    e.missing.forEach(function (n) {
      var last = ranges[ranges.length - 1];
      if (last && last[1] === n - 1) last[1] = n;
      else ranges.push([n, n]);
    });
    var list = ranges.map(function (r) { return r[0] === r[1] ? String(r[0]) : r[0] + "–" + r[1]; }).join(", ");
    return e.missing.length === 1 ? "Episode " + list + " is missing" : "Episodes " + list + " are missing";
  }
  function warnsMissing(e) { return e.missing.length > 0 && !e.hide_missing; }

  var WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  function airingChip(e) {
    if (!e.next_airing_at) return "";
    var d = new Date(e.next_airing_at * 1000);
    if (isNaN(d.getTime())) return "";
    var now = new Date();
    var today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    var day = new Date(d.getFullYear(), d.getMonth(), d.getDate());
    var diff = Math.round((day - today) / 86400000);
    var label, cls = "airing-chip";
    if (diff === 0) { label = "Today"; cls += " today"; }
    else if (diff === 1) { label = "Tomorrow"; cls += " tomorrow"; }
    else { label = WEEKDAYS[d.getDay()]; }
    var when = d.toLocaleString(undefined, {
      weekday: "short", month: "short", day: "numeric",
      hour: "numeric", minute: "2-digit"
    });
    return '<span class="' + cls + '" title="Next episode ' + esc(when) + '">' + label + "</span>";
  }

  function renderLibrary() {
    var c = counts();
    $("#count-all").textContent = "(" + c.all + ")";
    $("#count-watching").textContent = "(" + c.watching + ")";
    $("#count-ongoing").textContent = "(" + c.ongoing + ")";
    $("#count-completed").textContent = "(" + c.completed + ")";
    $("#count-favorites").textContent = "(" + c.favorites + ")";
    $("#count-finished").textContent = "(" + c.finished + ")";
    document.querySelectorAll("#tabs button[data-tab]").forEach(function (btn) {
      btn.classList.toggle("active", btn.getAttribute("data-tab") === state.tab);
    });
    var favBtn = $("#fav-btn");
    if (favBtn && state.detail) favBtn.textContent = state.detail.favorite ? "♥ Favorited" : "♡ Favorite";

    // Watching has its own fixed order, and Finished is not sorted.
    var fixedOrder = state.tab === "watching" || state.tab === "finished";
    $("#sort-label").hidden = $("#sort-dir-btn").hidden = fixedOrder;

    var grid = $("#grid");
    var finishedList = $("#finished-list");
    var empty = $("#library-empty");

    if (state.tab === "finished") {
      grid.hidden = true;
      finishedList.hidden = false;
      empty.hidden = true;
      renderFinished(finishedList);
      return;
    }
    grid.hidden = false;
    finishedList.hidden = true;

    var list = filteredEntries();
    grid.innerHTML = list.map(function (e, i) {
      var p = progressOf(e);
      var pct = p.total ? Math.min(100, Math.round((p.watched / p.total) * 100)) : 0;
      var cover = e.cover
        ? '<img src="' + esc(e.cover) + '" alt="" loading="lazy">'
        : '<div class="initial-tile">' + esc(initialOf(e.title || e.name)) + "</div>";
      var stamp = e.finished ? '<span class="finished-stamp">FINISHED</span>'
        : e.on_hold ? '<span class="finished-stamp hold-stamp">ON HOLD</span>' : "";
      var favBtn =
        '<button type="button" class="card-fav' + (e.favorite ? " is-fav" : "") +
        '" data-key="' + esc(e.key) + '" tabindex="-1" aria-pressed="' + (e.favorite ? "true" : "false") +
        '" aria-label="' + esc(e.favorite ? "Unfavorite " : "Favorite ") + esc(e.title || e.name) +
        '" title="' + esc(e.favorite ? "Unfavorite" : "Favorite") + '">' +
        (e.favorite ? "♥" : "♡") + "</button>";
      var next = e.next_on_disk
        ? '<button type="button" class="card-next" data-key="' + esc(e.key) + '" data-item="' + e.next_index +
          '" tabindex="-1" aria-label="' + esc("Play episode " + e.next_on_disk + " of " + (e.title || e.name)) +
          '">▶ Play ep ' + esc(e.next_on_disk) + "</button>"
        : "";
      return '<div class="card' + (state.selectedKey === e.key ? " selected" : "") + '" role="option" tabindex="-1" data-key="' + esc(e.key) + '" data-index="' + i + '">' +
        '<div class="cover-plate">' + cover + airingChip(e) + stamp + favBtn + "</div>" +
        '<div class="card-title">' + esc(e.title || e.name) + "</div>" +
        '<div class="card-meta">' + esc(metaLine(e)) + "</div>" +
        '<div class="progress-rule' + (pct >= 100 ? " complete" : "") + '"><div style="width:' + pct + '%"></div></div>' +
        next +
        (warnsMissing(e) ? '<div class="card-missing">⚠ ' + esc(missingText(e)) + "</div>" : "") +
        "</div>";
    }).join("");

    empty.hidden = list.length > 0;
    if (!list.length) {
      empty.textContent = state.query
        ? "No shows match that search."
        : state.tab === "watching"
          ? "Nothing in progress. Shows you have started appear here while they have an episode ready to play."
          : "No shows here yet. Add a library root in Settings.";
    }
    grid.querySelectorAll(".card").forEach(function (card) {
      card.addEventListener("click", function () {
        selectEntry(card.getAttribute("data-key"), false);
        openDetail(card.getAttribute("data-key"));
      });
    });
    grid.querySelectorAll(".card-next").forEach(function (btn) {
      btn.addEventListener("click", function (ev) {
        ev.stopPropagation();
        playItem(btn.getAttribute("data-key"), Number(btn.getAttribute("data-item")));
      });
    });
    grid.querySelectorAll(".card-fav").forEach(function (btn) {
      btn.addEventListener("click", function (ev) {
        ev.stopPropagation();
        ev.preventDefault();
        if (btn.disabled) return;
        btn.disabled = true;
        toggleFavorite(btn.getAttribute("data-key")).then(function () {
          btn.disabled = false;
        }, function () {
          btn.disabled = false;
        });
      });
    });
  }

  function renderFinished(container) {
    var rows = state.finished.slice().sort(function (a, b) {
      return (b.finished_at || 0) - (a.finished_at || 0);
    });
    var totalEps = 0;
    rows.forEach(function (f) { if (typeof f.total === "number") totalEps += f.total; });
    var html = '<div class="finished-head">' +
      "<h2>Finished</h2>" +
      '<span class="muted mono">' + rows.length + " show" + (rows.length === 1 ? "" : "s") +
      " · " + totalEps + " episodes</span>" +
      '<button type="button" id="finish-add-open" class="primary">Add by AniList URL…</button>' +
      "</div>";
    if (!rows.length) {
      html += '<p class="empty-note">Nothing finished yet. Mark a show finished from its detail view, or add one by AniList URL.</p>';
    } else {
      html += rows.map(function (f) {
        var thumb = f.cover
          ? '<img src="' + esc(f.cover) + '" alt="">'
          : '<div class="initial-tile">' + esc(initialOf(f.title || f.name)) + "</div>";
        var meta = [fmtDate(f.finished_at),
          (f.total !== null && f.total !== undefined ? f.total + " eps" : ""),
          f.rewatches ? "rewatch ×" + f.rewatches : ""].filter(Boolean).join(" · ");
        return '<div class="finished-row">' +
          '<span class="thumb">' + thumb + "</span>" +
          "<span><span class=\"f-title\">" + esc(f.title || f.name || f.key) + "</span><br>" +
          '<span class="f-meta">' + esc(meta) + "</span></span>" +
          '<span class="spacer"></span>' +
          (f.key
            ? '<button type="button" class="finish-add-remove" data-key="' + esc(f.key) + '">Remove</button>'
            : "") +
          "</div>";
      }).join("");
    }
    container.innerHTML = html;
    var addBtn = $("#finish-add-open", container);
    if (addBtn) addBtn.addEventListener("click", openFinishAddDialog);
    container.querySelectorAll(".finish-add-remove").forEach(function (btn) {
      btn.addEventListener("click", function () {
        // Any finished row un-finishes through /api/finish with
        // finished:false (see routes_tracking.finish) — including
        // ghost rows whose folder no longer exists.
        var manualKey = btn.getAttribute("data-key");
        api("/api/finish", { method: "POST", body: { key: manualKey, finished: false } })
          .then(function () {
            toast("Removed from finished.");
            return loadLibrary();
          })
          .catch(toastError);
      });
    });
  }

  // ---------- detail view ----------
  function openDetail(key) {
    state.detailKey = key;
    state.selectedKey = key;
    state.deleteTicks = {};
    showView("detail");
    loadDetail(key)
      .then(function () { window.scrollTo(0, 0); })
      .catch(function (err) {
        if (state.detailKey !== key) return;
        state.detailKey = null;
        showView(state.roots.length ? "library" : "setup");
        renderLibrary();
        toastError(err);
      });
  }

  function refreshDetail(scroll) {
    var key = state.detailKey;
    if (!key) return Promise.resolve();
    return loadDetail(key).catch(function () {
      if (state.detailKey !== key) return;
      state.detailKey = null;
      state.detail = null;
      if (state.roots.length) { showView("library"); renderLibrary(); }
    });
  }

  function loadDetail(key) {
    return api("/api/show?key=" + encodeURIComponent(key)).then(function (show) {
      if (state.detailKey !== key) return null; // another view took over
      state.detail = show;
      state.detailKey = show.key;
      syncNameModeFrom(show);
      renderDetail(show);
      return show;
    });
  }

  function syncNameModeFrom() {
    // /api/show has no name_mode field; the header button label is driven by
    // state.nameMode, which loadSettings() seeds on boot.
  }

  function coverBlock(e, big) {
    if (e.cover) {
      return '<div class="cover-plate"><img src="' + esc(e.cover) + '" alt=""></div>';
    }
    return '<div class="cover-plate"><div class="initial-tile">' + esc(initialOf(e.title || e.name)) + "</div></div>";
  }

  function renderDetail(show) {
    var p = progressOf(show);
    var pct = p.total ? Math.min(100, Math.round((show.watched / p.total) * 100)) : 0;
    var chips = [];
    if (show.year) chips.push('<span class="chip">' + esc(show.year) + "</span>");
    if (show.score !== null && show.score !== undefined) chips.push('<span class="chip">★ ' + esc(fmtScore(show.score)) + "</span>");
    if (show.status) chips.push('<span class="chip">' + esc(String(show.status).toLowerCase()) + "</span>");
    if (show.root_kind) chips.push('<span class="chip">' + esc(show.root_kind) + "</span>");
    if (show.total !== null && show.total !== undefined) chips.push('<span class="chip">' + esc(show.total) + " episodes</span>");
    (show.genres || []).forEach(function (g) { chips.push('<span class="chip">' + esc(g) + "</span>"); });
    if (show.finished) chips.push('<span class="chip ok">finished' + (show.finished_at ? " · " + esc(fmtDate(show.finished_at)) : "") + "</span>");
    if (show.on_hold) chips.push('<span class="chip">on hold</span>');
    if (show.rewatches) chips.push('<span class="chip">rewatches: ' + esc(show.rewatches) + "</span>");

    var altTitles = [show.title_romaji, show.title_english, show.title_native]
      .filter(function (t, i, arr) { return t && arr.indexOf(t) === i && t !== show.title; });

    var synopsis = show.description
      ? '<p class="synopsis">' + safeDescriptionHtml(show.description) + "</p>"
      : "";

    var prevDisabled = show.watched <= 0 ? " disabled" : "";

    var itemsHtml = "";
    var lastGroup = null;
    (show.items || []).forEach(function (item) {
      if (item.group && item.group !== lastGroup) {
        itemsHtml += '<tr class="group-row"><td colspan="6">' + esc(item.group) + "</td></tr>";
        lastGroup = item.group;
      }
      var rowClass = item.number <= show.watched ? ' class="watched-row"' : "";
      var noDelete = item.deletable ? "" : " disabled";
      var ticked = item.deletable && state.deleteTicks[tickKey(item)] ? " checked" : "";
      itemsHtml += "<tr" + rowClass + ' data-index="' + item.index + '">' +
        '<td><input type="checkbox" class="ep-tick" aria-label="' + esc("Select " + item.label) + '"' + ticked + noDelete + "></td>" +
        '<td class="num">' + esc(item.number) + "</td>" +
        "<td>" + esc(item.label) + (item.kind === "disc" ? ' <span class="muted mono">[disc]</span>' : "") + "</td>" +
        '<td class="num">' + esc(fmtSize(item.size)) + "</td>" +
        '<td class="num mono">' + esc(item.kind || "") + "</td>" +
        '<td class="row-actions">' +
          '<button type="button" class="ep-watch" title="Watched through here">✓</button> ' +
          '<button type="button" class="ep-play">Play</button> ' +
          '<button type="button" class="ep-reveal">Reveal</button> ' +
          '<button type="button" class="ep-delete"' + noDelete + ">Delete</button>" +
        "</td></tr>";
    });
    if (!(show.items || []).length) {
      itemsHtml = '<tr><td colspan="6" class="muted">No playable items found in this folder.</td></tr>';
    }

    var historyHtml = (show.history || []).map(function (rec) {
      var when = fmtDateTime(rec.ts);
      var range = (rec.from !== undefined && rec.to !== undefined)
        ? esc(rec.from) + " → " + esc(rec.to)
        : "";
      return "<li>" + range +
        ' <span class="h-meta">' + esc(rec.kind || "") + (when ? " · " + esc(when) : "") + "</span></li>";
    }).join("");
    if (!historyHtml) historyHtml = '<li class="muted">No progress changes yet.</li>';

    var finishBand = show.finished
      ? '<button type="button" id="unfinish-btn">Unmark finished</button>' +
        '<button type="button" id="rewatch-btn">Rewatch — mark finished again</button>' +
        '<span class="muted mono">finished ' + esc(fmtDate(show.finished_at)) +
          (show.rewatches ? " · rewatches: " + esc(show.rewatches) : "") + "</span>"
      : '<button type="button" id="finish-btn" class="primary">Mark finished</button>' +
        '<span class="muted mono">rewatches: ' + esc(show.rewatches || 0) + "</span>";

    $("#detail-body").innerHTML =
      '<div class="hero">' +
        '<div class="hero-cover">' + coverBlock(show) + "</div>" +
        '<div class="hero-main">' +
          "<h1>" + esc(show.title || show.name) + "</h1>" +
          (altTitles.length ? '<div class="alt-titles">' + altTitles.map(esc).join(" · ") + "</div>" : "") +
          '<div class="chips">' + chips.join("") + "</div>" +
          synopsis +
          '<div class="muted mono">' + esc(progressOf(show).watched) + "/" +
            esc(p.total === null || p.total === undefined ? "?" : p.total) +
            " watched · " + esc(show.available) + " on disk" +
            (show.size ? " · " + esc(fmtSize(show.size)) : "") +
            (timeLeft(show) ? " · " + esc(timeLeft(show)) : "") + "</div>" +
          '<div class="progress-rule' + (pct >= 100 ? " complete" : "") + '"><div style="width:' + pct + '%"></div></div>' +
          relatedHtml(show) +
        "</div>" +
      "</div>" +
      (show.missing.length
        ? '<p class="missing-note' + (show.hide_missing ? " muted" : "") + '">' +
            (show.hide_missing ? "Missing-episode warning hidden for this show. " : "⚠ " + esc(missingText(show)) + ". ") +
            '<button type="button" id="missing-btn">' +
            (show.hide_missing ? "Show again" : "Hide for this show") + "</button></p>"
        : "") +
      '<div class="band" aria-label="Watch controls">' +
        '<span class="band-label">WATCHED</span>' +
        '<button type="button" id="watch-minus"' + prevDisabled + ">−</button>" +
        '<span class="watch-count">' + esc(show.watched) + " / " + esc(p.total === null || p.total === undefined ? "?" : p.total) + "</span>" +
        '<button type="button" id="watch-plus">+</button>' +
        '<input type="number" id="watch-set-input" min="0" value="' + esc(show.watched) + '" aria-label="Set watched count">' +
        '<button type="button" id="watch-set">Set</button>' +
        '<button type="button" id="watch-undo" title="Undo last progress change (u)">Undo</button>' +
        (show.next_on_disk
          ? '<button type="button" id="play-next-btn" class="primary">▶ Play ep ' + esc(show.next_on_disk) + "</button>"
          : "") +
      "</div>" +
      '<div class="band" aria-label="Finish controls">' +
        '<span class="band-label">FINISHED</span>' + finishBand +
      "</div>" +
      '<div class="detail-actions">' +
        '<button type="button" id="fav-btn">' + (show.favorite ? "♥ Favorited" : "♡ Favorite") + "</button>" +
        '<button type="button" id="hold-btn">' + (show.on_hold ? "Take off hold" : "Put on hold") + "</button>" +
        '<button type="button" id="open-folder-btn">Open folder</button>' +
        '<button type="button" id="move-btn">Move…</button>' +
        '<button type="button" id="pin-btn">' + (show.title_romaji || show.total ? "Re-pin AniList…" : "Pin to AniList…") + "</button>" +
        '<button type="button" id="unpin-btn"' + (!(show.title_romaji || show.title_english || show.total || show.score || show.status || show.description) ? " disabled" : "") + ">Unpin</button>" +
        '<button type="button" id="refresh-one-btn">Refresh metadata</button>' +
        '<button type="button" id="anilist-link">AniList</button>' +
        '<button type="button" id="nyaa-link">Nyaa</button>' +
      "</div>" +
      '<div class="detail-grid">' +
        '<section class="episodes">' +
          '<div class="ep-head"><h3>EPISODES</h3>' +
            '<button type="button" id="delete-watched-btn"' + (watchedItems(show).length ? "" : " disabled") + ">Delete watched…</button>" +
            '<button type="button" id="delete-selected-btn"></button>' +
          "</div>" +
          '<table class="ep-table"><thead><tr>' +
          '<th></th><th class="num">#</th><th>File</th><th class="num">Size</th><th class="num">Type</th><th></th>' +
          "</tr></thead><tbody>" + itemsHtml + "</tbody></table></section>" +
        '<aside class="side-col"><h3>RECENT HISTORY</h3>' +
          '<ul class="history-list">' + historyHtml + "</ul></aside>" +
      "</div>";

    wireDetail(show);
  }

  function afterDetailMutation(message) {
    return loadLibrary().then(function () {
      if (!state.detailKey) { if (message) toast(message); return null; }
      return loadDetail(state.detailKey).then(function () {
        if (message) toast(message);
      });
    });
  }

  function setWatched(count) {
    return api("/api/watched", { method: "POST", body: { key: state.detailKey, count: count } })
      .then(function (r) {
        var msg = "Watched: " + r.watched;
        if (r.auto_finished) msg += " — marked finished.";
        return afterDetailMutation(msg);
      })
      .catch(toastError);
  }

  function undoWatched() {
    return api("/api/undo", { method: "POST", body: { key: state.detailKey || state.selectedKey } })
      .then(function (r) {
        if (state.detailKey) {
          return afterDetailMutation("Undone — watched " + r.watched + ".");
        }
        toast("Undone — watched " + r.watched + ".");
        return loadLibrary();
      })
      .catch(toastError);
  }

  function toggleFavorite(key) {
    return api("/api/fav", { method: "POST", body: { key: key } })
      .then(function (r) {
        toast(r.favorite ? "Added to favorites." : "Removed from favorites.");
        if (state.detailKey === key) {
          return loadLibrary().then(function () { return refreshDetail(); });
        }
        return loadLibrary();
      })
      .catch(toastError);
  }

  function setFlag(key, name, value, message) {
    return api("/api/flag", { method: "POST", body: { key: key, name: name, value: value } })
      .then(function () { return afterDetailMutation(message); })
      .catch(toastError);
  }

  function playItem(key, index) {
    return api("/api/play", { method: "POST", body: { key: key, item_index: index } })
      .then(function () { toast("Playing…"); }).catch(toastError);
  }

  function openExternal(kind, query) {
    var body = { kind: kind };
    if (kind === "anilist" && state.detailKey) body.key = state.detailKey;
    if (query) body.query = query;
    if (kind === "nyaa" && state.detailKey) body.key = state.detailKey;
    return api("/api/open-url", { method: "POST", body: body })
      .then(function (r) {
        if (r.url) window.open(r.url, "_blank", "noopener");
      })
      .catch(toastError);
  }

  function wireDetail(show) {
    $("#detail-back").onclick = function () {
      state.detailKey = null;
      state.detail = null;
      showView("library");
      renderLibrary();
    };
    var minus = $("#watch-minus");
    if (minus) minus.onclick = function () { setWatched(Math.max(0, show.watched - 1)); };
    $("#watch-plus").onclick = function () { setWatched(show.watched + 1); };
    $("#watch-set").onclick = function () {
      var v = parseInt($("#watch-set-input").value, 10);
      if (isNaN(v) || v < 0) { toast("Enter a count of 0 or more.", true); return; }
      setWatched(v);
    };
    $("#watch-set-input").addEventListener("keydown", function (ev) {
      if (ev.key === "Enter") { ev.preventDefault(); $("#watch-set").click(); }
    });
    $("#watch-undo").onclick = undoWatched;
    var playNext = $("#play-next-btn");
    if (playNext) playNext.onclick = function () { playItem(show.key, show.next_index); };

    var finishBtn = $("#finish-btn");
    if (finishBtn) finishBtn.onclick = function () {
      api("/api/finish", { method: "POST", body: { key: show.key, finished: true } })
        .then(function () { return afterDetailMutation("Marked finished."); })
        .catch(toastError);
    };
    var unfinishBtn = $("#unfinish-btn");
    if (unfinishBtn) unfinishBtn.onclick = function () {
      api("/api/finish", { method: "POST", body: { key: show.key, finished: false } })
        .then(function () { return afterDetailMutation("Unmarked finished."); })
        .catch(toastError);
    };
    var rewatchBtn = $("#rewatch-btn");
    if (rewatchBtn) rewatchBtn.onclick = function () {
      // A second finish event is exactly how the log counts a rewatch
      // (finished_summary: rewatches = finish events − 1).
      api("/api/finish", { method: "POST", body: { key: show.key, finished: true } })
        .then(function (r) {
          return afterDetailMutation("Rewatch logged (rewatches: " + (r.rewatches || 0) + ").");
        })
        .catch(toastError);
    };

    document.querySelectorAll(".related-open").forEach(function (btn) {
      btn.onclick = function () { openDetail(btn.getAttribute("data-key")); };
    });
    $("#fav-btn").onclick = function () { toggleFavorite(show.key); };
    $("#hold-btn").onclick = function () {
      setFlag(show.key, "on_hold", !show.on_hold,
        show.on_hold ? "No longer on hold." : "Put on hold. Your progress is kept.");
    };
    var missingBtn = $("#missing-btn");
    if (missingBtn) missingBtn.onclick = function () {
      setFlag(show.key, "hide_missing", !show.hide_missing,
        show.hide_missing ? "Warning shown again." : "Warning hidden for this show.");
    };
    $("#open-folder-btn").onclick = function () {
      api("/api/open-folder", { method: "POST", body: { key: show.key } })
        .then(function () { toast("Folder opened."); }).catch(toastError);
    };
    $("#move-btn").onclick = function () { openMoveDialog(show); };
    $("#pin-btn").onclick = function () { openPinDialog(show); };
    $("#unpin-btn").onclick = function () {
      api("/api/unpin", { method: "POST", body: { key: show.key } })
        .then(function () { return afterDetailMutation("Unpinned."); })
        .catch(toastError);
    };
    $("#refresh-one-btn").onclick = function () {
      toast("Refreshing metadata…");
      api("/api/refresh-one", { method: "POST", body: { key: show.key } })
        .then(function (r) {
          return afterDetailMutation(r.matched
            ? "Metadata refreshed."
            : "No matching AniList entry found. You can pin one yourself.");
        })
        .catch(toastError);
    };
    $("#delete-watched-btn").onclick = function () {
      openDeleteDialog(show, watchedItems(show), "watched");
    };
    $("#delete-selected-btn").onclick = function () {
      openDeleteDialog(show, tickedItems(show), "selected");
    };
    syncDeleteSelected(show);
    $("#anilist-link").onclick = function () { openExternal("anilist", show.title || show.name); };
    $("#nyaa-link").onclick = function () { openExternal("nyaa", show.title || show.name); };

    document.querySelectorAll("#detail-body .ep-table tbody tr[data-index]").forEach(function (row) {
      var idx = Number(row.getAttribute("data-index"));
      var item = (show.items || [])[idx];
      var watchBtn = $(".ep-watch", row);
      if (watchBtn) watchBtn.onclick = function () { setWatched(item.number); };
      var tickBox = $(".ep-tick", row);
      if (tickBox) tickBox.onchange = function () {
        if (tickBox.checked) state.deleteTicks[tickKey(item)] = true;
        else delete state.deleteTicks[tickKey(item)];
        syncDeleteSelected(show);
      };
      var deleteBtn = $(".ep-delete", row);
      if (deleteBtn) deleteBtn.onclick = function () { openDeleteDialog(show, [item], "row"); };
      var playBtn = $(".ep-play", row);
      if (playBtn) playBtn.onclick = function () { playItem(show.key, idx); };
      var revealBtn = $(".ep-reveal", row);
      if (revealBtn) revealBtn.onclick = function () {
        api("/api/open-folder", { method: "POST", body: { key: show.key, item_index: idx } })
          .then(function () { toast("Revealed in file manager."); }).catch(toastError);
      };
    });
  }

  // ---------- deleting episodes ----------
  function tickKey(item) { return JSON.stringify([item.group, item.label]); }
  function watchedItems(show) {
    if (!show.watched) return []; // an episode numbered 0 is not watched yet
    return (show.items || []).filter(function (i) { return i.deletable && i.number <= show.watched; });
  }
  function tickedItems(show) {
    return (show.items || []).filter(function (i) { return i.deletable && state.deleteTicks[tickKey(i)]; });
  }
  function syncDeleteSelected(show) {
    var count = tickedItems(show).length;
    var btn = $("#delete-selected-btn");
    btn.textContent = "Delete selected (" + count + ")…";
    btn.disabled = count === 0;
  }
  function episodes(n) { return n + " episode" + (n === 1 ? "" : "s"); }

  var deleteSeq = 0; // tells a late reply whether its dialog is still the open one

  function openDeleteDialog(show, items, mode) {
    var seq = ++deleteSeq;
    var overlay = $("#delete-dialog");
    var body = $("#delete-body");
    var lastGroup = ".";
    var rows = items.map(function (item, i) {
      var head = "";
      if (item.group !== lastGroup) {
        head = '<div class="delete-group">' + esc(item.group) + "</div>";
        lastGroup = item.group;
      }
      var unsure = mode === "watched" && item.group !== ".";
      return head + '<label class="delete-row">' +
        '<input type="checkbox" data-i="' + i + '"' + (unsure ? "" : " checked") + ">" +
        '<span class="d-name">' + esc(item.label) +
          (item.kind === "disc" ? ' <span class="d-note">whole disc</span>' : "") +
          (unsure ? ' <span class="d-note warn">check this one</span>' : "") + "</span>" +
        '<span class="d-size">' + esc(fmtSize(item.size)) + "</span></label>";
    }).join("");
    body.innerHTML = rows +
      '<p class="muted">Your watched count stays at ' + esc(show.watched) + ".</p>" +
      '<div class="dialog-actions"><button type="button" id="delete-cancel">Cancel</button>' +
      '<button type="button" id="delete-confirm" class="danger-btn">Move to trash</button></div>';

    var boxes = Array.prototype.slice.call(body.querySelectorAll("input[type=checkbox]"));
    var confirmBtn = $("#delete-confirm", body);
    var busy = false;
    function chosen() {
      return items.filter(function (item, i) { return boxes[i].checked; });
    }
    function sync() {
      var picked = chosen();
      var size = picked.reduce(function (sum, item) { return sum + item.size; }, 0);
      $("#delete-title").textContent = "Move " + episodes(picked.length) + " to the trash?";
      $("#delete-total").textContent = fmtSize(size);
      confirmBtn.disabled = busy || picked.length === 0;
    }

    function finish(deleted, failed, error) {
      var sameShow = state.detailKey === show.key;
      var dialogIsMine = seq === deleteSeq && !overlay.hidden;
      var moved = deleted.length ? "Moved " + episodes(deleted.length) + " to the trash." : "";
      var problems = failed.map(function (f) {
        return (f.group !== "." ? f.group + " / " : "") + f.label + ": " + f.error;
      });
      if (error) problems = [error.message || "Something went wrong."];
      else if (sameShow) state.deleteTicks = {};

      if (!problems.length) {
        if (dialogIsMine) closeOverlay("#delete-dialog");
        if (sameShow) return afterDetailMutation(moved).catch(toastError);
        return loadLibrary().then(function () { toast(moved); });
      }
      if (dialogIsMine && sameShow) {
        // No way to resend: the list no longer matches what is on disk.
        $("#delete-title").textContent = "Delete finished with errors";
        $("#delete-total").textContent = "";
        body.innerHTML =
          (moved ? "<p>" + esc(moved) + "</p>" : "") +
          '<div class="inline-error" role="alert">' +
            problems.map(function (line) { return '<div class="d-name">' + esc(line) + "</div>"; }).join("") +
          "</div>" +
          '<div class="dialog-actions"><button type="button" id="delete-close">Close</button></div>';
        $("#delete-close", body).onclick = function () { closeOverlay("#delete-dialog"); };
        $("#delete-close", body).focus();
      } else {
        if (dialogIsMine) closeOverlay("#delete-dialog");
        toast((moved ? moved + " " : "") + problems.join("; "), true);
      }
      return loadLibrary(); // also reloads the show that is open
    }

    boxes.forEach(function (box) { box.onchange = sync; });
    $("#delete-cancel", body).onclick = function () { closeOverlay("#delete-dialog"); };
    confirmBtn.onclick = function () {
      var sent = chosen().map(function (item) {
        return { group: item.group, label: item.label, size: item.size };
      });
      busy = true;
      boxes.forEach(function (box) { box.disabled = true; });
      sync();
      api("/api/delete-episodes", { method: "POST", body: { key: show.key, items: sent } })
        .then(function (r) { return finish(r.deleted || [], r.failed || [], null); },
              function (err) { return finish([], [], err); });
    };
    sync();
    openOverlay("#delete-dialog");
    body.scrollTop = 0; // reused between openings; only settable once shown
    // Keep Enter off the button behind, without scrolling down to Cancel.
    $("#delete-cancel", body).focus({ preventScroll: true });
  }

  // ---------- emptying deleted episodes ----------
  function files(n) { return n + " file" + (n === 1 ? "" : "s"); }

  var trashSeq = 0; // only the newest /api/trash reply may fill the line

  // While the trash is being emptied its dialog stays open, so that the
  // result is seen there.
  function isBusy(overlay) { return overlay.dataset.busy === "1"; }

  function showTrashLine(t) {
    $("#trash-line").textContent = "Deleted episodes in trash: " + files(t.count) + ", " + fmtSize(t.size);
    var btn = $("#empty-btn");
    btn.disabled = isBusy($("#empty-dialog")) || t.count === 0;
    btn.onclick = openEmptyDialog;
  }

  // Fills the Settings line. Separate from /api/settings, which must not
  // wait for it: the server checks every trashed file.
  function loadTrashLine() {
    var seq = ++trashSeq;
    var line = $("#trash-line");
    if (!line) return;
    $("#empty-btn").disabled = true;
    function isStale() { return seq !== trashSeq || $("#settings-dialog").hidden; }
    api("/api/trash").then(function (t) {
      if (isStale()) return;
      showTrashLine(t);
    }, function () {
      if (isStale()) return;
      line.textContent = "Deleted episodes in trash: could not be loaded.";
    });
  }

  // Counts again first: the Settings line may be out of date, and a
  // permanent delete must not remove more than was shown.
  function openEmptyDialog() {
    var btn = $("#empty-btn");
    btn.disabled = true;
    // Closing Settings, or reopening it (a new button), drops the reply, and
    // so does an emptying already under way.
    function isStale() {
      return !btn.isConnected || $("#settings-dialog").hidden || isBusy($("#empty-dialog"));
    }
    api("/api/trash").then(function (t) {
      if (isStale()) return;
      showTrashLine(t);
      if (t.count > 0) confirmEmpty(t.count, t.size);
    }, function () {
      if (isStale()) return;
      btn.disabled = false;
      toast("Could not check the trash, so nothing was deleted.", true);
    });
  }

  function confirmEmpty(count, size) {
    var overlay = $("#empty-dialog");
    var body = $("#empty-body");
    var closeBtn = $(".close-btn", overlay);
    body.innerHTML =
      "<p>Permanently delete " + esc(files(count)) + " (" + esc(fmtSize(size)) + ")? " +
      "This cannot be undone. Other files in your trash are not touched.</p>" +
      '<div class="dialog-actions"><button type="button" id="empty-cancel">Cancel</button>' +
      '<button type="button" id="empty-confirm" class="danger-btn">Delete permanently</button></div>';

    function setBusy(busy) {
      overlay.dataset.busy = busy ? "1" : "";
      closeBtn.disabled = busy;
    }

    function finish(result, error) {
      setBusy(false);
      loadTrashLine();
      var left = (result && result.left) || [];
      var summary = result
        ? "Removed " + files(result.removed) + ", freed " + fmtSize(result.freed) + "."
        : error.message || "Something went wrong.";
      var leftNote = "The app could not remove these. If they are still in your trash, " +
        "empty them from your file manager:";
      body.innerHTML =
        (result ? "<p>" + esc(summary) + "</p>"
          : '<div class="inline-error" role="alert">' + esc(summary) + "</div>") +
        (left.length
          ? '<div class="inline-error" role="alert"><p>' + esc(leftNote) + "</p>" +
              left.map(function (name) { return '<div class="d-name">' + esc(name) + "</div>"; }).join("") +
            "</div>"
          : "") +
        '<div class="dialog-actions"><button type="button" id="empty-close">Close</button></div>';
      $("#empty-close", body).onclick = function () { closeOverlay("#empty-dialog"); };
      body.scrollTop = 0;
      $("#empty-close", body).focus({ preventScroll: true });
    }

    $("#empty-cancel", body).onclick = function () { closeOverlay("#empty-dialog"); };
    $("#empty-confirm", body).onclick = function () {
      this.textContent = "Deleting…";
      this.disabled = true;
      $("#empty-cancel", body).disabled = true;
      setBusy(true);
      var settingsBtn = $("#empty-btn"); // gone while Settings re-renders
      if (settingsBtn) settingsBtn.disabled = true; // still reachable by Tab
      api("/api/trash/empty", { method: "POST", body: { confirm: true } })
        .then(function (r) { finish(r, null); }, function (err) { finish(null, err); });
    };
    openOverlay("#empty-dialog");
    body.scrollTop = 0;
    // Keep Enter off the Settings button behind.
    $("#empty-cancel", body).focus({ preventScroll: true });
  }

  // ---------- selection / keyboard ----------
  function visibleCards() {
    return Array.prototype.slice.call(document.querySelectorAll("#grid .card"));
  }
  function selectEntry(key, focus) {
    state.selectedKey = key;
    document.querySelectorAll("#grid .card").forEach(function (card) {
      var on = card.getAttribute("data-key") === key;
      card.classList.toggle("selected", on);
      if (on && focus) { card.focus(); card.scrollIntoView({ block: "nearest" }); }
    });
  }
  function moveSelection(deltaCols, deltaRows) {
    var cards = visibleCards();
    if (!cards.length) return;
    var grid = $("#grid");
    var cols = Math.max(1, getComputedStyle(grid).gridTemplateColumns.split(" ").length);
    var idx = cards.findIndex(function (c) { return c.getAttribute("data-key") === state.selectedKey; });
    if (idx < 0) idx = 0;
    var next = idx + deltaRows * cols + deltaCols;
    next = Math.max(0, Math.min(cards.length - 1, next));
    selectEntry(cards[next].getAttribute("data-key"), true);
  }

  function isTypingTarget(el) {
    if (!el) return false;
    var tag = (el.tagName || "").toLowerCase();
    if (tag === "input" && el.type === "checkbox") return false;
    return tag === "input" || tag === "textarea" || tag === "select" || el.isContentEditable;
  }

  document.addEventListener("keydown", function (ev) {
    // The delete dialog holds a list made from the current watched count.
    // The empty dialog, like it, is about to remove files.
    var confirming = !$("#delete-dialog").hidden || !$("#empty-dialog").hidden;
    if (confirming && ev.key !== "Escape") return;
    var typing = isTypingTarget(document.activeElement);
    if (ev.key === "Escape") {
      if (closeTopDialog()) { ev.preventDefault(); return; }
      if (typing) { document.activeElement.blur(); return; }
      if (state.detailKey) {
        state.detailKey = null; state.detail = null;
        showView("library"); renderLibrary();
      }
      return;
    }
    if (typing) return;
    if (ev.key === "/") {
      ev.preventDefault();
      $("#search").focus();
      return;
    }
    var inDetail = !!state.detailKey;
    switch (ev.key) {
      case "ArrowRight": case "l": if (!inDetail) { ev.preventDefault(); moveSelection(1, 0); } break;
      case "ArrowLeft": case "h": if (!inDetail) { ev.preventDefault(); moveSelection(-1, 0); } break;
      case "ArrowDown": case "j": if (!inDetail) { ev.preventDefault(); moveSelection(0, 1); } break;
      case "ArrowUp": case "k": if (!inDetail) { ev.preventDefault(); moveSelection(0, -1); } break;
      case "Enter":
        if (!inDetail && state.selectedKey) { ev.preventDefault(); openDetail(state.selectedKey); }
        break;
      case "f": {
        var key = state.detailKey || state.selectedKey;
        if (key) { ev.preventDefault(); toggleFavorite(key); }
        break;
      }
      case "u":
        if (state.detailKey || state.selectedKey) { ev.preventDefault(); undoWatched(); }
        break;
    }
  });

  // ---------- dialogs ----------
  function openOverlay(id) { $(id).hidden = false; }
  function closeOverlay(id) { $(id).hidden = true; }
  function closeTopDialog() {
    var ids = ["#empty-dialog", "#delete-dialog", "#finish-add-dialog", "#pin-dialog", "#move-dialog", "#settings-dialog"];
    for (var i = 0; i < ids.length; i++) {
      var ov = $(ids[i]);
      if (!ov.hidden) {
        if (!isBusy(ov)) closeOverlay(ids[i]);
        return true;
      }
    }
    return false;
  }
  document.querySelectorAll(".overlay").forEach(function (ov) {
    ov.addEventListener("click", function (ev) { if (ev.target === ov && !isBusy(ov)) ov.hidden = true; });
    ov.querySelectorAll("[data-close]").forEach(function (btn) {
      btn.addEventListener("click", function () { ov.hidden = true; });
    });
  });

  // ---------- directory picker (setup + settings) ----------
  // Mounts into `container`; calls onAdd({path, kind}) after the user picks
  // a folder + type and presses the add button. The picker itself never
  // registers roots — the host decides what adding means.
  // Each picker instance owns its context (container, kind, error sink,
  // request sequence). Multiple pickers can coexist — e.g. the setup
  // wizard's picker behind the Settings dialog — without clobbering
  // each other's navigation state. A per-picker sequence counter drops
  // stale responses: if a newer loadPicker call superseded this one,
  // its (then/catch) handlers bail instead of rendering over it.
  function initPicker(container, onAdd, errorEl) {
    var ctx = {
      container: container,
      onAdd: onAdd,
      errorEl: errorEl || null,
      kind: "completed",
      seq: 0,
    };
    state.pickerContext = ctx; // last-mounted picker (compat/reference)

    ctx.showError = function (message) {
      if (ctx.errorEl) ctx.errorEl.textContent = message || "";
      var box = $(".picker-error", ctx.container);
      if (box) {
        box.hidden = !message;
        box.textContent = message || "";
      }
    };

    ctx.setKind = function (kind) {
      ctx.kind = kind;
      var c = $(".kind-completed", ctx.container), o = $(".kind-ongoing", ctx.container);
      if (c) c.classList.toggle("active", kind === "completed");
      if (o) o.classList.toggle("active", kind === "ongoing");
    };

    ctx.load = function (path) {
      var mySeq = ++ctx.seq;
      var url = path ? "/api/picker?path=" + encodeURIComponent(path) : "/api/picker";
      return api(url).then(function (data) {
        if (mySeq !== ctx.seq) return; // superseded by a newer navigation
        ctx.container.setAttribute("data-current", data.current || "");
        ctx.container.setAttribute("data-parent", data.parent || "");
        ctx.showError("");
        var crumbs = [];
        (data.drives || []).forEach(function (d) {
          crumbs.push('<button type="button" class="crumb picker-drive" data-path="' + esc(d) + '">' + esc(d) + "</button>");
        });
        crumbs = crumbs.concat(breadcrumbSegments(data.current || "").map(function (seg) {
          return '<button type="button" class="crumb" data-path="' + esc(seg.path) + '">' + esc(seg.label) + "</button>";
        }));
        $(".picker-crumbs", ctx.container).innerHTML = crumbs.join('<span class="muted">/</span>');
        $(".picker-current", ctx.container).textContent = data.current || "";
        var upBtn = $(".picker-up", ctx.container);
        if (upBtn) upBtn.disabled = !data.parent;
        var dirs = $(".picker-dirs", ctx.container);
        dirs.innerHTML = (data.dirs || []).length
          ? data.dirs.map(function (d) {
              return '<button type="button" class="picker-dir" data-path="' + esc(d.path) + '">' + esc(d.name) + "</button>";
            }).join("")
          : '<div class="muted" style="padding:10px 14px">No subfolders.</div>';
        dirs.querySelectorAll(".picker-dir").forEach(function (btn) {
          btn.onclick = function () { ctx.load(btn.getAttribute("data-path")); };
        });
        $(".picker-crumbs", ctx.container).querySelectorAll("button").forEach(function (btn) {
          btn.onclick = function () { ctx.load(btn.getAttribute("data-path")); };
        });
      }).catch(function (err) {
        if (mySeq !== ctx.seq) return;
        ctx.showError(err.message);
      });
    };

    container.innerHTML =
      '<div class="picker">' +
        '<div class="picker-bar">' +
          '<button type="button" class="picker-up">↑ Up</button>' +
          '<span class="picker-crumbs"></span>' +
        "</div>" +
        '<div class="picker-current"></div>' +
        '<div class="picker-error" hidden></div>' +
        '<div class="picker-dirs"></div>' +
        '<div class="picker-foot">' +
          '<input type="text" class="picker-paste" placeholder="Paste a folder path…" aria-label="Paste a folder path">' +
          '<span class="kind-toggle" role="group" aria-label="Root type">' +
            '<button type="button" class="kind-completed active">Completed</button>' +
            '<button type="button" class="kind-ongoing">Ongoing</button>' +
          "</span>" +
          '<button type="button" class="primary picker-add">Add this folder</button>' +
        "</div>" +
      "</div>";
    $(".kind-completed", container).onclick = function () { ctx.setKind("completed"); };
    $(".kind-ongoing", container).onclick = function () { ctx.setKind("ongoing"); };
    $(".picker-up", container).onclick = function () {
      var parent = container.getAttribute("data-parent");
      if (parent) ctx.load(parent);
    };
    $(".picker-paste", container).addEventListener("keydown", function (ev) {
      if (ev.key === "Enter") { ev.preventDefault(); ctx.load(ev.target.value.trim()); }
    });
    $(".picker-add", container).onclick = function () {
      var paste = $(".picker-paste", container).value.trim();
      var path = paste || container.getAttribute("data-current") || "";
      if (!path) { ctx.showError("Choose a folder first."); return; }
      ctx.onAdd({ path: path, kind: ctx.kind });
    };
    ctx.load("");
    return ctx;
  }

  function breadcrumbSegments(current) {
    if (!current) return [];
    var isWin = /^[A-Za-z]:[\\/]/.test(current);
    var parts = current.split(/[\\/]+/).filter(Boolean);
    var segments = [];
    var acc = isWin ? parts[0] + "\\" : "";
    if (!isWin && current.charAt(0) === "/") acc = "";
    if (isWin) {
      segments.push({ label: parts[0], path: parts[0] + "\\" });
      acc = parts[0];
      parts.slice(1).forEach(function (p) {
        acc = acc + "\\" + p;
        segments.push({ label: p, path: acc });
      });
    } else {
      segments.push({ label: "/", path: "/" });
      parts.forEach(function (p) {
        acc = acc + "/" + p;
        segments.push({ label: p, path: acc });
      });
    }
    return segments;
  }

  // ---------- setup wizard ----------
  function renderSetupRoots() {
    var box = $("#setup-roots");
    box.innerHTML = state.setupRoots.map(function (r) {
      return '<div class="added-root"><span class="kind-badge ' + esc(r.kind) + '">' + esc(r.kind) + "</span>" +
        "<span>" + esc(r.path) + "</span></div>";
    }).join("");
    $("#setup-finish").disabled = state.setupRoots.length === 0;
  }

  function handleSetupRootAdded(root) {
    var errEl = $("#setup-error");
    errEl.textContent = "";
    api("/api/roots", { method: "POST", body: { path: root.path, kind: root.kind } })
      .then(function (r) {
        state.setupRoots.push(r.root || root);
        state.roots = r.roots || state.roots.concat([root]);
        renderSetupRoots();
        toast("Added " + (r.root ? r.root.path : root.path));
        if (state.setupPicker) state.setupPicker.load(root.path);
      })
      .catch(function (err) {
        errEl.textContent = err.message;
        if (state.setupPicker) state.setupPicker.showError(err.message);
      });
  }

  $("#setup-finish").addEventListener("click", function () {
    state.setupRoots = [];
    state.detailKey = null;
    loadLibrary().then(function () { toast("Library ready."); });
  });

  // ---------- settings ----------
  function presetOptions(list, current) {
    return list.map(function (pair) {
      var selected = pair[0] === current ? " selected" : "";
      return '<option value="' + esc(pair[0]) + '"' + selected + ">" + esc(pair[1]) + "</option>";
    }).join("");
  }

  function openSettings() {
    openOverlay("#settings-dialog");
    var body = $("#settings-body");
    body.innerHTML = '<p class="muted">Loading settings…</p>';
    api("/api/settings").then(function (s) {
      state.nameMode = s.name_mode || "folder";
      syncNameModeButton();
      var rootsHtml = (s.roots || []).map(function (r) {
        return '<div class="root-row"><span class="kind-badge ' + esc(r.kind) + '">' + esc(r.kind) + "</span>" +
          '<span class="path">' + esc(r.path) + "</span><span style=\"flex:1\"></span>" +
          '<button type="button" class="root-remove" data-path="' + esc(r.path) + '">Remove</button></div>';
      }).join("");
      if (!rootsHtml) rootsHtml = '<p class="muted">No roots yet.</p>';
      body.innerHTML =
        (s.settings_error ? '<div class="inline-error">' + esc(s.settings_error) + "</div>" : "") +
        '<section class="settings-section"><h3>Library folders</h3>' +
          '<div id="settings-roots">' + rootsHtml + "</div>" +
          '<div id="settings-picker"></div>' +
          '<p class="muted">Removing a root keeps your files and progress markers on disk; the folder just leaves the library.</p>' +
        "</section>" +
        '<section class="settings-section"><h3>Playback</h3>' +
          '<div class="field"><label for="set-player">Player</label>' +
          '<select id="set-player">' + presetOptions(PLAYER_PRESETS, s.player_preset) + "</select>" +
          '<div class="custom-path-row" id="set-player-custom-row">' +
          '<input type="text" id="set-player-path" placeholder="Path to player executable" value="' + esc(s.player_custom_path || "") + '"></div></div>' +
          '<div class="field check-row"><input type="checkbox" id="set-resume"' + (s.resume_playback ? " checked" : "") + '>' +
          '<label for="set-resume">Resume episodes where you stopped (mpv only)</label></div>' +
          '<div class="field"><label for="set-fm">File manager</label>' +
          '<select id="set-fm">' + presetOptions(FILE_MANAGER_PRESETS, s.file_manager_preset) + "</select>" +
          '<div class="custom-path-row" id="set-fm-custom-row">' +
          '<input type="text" id="set-fm-path" placeholder="Path to file manager executable" value="' + esc(s.file_manager_custom_path || "") + '"></div></div>' +
        "</section>" +
        '<section class="settings-section"><h3>Display &amp; launch</h3>' +
          '<div class="field check-row"><input type="checkbox" id="set-open-browser"' + (s.open_browser ? " checked" : "") + '>' +
          '<label for="set-open-browser">Open browser on launch</label></div>' +
          '<div class="field"><label for="set-name-mode">Display names</label>' +
          "<select id=\"set-name-mode\">" +
            NAME_MODES.map(function (m) {
              return '<option value="' + m + '"' + (m === s.name_mode ? " selected" : "") + ">" +
                esc({ folder: "Folder name", english: "English title", romaji: "Romaji title" }[m]) + "</option>";
            }).join("") +
          "</select></div>" +
        "</section>" +
        '<section class="settings-section"><h3>Deleted episodes</h3>' +
          '<div class="check-row"><span id="trash-line">Deleted episodes in trash: checking…</span>' +
          '<button type="button" id="empty-btn" disabled>Empty…</button></div>' +
        "</section>" +
        '<section class="settings-section"><h3>App data</h3>' +
          '<div class="field"><label>Config folder</label><div class="path-display">' + esc(s.config_dir || "") + "</div>" +
          '<button type="button" class="copy-path" data-path="' + esc(s.config_dir || "") + '">Copy path</button> ' +
          '<button type="button" class="open-app-dir" data-which="config">Open folder</button></div>' +
          '<div class="field"><label>Data folder (metadata, covers, history)</label><div class="path-display">' + esc(s.data_dir || "") + "</div>" +
          '<button type="button" class="copy-path" data-path="' + esc(s.data_dir || "") + '">Copy path</button> ' +
          '<button type="button" class="open-app-dir" data-which="data">Open folder</button></div>' +
        "</section>" +
        '<div class="dialog-actions"><button type="button" id="settings-cancel">Cancel</button>' +
        '<button type="button" id="settings-save" class="primary">Save settings</button></div>';

      function syncCustomRows() {
        $("#set-player-custom-row").style.display = $("#set-player").value === "custom" ? "" : "none";
        $("#set-fm-custom-row").style.display = $("#set-fm").value === "custom" ? "" : "none";
      }
      $("#set-player").addEventListener("change", syncCustomRows);
      $("#set-fm").addEventListener("change", syncCustomRows);
      syncCustomRows();
      loadTrashLine();

      $("#settings-cancel").onclick = function () { closeOverlay("#settings-dialog"); };
      $("#settings-save").onclick = function () {
        var payload = {
          player_preset: $("#set-player").value,
          player_custom_path: $("#set-player").value === "custom" ? ($("#set-player-path").value.trim() || null) : null,
          file_manager_preset: $("#set-fm").value,
          file_manager_custom_path: $("#set-fm").value === "custom" ? ($("#set-fm-path").value.trim() || null) : null,
          open_browser: $("#set-open-browser").checked,
          resume_playback: $("#set-resume").checked,
          name_mode: $("#set-name-mode").value,
        };
        api("/api/settings", { method: "PUT", body: payload })
          .then(function (updated) {
            state.nameMode = updated.name_mode;
            syncNameModeButton();
            closeOverlay("#settings-dialog");
            toast("Settings saved.");
            return loadLibrary();
          })
          .catch(toastError);
      };

      body.querySelectorAll(".copy-path").forEach(function (btn) {
        btn.onclick = function () {
          var path = btn.getAttribute("data-path");
          if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(path).then(function () { toast("Path copied."); }, function () { toast(path); });
          } else { toast(path); }
        };
      });

      body.querySelectorAll(".open-app-dir").forEach(function (btn) {
        btn.onclick = function () {
          api("/api/open-app-dir", { method: "POST", body: { which: btn.getAttribute("data-which") } })
            .then(function () { toast("Folder opened."); })
            .catch(toastError);
        };
      });

      body.querySelectorAll(".root-remove").forEach(function (btn) {
        btn.onclick = function () {
          api("/api/roots/remove", { method: "POST", body: { path: btn.getAttribute("data-path") } })
            .then(function () {
              toast("Root removed.");
              closeOverlay("#settings-dialog");
              state.detailKey = null; state.detail = null;
              loadLibrary();
            })
            .catch(toastError);
        };
      });

      var settingsPicker = initPicker($("#settings-picker"), function (root) {
        api("/api/roots", { method: "POST", body: { path: root.path, kind: root.kind } })
          .then(function () {
            toast("Root added.");
            closeOverlay("#settings-dialog");
            state.detailKey = null; state.detail = null;
            loadLibrary().then(function () { openSettings(); });
          })
          .catch(function (err) { settingsPicker.showError(err.message); toast(err.message, true); });
      }, null);
    }).catch(function (err) {
      body.innerHTML = '<div class="inline-error">' + esc(err.message) + "</div>";
    });
  }

  // ---------- move dialog ----------
  function openMoveDialog(show) {
    openOverlay("#move-dialog");
    var body = $("#move-body");
    var sourcePath = show.key || "";
    var roots = state.roots.length ? state.roots : [];
    var rows = roots.map(function (r) {
      var isCurrent = r.path === show.root_path;
      return '<div class="move-root-row' + (isCurrent ? "" : " selectable") + '" data-path="' + esc(r.path) + '"' +
        (isCurrent ? ' data-current="1"' : "") + ">" +
        '<span class="kind-badge ' + esc(r.kind) + '">' + esc(r.kind) + "</span>" +
        '<span class="path">' + esc(r.path) + "</span>" +
        (isCurrent ? '<span class="muted mono">current</span>' : "") +
        "</div>";
    }).join("");
    body.innerHTML =
      '<div class="field"><label>Source</label><div class="path-display">' + esc(sourcePath) + "</div></div>" +
      '<div class="field"><label>Destination library folder</label>' + rows + "</div>" +
      '<div class="move-confirm muted" style="margin-bottom:12px">Pick a destination folder.</div>' +
      '<div class="inline-error move-error" hidden></div>' +
      '<div class="dialog-actions"><button type="button" id="move-cancel">Cancel</button>' +
      '<button type="button" id="move-confirm" class="primary" disabled>Move entry</button></div>';
    var chosen = null;
    body.querySelectorAll(".move-root-row.selectable").forEach(function (row) {
      row.addEventListener("click", function () {
        body.querySelectorAll(".move-root-row").forEach(function (r) { r.classList.remove("selected"); });
        row.classList.add("selected");
        chosen = row.getAttribute("data-path");
        $(".move-confirm", body).textContent = "Move “" + (show.name || "") + "” → " + chosen;
        $("#move-confirm", body).disabled = false;
        var errBox = $(".move-error", body);
        errBox.hidden = true; errBox.textContent = "";
      });
    });
    $("#move-cancel", body).onclick = function () { closeOverlay("#move-dialog"); };
    $("#move-confirm", body).onclick = function () {
      if (!chosen) return;
      var errBox = $(".move-error", body);
      errBox.hidden = true; errBox.textContent = "";
      api("/api/move", { method: "POST", body: { key: show.key, dest_root: chosen } })
        .then(function (r) {
          closeOverlay("#move-dialog");
          state.detailKey = r.key;
          state.selectedKey = r.key;
          toast(r.warning || "Moved.", !!r.warning);
          loadLibrary().then(function () { return refreshDetail(); });
        })
        .catch(function (err) {
          // Collision and other server errors are shown verbatim.
          errBox.hidden = false;
          errBox.textContent = err.message;
        });
    };
  }

  // ---------- pin dialog ----------
  function openPinDialog(show) {
    openOverlay("#pin-dialog");
    var body = $("#pin-body");
    body.innerHTML =
      '<div class="field"><label for="pin-search">Search AniList for “' + esc(show.name || "") + '”</label>' +
      '<input type="text" id="pin-search" value="' + esc(show.name || "") + '" placeholder="Title…"></div>' +
      '<div class="pin-results muted">Results appear here. Picking one pins it to this entry.</div>';
    var input = $("#pin-search", body);
    var results = $(".pin-results", body);
    var timer = null;
    function runSearch() {
      var q = input.value.trim();
      var urlMatch = q.match(/anilist\.co\/anime\/(\d+)/i);
      if (urlMatch) {
        var pinId = urlMatch[1];
        results.innerHTML =
          '<div class="candidate-row" data-id="' + esc(pinId) + '">' +
          '<span><span class="c-title">Pin AniList #' + esc(pinId) + "</span><br>" +
          '<span class="c-meta">' + esc(q) + "</span></span></div>";
        results.querySelector(".candidate-row").addEventListener("click", function () {
          api("/api/pin", { method: "POST", body: { key: show.key, url_or_id: q } })
            .then(function () {
              closeOverlay("#pin-dialog");
              afterDetailMutation("Pinned AniList #" + pinId + ".");
            })
            .catch(toastError);
        });
        return;
      }
      if (/anilist\.co/i.test(q)) {
        results.innerHTML =
          '<span class="error-text">That looks like an AniList link, but not an anime one — expected anilist.co/anime/&lt;id&gt;.</span>';
        return;
      }
      if (q.length < 2) { results.innerHTML = '<span class="muted">Type at least 2 characters.</span>'; return; }
      results.innerHTML = '<span class="muted">Searching…</span>';
      api("/api/search?q=" + encodeURIComponent(q)).then(function (data) {
        var list = data.results || [];
        if (!list.length) {
          results.innerHTML = '<span class="muted">No matches.</span>';
          return;
        }
        results.innerHTML = list.map(function (r) {
          var title = r.title_english || r.title_romaji || ("AniList #" + r.anilist_id);
          var meta = [r.year, r.score !== null && r.score !== undefined ? "★ " + fmtScore(r.score) : "", r.title_native]
            .filter(Boolean).join(" · ");
          var cover = r.cover_url ? '<img src="' + esc(r.cover_url) + '" alt="">' : "";
          return '<div class="candidate-row" data-id="' + esc(r.anilist_id) + '" data-title="' + esc(title) + '">' +
            cover +
            "<span><span class=\"c-title\">" + esc(title) + "</span><br>" +
            '<span class="c-meta">' + esc(meta) + "</span></span></div>";
        }).join("");
        results.querySelectorAll(".candidate-row").forEach(function (row) {
          row.addEventListener("click", function () {
            api("/api/pin", { method: "POST", body: { key: show.key, anilist_id: Number(row.getAttribute("data-id")) } })
              .then(function () {
                closeOverlay("#pin-dialog");
                afterDetailMutation("Pinned to “" + row.getAttribute("data-title") + "”.");
              })
              .catch(toastError);
          });
        });
      }).catch(function (err) { results.innerHTML = '<span class="error-text">' + esc(err.message) + "</span>"; });
    }
    input.addEventListener("input", function () {
      clearTimeout(timer);
      timer = setTimeout(runSearch, 350);
    });
    input.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter") { ev.preventDefault(); clearTimeout(timer); runSearch(); }
    });
    runSearch();
    input.focus();
  }

  // ---------- add-finished-by-URL dialog ----------
  function openFinishAddDialog() {
    openOverlay("#finish-add-dialog");
    var body = $("#finish-add-body");
    body.innerHTML =
      '<div class="field"><label for="fa-url">AniList URL or id</label>' +
      '<input type="text" id="fa-url" placeholder="https://anilist.co/anime/21/…"></div>' +
      '<div class="field"><label for="fa-date">Finished date (optional)</label>' +
      '<input type="date" id="fa-date"></div>' +
      '<div class="inline-error fa-error" hidden></div>' +
      '<div class="dialog-actions"><button type="button" id="fa-cancel">Cancel</button>' +
      '<button type="button" id="fa-add" class="primary">Add to finished</button></div>';
    $("#fa-cancel", body).onclick = function () { closeOverlay("#finish-add-dialog"); };
    $("#fa-add", body).onclick = function () {
      var errBox = $(".fa-error", body);
      errBox.hidden = true; errBox.textContent = "";
      var payload = { url_or_id: $("#fa-url", body).value.trim() };
      var dateVal = $("#fa-date", body).value;
      if (dateVal) payload.date = dateVal;
      api("/api/finish-add", { method: "POST", body: payload })
        .then(function (r) {
          closeOverlay("#finish-add-dialog");
          toast("Added “" + (r.title || "") + "” to finished.");
          loadLibrary();
        })
        .catch(function (err) {
          // 409 duplicate and any other failure: surface the server's words.
          errBox.hidden = false;
          errBox.textContent = err.message;
        });
    };
    $("#fa-url", body).focus();
  }

  // ---------- header controls ----------
  function syncNameModeButton() {
    $("#name-mode-btn").textContent = "Titles: " + (NAME_MODE_LABELS[state.nameMode] || state.nameMode);
  }
  $("#name-mode-btn").addEventListener("click", function () {
    var idx = NAME_MODES.indexOf(state.nameMode);
    var next = NAME_MODES[(idx + 1) % NAME_MODES.length];
    api("/api/name-mode", { method: "POST", body: { mode: next } })
      .then(function (r) {
        state.nameMode = r.name_mode;
        syncNameModeButton();
        loadLibrary().then(function () { if (state.detailKey) refreshDetail(); });
      })
      .catch(toastError);
  });

  $("#refresh-btn").addEventListener("click", function () {
    api("/api/refresh", { method: "POST", body: {} })
      .then(function () {
        toast("Refreshing metadata in the background…");
        syncAsked = true;
        pollSync();
      })
      .catch(toastError);
  });

  // Asks for details that are out of date. The server decides which, and
  // tries each show at most once an hour, so this is cheap to call often.
  function refreshStale() {
    api("/api/refresh", { method: "POST", body: { stale_only: true } })
      .then(function (r) { if (r.syncing) pollSync(); })
      .catch(function () { /* saved details stay on screen */ });
  }
  setInterval(function () { if (state.roots.length) refreshStale(); }, 600000);

  var syncAsked = false; // the user pressed the button, so show progress
  var syncPolling = false;
  function pollSync() {
    if (syncPolling) return;
    syncPolling = true;
    checkSync();
  }
  function checkSync() {
    api("/api/sync").then(function (s) {
      if (s.syncing) {
        if (syncAsked) toast("Refreshing metadata… " + s.done + "/" + s.total);
        setTimeout(checkSync, 1200);
        return;
      }
      var asked = syncAsked;
      syncPolling = false;
      syncAsked = false;
      loadLibrary().then(function () {
        if (s.failed) {
          toast("Details not refreshed for " + s.failed + " of " + s.total +
            " show" + (s.total === 1 ? "" : "s") + ": " + s.error, true);
        } else if (asked) {
          toast("Metadata refreshed.");
        }
      });
    }).catch(function () { syncPolling = false; syncAsked = false; });
  }

  $("#livechart-btn").addEventListener("click", function () { openExternal("livechart"); });
  $("#settings-btn").addEventListener("click", openSettings);
  $("#detail-back").addEventListener("click", function () {
    state.detailKey = null; state.detail = null;
    showView("library"); renderLibrary();
  });

  document.querySelectorAll("#tabs button[data-tab]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      state.tab = btn.getAttribute("data-tab");
      state.selectedKey = null;
      if (state.detailKey) {
        state.detailKey = null;
        state.detail = null;
        showView("library");
        window.scrollTo(0, 0);
      }
      renderLibrary();
    });
  });

  var searchTimer = null;
  $("#search").addEventListener("input", function (ev) {
    clearTimeout(searchTimer);
    var value = ev.target.value;
    searchTimer = setTimeout(function () {
      state.query = value.trim();
      renderLibrary();
    }, 120);
  });

  $("#sort-select").addEventListener("change", function (ev) {
    state.sort = ev.target.value;
    saveSort();
    renderLibrary();
  });
  function syncSortControls() {
    $("#sort-select").value = state.sort;
    $("#sort-dir-btn").textContent = state.sortDir === 1 ? "Asc" : "Desc";
  }
  syncSortControls();
  $("#sort-dir-btn").addEventListener("click", function () {
    state.sortDir = state.sortDir === 1 ? -1 : 1;
    saveSort();
    syncSortControls();
    renderLibrary();
  });

  // ---------- 5s version polling ----------
  function pollVersion() {
    return api("/api/version").then(function (r) {
      if (state.version === null) {
        state.version = r.version;
        return;
      }
      if (r.version !== state.version) {
        state.version = r.version;
        if (!setupEl.hidden) return; // picker flow owns its own state
        loadLibrary();
      }
    }).catch(function () { /* server busy/offline: try again next tick */ });
  }
  setInterval(pollVersion, 5000);

  // ---------- boot ----------
  loadLastWatched();
  api("/api/settings").then(function (s) {
    state.nameMode = s.name_mode || "folder";
    syncNameModeButton();
    if (s.settings_error) toast(s.settings_error, true);
  }).catch(function () { syncNameModeButton(); });
  loadLibrary();
})();
