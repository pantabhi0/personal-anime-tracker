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
  function episodes(n) { return n + " episode" + (n === 1 ? "" : "s"); }
  function shows(n) { return n + " show" + (n === 1 ? "" : "s"); }
  function initialOf(title) {
    var t = String(title || "?").trim();
    return t ? t.charAt(0).toUpperCase() : "?";
  }

  // ---------- icons ----------
  var ICONS = {
    play: '<path d="M7 4.5v15l12-7.5z" fill="currentColor" stroke="none"/>',
    heart: '<path d="M12 20S4 15 4 9.2A4.2 4.2 0 0 1 12 7a4.2 4.2 0 0 1 8 2.2C20 15 12 20 12 20z"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2.5V5M12 19v2.5M2.5 12H5M19 12h2.5M5.3 5.3 7 7M17 17l1.7 1.7M18.7 5.3 17 7M7 17l-1.7 1.7"/>',
    moon: '<path d="M20 14.5A8.5 8.5 0 0 1 9.5 4 8.5 8.5 0 1 0 20 14.5z"/>',
    settings: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
    back: '<path d="M14.5 5 8 12l6.5 7"/>',
    minus: '<path d="M6 12h12"/>',
    plus: '<path d="M6 12h12M12 6v12"/>',
    more: '<circle cx="6" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="18" cy="12" r="1.2"/>',
    folder: '<path d="M3.5 6.5h6l2 2.5h9v9.5h-17z"/>',
    check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
    undo: '<path d="M8.5 5 4 9.5 8.5 14M4 9.5h10a5.5 5.5 0 0 1 0 11h-3"/>',
    later: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7v5l3.5 2"/>',
    trash: '<path d="M4.5 7h15M9.5 7V4.5h5V7M6.5 7l1 12.5h9l1-12.5"/>',
  };
  function icon(name) {
    return '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.7"' +
      ' stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + ICONS[name] + "</svg>";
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
    moving: {}, // key -> true while a one-click move runs
    sorting: false,
    libraryScroll: 0, // where the library was when a show was opened
    episodePage: null, // chosen page of 100 episode blocks; null = the current one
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

  // ---------- motion ----------
  // Changes the page inside a browser view transition, which fades between
  // the two states and moves anything named in both. `from` and `to()` are
  // the same cover before and after, so it travels between them. Without
  // support, or with reduced motion, the change is simply made.
  var reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
  var movingCover = null;
  function markCover(el) {
    if (movingCover) movingCover.style.viewTransitionName = "";
    var box = el && el.getBoundingClientRect();
    movingCover = box && box.bottom > 0 && box.top < innerHeight ? el : null; // on screen only
    if (movingCover) movingCover.style.viewTransitionName = "cover";
  }
  function transition(update, from, to) {
    if (!document.startViewTransition || reducedMotion.matches) { update(); return; }
    markCover(from);
    document.startViewTransition(function () {
      update();
      markCover(to && to());
    }).ready.catch(function () { /* skipped by a newer one; the change is still made */ });
  }
  function heroCover() { return $("#detail .cover-plate"); }
  function cardCover(key) {
    var card = visibleCards().find(function (c) { return c.getAttribute("data-key") === key; });
    return card && $(".cover-plate, .stage-art, .cont-art, .row-art", card);
  }

  // ---------- view switching ----------
  var libraryEl = $("#library");
  var detailEl = $("#detail");
  var setupEl = $("#setup");

  function showView(which) {
    libraryEl.hidden = which !== "library";
    detailEl.hidden = which !== "detail";
    setupEl.hidden = which !== "setup";
    $("#tabs").hidden = $("#search").hidden = which === "setup";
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
      var size = state.entries.reduce(function (sum, e) { return sum + e.size; }, 0);
      $("#stats-line").textContent = "This week: " + episodes(s.episodes_this_week) + " across " +
        shows(s.shows_touched_this_week) + ", " + s.streak_days + "-day streak. This year: " +
        shows(s.finished_this_year) + " finished." + (size ? " " + fmtSize(size) + " on disk." : "");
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
  function hasRoot(kind) {
    return state.roots.some(function (r) { return r.kind === kind; });
  }

  function isReleased(e) {
    return e.status === "FINISHED" || e.status === "CANCELLED";
  }

  // Started, with an episode ready to play, and not put on hold.
  function isWatching(e) {
    return e.watched > 0 && !!e.next_on_disk && !e.finished && !e.on_hold && e.root_kind !== "later";
  }

  function matchesQuery(e) {
    if (!state.query) return true;
    var hay = [e.name, e.title, e.title_romaji, e.title_english, e.title_native]
      .filter(Boolean).join(" ").toLowerCase();
    return hay.indexOf(state.query.toLowerCase()) !== -1;
  }

  function byLastWatched(a, b) { // most recent first
    var la = state.lastWatchedByName[a.name] || 0;
    var lb = state.lastWatchedByName[b.name] || 0;
    if (la !== lb) return lb - la;
    return String(b.title || b.name).toLowerCase().localeCompare(String(a.title || a.name).toLowerCase());
  }

  function filteredEntries() {
    var list = state.entries.filter(function (e) {
      if (state.tab === "watching" && !isWatching(e)) return false;
      if (state.tab === "ongoing" && e.root_kind !== "ongoing") return false;
      if (state.tab === "later" && !(e.root_kind === "later" && !isReleased(e))) return false;
      if (state.tab === "completed" && e.root_kind !== "completed" && !(e.root_kind === "later" && isReleased(e))) return false;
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
      "last-watched": function (a, b) { return -byLastWatched(a, b); },
      "most-behind": function (a, b) {
        var ba = Math.max(0, (totalOf(a) || 0) - a.watched);
        var bb = Math.max(0, (totalOf(b) || 0) - b.watched);
        if (ba !== bb) return ba - bb;
        return String(a.title || a.name).toLowerCase().localeCompare(String(b.title || b.name).toLowerCase());
      },
    };
    if (state.tab === "watching") return list.sort(byLastWatched);
    var cmp = comparators[state.sort] || comparators.title;
    list.sort(function (a, b) { return dir * cmp(a, b); });
    return list;
  }

  // ---------- cover colors ----------
  // Each show is tinted with the strongest color of its cover, worked out
  // once per cover. Storage can be blocked; it is then worked out each visit.
  var coverColors = {};
  try { coverColors = JSON.parse(localStorage.getItem("coverColors")) || {}; } catch (e) { /* see above */ }

  function strongestColor(img) {
    var canvas = document.createElement("canvas");
    var w = canvas.width = 24, h = canvas.height = 36;
    var ctx = canvas.getContext("2d");
    ctx.drawImage(img, 0, 0, w, h);
    var px = ctx.getImageData(0, 0, w, h).data;
    var bins = {}; // 30 degrees of hue -> [weight, r, g, b]
    for (var i = 0; i < px.length; i += 4) {
      var r = px[i], g = px[i + 1], b = px[i + 2];
      var max = Math.max(r, g, b), spread = max - Math.min(r, g, b);
      if (!spread) continue;
      var hue = max === r ? ((g - b) / spread + 6) % 6 : max === g ? (b - r) / spread + 2 : (r - g) / spread + 4;
      var bin = bins[Math.floor(hue * 2)] || (bins[Math.floor(hue * 2)] = [0, 0, 0, 0]);
      bin[0] += spread; bin[1] += r * spread; bin[2] += g * spread; bin[3] += b * spread;
    }
    var best = Object.keys(bins).map(function (k) { return bins[k]; })
      .sort(function (a, b) { return b[0] - a[0]; })[0];
    return best ? "rgb(" + best.slice(1).map(function (v) { return Math.round(v / best[0]); }).join(" ") + ")" : "#808080";
  }

  // "load" does not bubble, so listen while it travels down.
  document.addEventListener("load", function (ev) {
    var cover = ev.target.getAttribute && ev.target.getAttribute("data-cover");
    if (!cover || coverColors[cover]) return;
    try { coverColors[cover] = strongestColor(ev.target); } catch (e) { return; }
    document.querySelectorAll(".tinted img[data-cover]").forEach(function (img) {
      if (img.getAttribute("data-cover") === cover) img.closest(".tinted").style.setProperty("--c", coverColors[cover]);
    });
    try { localStorage.setItem("coverColors", JSON.stringify(coverColors)); } catch (e) { /* see above */ }
  }, true);

  function tint(e) {
    return coverColors[e.cover] ? ' style="--c:' + esc(coverColors[e.cover]) + '"' : "";
  }

  function coverHtml(e, eager) {
    return e.cover
      ? '<img src="' + esc(e.cover) + '" data-cover="' + esc(e.cover) + '" alt=""' + (eager ? "" : ' loading="lazy"') + ">"
      : '<div class="initial-tile">' + esc(initialOf(e.title || e.name)) + "</div>";
  }

  // ---------- library rendering ----------
  // The latest aired episode of a show that is still airing, else 0.
  function releasedOf(e) {
    return e.status === "RELEASING" && e.next_episode ? e.next_episode - 1 : 0;
  }
  function hasTotal(e) { return e.total !== null && e.total !== undefined; }
  function progressOf(e) {
    return { watched: e.watched, total: hasTotal(e) ? e.total : Math.max(e.known, releasedOf(e)) };
  }
  // The last episode to draw. Files can be numbered past the total.
  function lastEpisode(e) {
    return e.numbers.reduce(function (a, b) { return Math.max(a, b); }, Math.max(progressOf(e).total, e.watched));
  }
  function episodeState(e, n) {
    return n <= e.watched ? "seen" : e.numbers.indexOf(n) !== -1 ? "ready" : "none";
  }
  var STATE_LABELS = { seen: "watched", ready: "ready to play", none: "not on disk" };

  function leftText(e) {
    var ready = e.numbers.filter(function (n) { return n > e.watched; }).length;
    if (e.finished) return "Finished";
    if (!e.watched) return ready ? episodes(ready) + " ready" : "Nothing on disk";
    var left = progressOf(e).total - e.watched;
    if (left > 0) return left + (hasTotal(e) || !releasedOf(e) ? " left" : " behind");
    return ready ? episodes(ready) + " ready" : "All watched";
  }

  function downloadedText(e) {
    var released = releasedOf(e);
    if (!released) return "";
    var latest = e.latest_downloaded === null || e.latest_downloaded === undefined ? e.known : e.latest_downloaded;
    return latest < released ? latest + " of " + released + " aired episodes downloaded" : "";
  }

  // The value the library is sorted by, so the order explains itself.
  function sortValue(e) {
    if (state.sort === "score") return e.score ? "score " + fmtScore(e.score) : "no score";
    if (state.sort === "year") return e.year ? String(e.year) : "no year";
    if (state.sort === "size") return fmtSize(e.size);
    if (state.sort === "last-watched") {
      return state.lastWatchedByName[e.name] ? "watched " + fmtDate(state.lastWatchedByName[e.name]) : "";
    }
    return "";
  }

  // Progress as one block per episode, or a smooth bar when there are too
  // many to tell apart.
  function stripHtml(e) {
    var last = lastEpisode(e);
    if (!last) return "";
    var ready = e.numbers.filter(function (n) { return n > e.watched; }).length;
    var label = ' role="img" aria-label="' + e.watched + " of " + last + " watched, " + ready + ' ready to play"';
    if (last > 26) {
      return '<div class="strip-bar"' + label + ' style="--a:' + (e.watched / last * 100) + "%;--b:" +
        ((e.watched + ready) / last * 100) + '%"></div>';
    }
    var blocks = "";
    for (var n = 1; n <= last; n++) blocks += '<i class="' + episodeState(e, n) + '"></i>';
    return '<div class="strip"' + label + ">" + blocks + "</div>";
  }

  function timeLeft(e) {
    if (!e.minutes_left || e.finished) return "";
    var hours = Math.round(e.minutes_left / 60);
    return e.minutes_left < 60 ? "about " + e.minutes_left + " min"
      : "about " + hours + (hours === 1 ? " hour" : " hours");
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
    var label = diff === 0 ? "Airs today" : diff === 1 ? "Airs tomorrow" : "Airs " + WEEKDAYS[d.getDay()];
    var when = d.toLocaleString(undefined, {
      weekday: "short", month: "short", day: "numeric",
      hour: "numeric", minute: "2-digit"
    });
    return '<span class="tag" title="Next episode ' + esc(when) + '">' + label + "</span>";
  }

  // Opening tag shared by every clickable show in the library.
  function cardOpen(e, cls) {
    return '<div class="card tinted ' + cls + (state.selectedKey === e.key ? " selected" : "") +
      '" tabindex="-1" data-key="' + esc(e.key) + '"' + tint(e) + ">";
  }
  function cardTitle(e) {
    return '<h3><button type="button" class="open-show">' + esc(e.title || e.name) + "</button></h3>";
  }
  function playBtn(e, cls, text) {
    if (!e.next_on_disk) return "";
    return '<button type="button" class="play ' + cls + '" data-item="' + e.next_index + '" aria-label="' +
      esc("Play episode " + e.next_on_disk + " of " + (e.title || e.name)) + '">' + icon("play") + text + "</button>";
  }
  function missingHtml(e) {
    return warnsMissing(e) ? '<p class="warn-text">' + esc(missingText(e)) + "</p>" : "";
  }

  function stageHtml(e) {
    return cardOpen(e, "stage") + '<div class="stage-text"><p>Pick up where you left off</p>' + cardTitle(e) +
      stripHtml(e) + '<div class="cta">' + playBtn(e, "primary", "Play episode " + esc(e.next_on_disk)) +
      "<span>" + esc([leftText(e), timeLeft(e)].filter(Boolean).join(", ")) + "</span></div>" + missingHtml(e) +
      '</div><div class="stage-art">' + coverHtml(e, true) + "</div></div>";
  }

  function continueHtml(e) {
    return cardOpen(e, "cont") + '<div class="cont-art">' + coverHtml(e) + '</div><div class="cont-text">' +
      cardTitle(e) + "<p>" + esc(leftText(e)) + "</p>" + missingHtml(e) + stripHtml(e) + "</div>" +
      playBtn(e, "round", esc(e.next_on_disk)) + "</div>";
  }

  // Where the one-click button takes a show, or null where there is no button.
  function moveTarget(e) {
    if (e.root_kind === "ongoing" && hasRoot("later")) return "later";
    if (e.root_kind === "later" && hasRoot("ongoing")) return "ongoing";
    return null;
  }
  function moveLabel(target) { return target === "later" ? "Move to Later" : "Move to Ongoing"; }
  function moveIcon(target) { return icon(target === "later" ? "later" : "undo"); }
  function moveAttrs(e) {
    return ' data-move="' + esc(e.key) + '"' + (state.moving[e.key] ? " disabled" : "");
  }
  function cardMoveBtn(e, title) {
    var target = moveTarget(e);
    if (!target) return "";
    return '<button type="button" class="card-move"' + moveAttrs(e) + ' aria-label="' +
      esc("Move " + title + " to " + (target === "later" ? "Later" : "Ongoing")) + '" title="' + moveLabel(target) + '">' +
      moveIcon(target) + "</button>";
  }

  function setMoving(key, on) {
    if (on) state.moving[key] = true; else delete state.moving[key];
    document.querySelectorAll("[data-move]").forEach(function (btn) {
      if (btn.getAttribute("data-move") === key) btn.disabled = on;
    });
  }

  function moveShow(e) {
    if (state.moving[e.key]) return;
    var target = moveTarget(e);
    var dests = state.roots.filter(function (r) { return r.kind === target; });
    if (dests.length > 1) { openMoveDialog(e); return; }
    runMove(e, dests[0].path);
  }

  function moveDialogShows(key) {
    return !$("#move-dialog").hidden && $("#move-body").getAttribute("data-key") === key;
  }

  function runMove(show, dest) {
    if (state.moving[show.key]) return;
    setMoving(show.key, true);
    api("/api/move", { method: "POST", body: { key: show.key, dest_root: dest } })
      .then(function (r) {
        delete state.moving[show.key];
        // Stale now, whether it started the move or was opened during it.
        if (moveDialogShows(show.key)) closeOverlay("#move-dialog");
        return afterMove(show, r);
      })
      .catch(function (err) {
        setMoving(show.key, false);
        if (!moveDialogShows(show.key)) { toastError(err); return; }
        // Collision and other server errors are shown verbatim.
        var errBox = $("#move-body .move-error");
        errBox.hidden = false;
        errBox.textContent = err.message;
      });
  }

  // Stays in the current view; only a view of the moved show follows it.
  function afterMove(show, r) {
    if (state.detailKey === show.key) state.detailKey = r.key;
    if (state.selectedKey === show.key) state.selectedKey = r.key;
    return loadLibrary().then(function () {
      var moved = state.entries.find(function (e) { return e.key === r.key; });
      toast(r.warning || (moved ? movedText(moved, r.folder) : "Moved."), !!r.warning);
    });
  }

  function movedText(e, folder) {
    if (e.root_kind !== "later") return "Moved to " + (e.root_kind === "ongoing" ? "Ongoing." : "Completed.");
    var text = "Moved to Later" + (folder ? ", in " + folder : "") + ".";
    if (isReleased(e)) {
      text += " Find it under Completed, because " +
        (e.status === "CANCELLED" ? "it was cancelled." : "it has finished airing.");
    }
    return text;
  }

  function sortLineHtml() {
    var n = state.entries.filter(function (e) { return e.needs_sorting; }).length;
    if (!n) return "";
    return '<div class="library-head"><p>' + shows(n) + (n === 1 ? " is" : " are") +
      ' not in a season folder yet.</p><button type="button" class="quiet" id="sort-later"' +
      (state.sorting ? " disabled" : "") + ">" + (n === 1 ? "Sort it" : "Sort them") + "</button></div>";
  }

  function sortLater() {
    state.sorting = true;
    $("#sort-later").disabled = true;
    api("/api/sort-later", { method: "POST", body: {} })
      .then(function (r) {
        state.sorting = false;
        return loadLibrary().then(function () {
          var text = "Sorted " + shows(r.sorted) + " into season folders." +
            r.failed.map(function (f) { return " Could not move " + f.name + ": " + f.error; }).join("") +
            (r.warning ? " " + r.warning : "");
          toast(text, r.failed.length > 0 || !!r.warning);
        });
      })
      .catch(function (err) {
        state.sorting = false;
        renderLibrary();
        toastError(err);
      });
  }

  function tileHtml(e) {
    var title = e.title || e.name;
    var lines = [leftText(e), sortValue(e)].filter(Boolean).join(", ");
    return cardOpen(e, "tile") + '<div class="cover-plate">' + coverHtml(e) +
      (e.on_hold ? '<span class="tag">On hold</span>' : airingChip(e)) +
      '<button type="button" class="card-fav' + (e.favorite ? " is-fav" : "") + '" aria-pressed="' + !!e.favorite +
        '" aria-label="' + esc("Favorite " + title) + '" title="Favorite">' + icon("heart") + "</button>" +
      cardMoveBtn(e, title) +
      playBtn(e, "over", "Play episode " + esc(e.next_on_disk)) + "</div>" +
      cardTitle(e) + stripHtml(e) + "<p>" + esc(lines) + "</p>" +
      (downloadedText(e) ? "<p>" + esc(downloadedText(e)) + "</p>" : "") + missingHtml(e) + "</div>";
  }

  // One row of the Watching tab: a bar for what is watched, then an episode
  // per slot. A long show spends its slots on the episodes that come next.
  var SLOTS = 13;
  function sheetRowHtml(e) {
    var last = lastEpisode(e), left = last - e.watched, first = e.watched + 1;
    var bar, shown, html = "";
    if (last <= SLOTS) { bar = e.watched; shown = left; }
    else if (left <= SLOTS - 4) { bar = Math.min(e.watched, SLOTS - left); shown = left; }
    else {
      bar = Math.min(e.watched, 4);
      shown = SLOTS - 1 - bar;
      if (e.next_on_disk >= first + shown) first = Math.min(e.next_on_disk, last - shown + 1);
    }
    for (var n = first; n < first + shown; n++) {
      var st = episodeState(e, n);
      if (n === e.next_on_disk) html += playBtn(e, "slot next", esc(n));
      else if (st === "ready") {
        html += '<button type="button" class="play slot ready" tabindex="-1" data-item="' + e.numbers.indexOf(n) +
          '" aria-label="Play episode ' + n + '" title="Play episode ' + n + '"><b>' + n + "</b></button>";
      } else html += '<span class="slot" title="Episode ' + n + ": " + STATE_LABELS[st] + '">' + n + "</span>";
    }
    var more = last - (first + shown - 1);
    return cardOpen(e, "row") + '<div class="row-art">' + coverHtml(e) + '</div><div class="row-text">' + cardTitle(e) +
      "<p>" + esc([e.watched + " watched", leftText(e), timeLeft(e)].filter(Boolean).join(", ")) + "</p>" +
      missingHtml(e) + stripHtml(e) + '</div><span class="done" style="grid-column:span ' + bar + '"></span>' + html +
      (more > 0 ? '<button type="button" class="slot open-show" tabindex="-1" title="See all episodes">+' + more + "</button>" : "") +
      "</div>";
  }

  // Tiles under a heading per season, newest first. The headings sit in the
  // grid itself, so the arrow keys still move by position across them.
  var SEASONS = ["Winter", "Spring", "Summer", "Fall"];
  function seasonGridHtml(list) {
    function rank(season) {
      if (!season) return -1;
      var part = season.split(" ");
      return Number(part[1]) * 4 + SEASONS.indexOf(part[0]);
    }
    var groups = {};
    list.forEach(function (e) { (groups[e.season || ""] = groups[e.season || ""] || []).push(e); });
    return Object.keys(groups)
      .sort(function (a, b) { return rank(b) - rank(a); })
      .map(function (season) {
        return '<h2 class="season-head">' + esc(season || "Season unknown") + "</h2>" + groups[season].map(tileHtml).join("");
      }).join("");
  }

  function renderLibrary() {
    var hasLater = hasRoot("later");
    if (state.tab === "later" && !hasLater) state.tab = "all";
    $('#tabs button[data-tab="later"]').hidden = !hasLater;
    document.querySelectorAll("#tabs button[data-tab]").forEach(function (btn) {
      var on = btn.getAttribute("data-tab") === state.tab;
      btn.classList.toggle("active", on);
      if (on) btn.setAttribute("aria-current", "true"); else btn.removeAttribute("aria-current");
    });

    var grid = $("#grid");
    var lead = $("#lead");
    var head = $("#library-head");
    var finishedList = $("#finished-list");
    var empty = $("#library-empty");
    var isFinished = state.tab === "finished";
    grid.hidden = isFinished;
    finishedList.hidden = !isFinished;
    lead.innerHTML = "";
    if (isFinished) {
      head.hidden = empty.hidden = true;
      renderFinished(finishedList);
      return;
    }

    if ((state.tab === "later" || state.tab === "completed") && !state.query) lead.innerHTML = sortLineHtml();

    var list = filteredEntries();
    empty.hidden = list.length > 0;
    head.hidden = !list.length || state.tab === "watching"; // Watching has its own order
    if (!list.length) {
      empty.textContent = state.query
        ? "No shows match that search."
        : state.tab === "watching"
          ? "Nothing in progress. Shows you have started appear here while they have an episode ready to play."
          : state.tab === "favorites"
            ? "No favorites yet. Use the heart on a cover to add one."
            : state.tab === "later"
              ? "Nothing here. Shows you move to Later stay here until they finish airing."
              : state.tab === "completed" && hasLater
                ? "Nothing here yet. Shows you move to Later appear here once they have finished airing."
                : "No shows here yet. Add a library folder in Settings.";
    }

    if (state.tab === "watching") {
      grid.className = "sheet";
      grid.innerHTML = list.map(sheetRowHtml).join("") + (list.length
        ? '<p class="legend"><i class="done"></i>Watched <b>5</b>Ready to play <span>6</span>Not on disk</p>' : "");
      return;
    }

    var watching = state.tab === "all" && !state.query
      ? list.filter(isWatching).sort(byLastWatched) : [];
    if (watching.length) {
      list = list.filter(function (e) { return !isWatching(e); });
      var more = watching.slice(1, 7);
      lead.innerHTML = stageHtml(watching[0]) + (more.length
        ? '<div class="library-head"><h2>Continue watching</h2>' +
          (watching.length > 7 ? '<button type="button" class="quiet" id="see-watching">See all ' + watching.length + "</button>" : "") +
          '</div><div class="cont-grid">' + more.map(continueHtml).join("") + "</div>"
        : "");
      head.hidden = !list.length;
    }
    $("#library-title").textContent = watching.length ? "Everything else" : shows(list.length);
    grid.className = "grid";
    grid.innerHTML = state.tab === "completed" && hasLater ? seasonGridHtml(list) : list.map(tileHtml).join("");
  }

  function openTab(tab) {
    if (tab === state.tab && !state.detailKey) { window.scrollTo(0, 0); return; }
    state.tab = tab;
    state.selectedKey = null;
    state.detailKey = null;
    state.detail = null;
    transition(function () {
      showView("library");
      renderLibrary();
      // Gone at the next render, so the bars are only drawn on arrival.
      if (tab === "watching") $("#grid").classList.add("arriving");
      window.scrollTo(0, 0);
    });
  }

  $("#library").addEventListener("click", function (ev) {
    if (ev.target.closest("#see-watching")) {
      openTab("watching");
      return;
    }
    if (ev.target.closest("#sort-later")) {
      sortLater();
      return;
    }
    var card = ev.target.closest(".card");
    if (!card) return;
    var key = card.getAttribute("data-key");
    var play = ev.target.closest(".play");
    var fav = ev.target.closest(".card-fav");
    if (play) {
      playItem(key, Number(play.getAttribute("data-item")));
    } else if (fav) {
      if (fav.disabled) return;
      fav.disabled = true;
      toggleFavorite(key).then(function () { fav.disabled = false; });
    } else if (ev.target.closest(".card-move")) {
      moveShow(state.entries.find(function (e) { return e.key === key; }));
    } else {
      selectEntry(key, false);
      openDetail(key);
    }
  });

  function renderFinished(container) {
    var rows = state.finished.slice().sort(function (a, b) {
      return (b.finished_at || 0) - (a.finished_at || 0);
    });
    var totalEps = 0;
    rows.forEach(function (f) { if (typeof f.total === "number") totalEps += f.total; });
    var html = '<div class="finished-head">' +
      "<h2>Finished</h2>" +
      '<span class="muted">' + shows(rows.length) + ", " + episodes(totalEps) + "</span>" +
      '<button type="button" id="finish-add-open" class="primary">Add by AniList link…</button>' +
      "</div>";
    if (!rows.length) {
      html += '<p class="empty-note">Nothing finished yet. Mark a show finished from its detail view, or add one by AniList URL.</p>';
    } else {
      html += rows.map(function (f) {
        var thumb = f.cover
          ? '<img src="' + esc(f.cover) + '" alt="">'
          : '<div class="initial-tile">' + esc(initialOf(f.title || f.name)) + "</div>";
        var meta = [fmtDate(f.finished_at),
          (f.total !== null && f.total !== undefined ? episodes(f.total) : ""),
          f.rewatches ? "rewatched " + f.rewatches + (f.rewatches === 1 ? " time" : " times") : ""].filter(Boolean).join(", ");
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
    var fromLibrary = !libraryEl.hidden;
    if (fromLibrary) state.libraryScroll = window.scrollY;
    state.detailKey = key;
    state.selectedKey = key;
    state.deleteTicks = {};
    state.episodePage = null;
    api("/api/show?key=" + encodeURIComponent(key)).then(function (show) {
      if (state.detailKey !== key) return; // another view took over
      transition(function () {
        if (state.detailKey !== key) return;
        state.detail = show;
        showView("detail");
        renderDetail(show);
        window.scrollTo(0, 0);
      }, fromLibrary ? cardCover(key) : heroCover(), heroCover);
    }).catch(function (err) {
      if (state.detailKey !== key) return;
      state.detailKey = null;
      showView(state.roots.length ? "library" : "setup");
      renderLibrary();
      toastError(err);
    });
  }

  // Back to the library, where it was left.
  function closeDetail() {
    var key = state.detailKey;
    state.detailKey = null;
    state.detail = null;
    transition(function () {
      showView("library");
      renderLibrary();
      window.scrollTo(0, state.libraryScroll || 0);
    }, heroCover(), function () { return cardCover(key); });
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

  // Numbered blocks, one per episode; a hundred at a time for long shows.
  var PAGE = 100;
  function blocksHtml(show) {
    var last = lastEpisode(show);
    if (!last) return "";
    var pages = Math.ceil(last / PAGE);
    var current = Math.min(pages - 1, Math.floor(show.watched / PAGE));
    var page = state.episodePage === null ? current : Math.min(state.episodePage, pages - 1);
    var html = "";
    if (pages > 1) {
      var previous = -1;
      html += '<div class="ranges" role="group" aria-label="Episode range">';
      for (var i = 0; i < pages; i++) {
        // The first, the last, and those around the open and current ones.
        if (i > 0 && i < pages - 1 && Math.abs(i - page) > 1 && i !== current) continue;
        if (i - previous > 1) html += "<span>…</span>";
        previous = i;
        html += '<button type="button" data-page="' + i + '" aria-pressed="' + (i === page) + '">' +
          (i * PAGE + 1) + "–" + Math.min(last, (i + 1) * PAGE) + "</button>";
      }
      html += "</div>";
    }
    html += '<div class="blocks" style="--cols:' + (last <= SLOTS ? last : last <= SLOTS * 2 ? SLOTS : 20) + '">';
    for (var n = page * PAGE + 1; n <= Math.min(last, (page + 1) * PAGE); n++) {
      var st = episodeState(show, n);
      var index = show.numbers.indexOf(n);
      // The table below plays the same files, so these stay out of the Tab order.
      html += index === -1
        ? '<span class="' + st + '" title="Episode ' + n + ": " + STATE_LABELS[st] + '">' + n + "</span>"
        : '<button type="button" tabindex="-1" class="' + st + '" data-item="' + index +
          '" aria-label="Play episode ' + n + '" title="Play episode ' + n + '">' + n + "</button>";
    }
    return html + "</div>";
  }

  function factsText(show) {
    var facts = [show.year, hasTotal(show) ? episodes(show.total) : "", (show.genres || []).join(", ")]
      .filter(Boolean).join(", ");
    if (facts) facts += ".";
    if (show.score !== null && show.score !== undefined) facts += " Scored " + fmtScore(show.score) + " on AniList.";
    return facts.trim();
  }

  function statusText(show) {
    var parts = [];
    if (show.finished) {
      parts.push("Finished" + (show.finished_at ? " " + fmtDate(show.finished_at) : "") +
        (show.rewatches ? ", rewatched " + show.rewatches + (show.rewatches === 1 ? " time" : " times") : ""));
    }
    if (show.on_hold) parts.push("On hold");
    if (show.next_airing_at) {
      parts.push("Episode " + (show.next_episode || "") + " airs " + fmtDateTime(show.next_airing_at));
    }
    if (downloadedText(show)) parts.push(downloadedText(show));
    parts.push(show.available ? episodes(show.available) + " on disk, " + fmtSize(show.size) : "Nothing on disk");
    if (timeLeft(show)) parts.push(timeLeft(show).replace(/^a/, "A") + " left");
    return parts.join(". ") + ".";
  }

  function renderDetail(show) {
    var p = progressOf(show);
    var altTitles = [show.title_romaji, show.title_english, show.title_native]
      .filter(function (t, i, arr) { return t && arr.indexOf(t) === i && t !== show.title; });

    var synopsis = show.description
      ? '<p class="synopsis">' + safeDescriptionHtml(show.description) + "</p>"
      : "";

    var itemsHtml = "";
    var lastGroup = null;
    (show.items || []).forEach(function (item) {
      if (item.group && item.group !== lastGroup) {
        if (item.group !== ".") itemsHtml += '<tr class="group-row"><td colspan="5">' + esc(item.group) + "</td></tr>";
        lastGroup = item.group;
      }
      var rowClass = item.number <= show.watched ? ' class="watched-row"' : "";
      var noDelete = item.deletable ? "" : " disabled";
      var ticked = item.deletable && state.deleteTicks[tickKey(item)] ? " checked" : "";
      itemsHtml += "<tr" + rowClass + ' data-index="' + item.index + '">' +
        '<td><input type="checkbox" class="ep-tick" aria-label="' + esc("Select " + item.label) + '"' + ticked + noDelete + "></td>" +
        '<td class="num">' + esc(item.number) + "</td>" +
        "<td>" + esc(item.label) + (item.kind === "disc" ? ' <span class="muted">(disc)</span>' : "") + "</td>" +
        '<td class="num">' + esc(fmtSize(item.size)) + "</td>" +
        '<td class="row-actions">' +
          '<button type="button" class="icon-btn ep-play" aria-label="' + esc("Play " + item.label) + '" title="Play">' + icon("play") + "</button>" +
          '<button type="button" class="icon-btn ep-watch" aria-label="' + esc("Watched through " + item.label) + '" title="Watched through here">' + icon("check") + "</button>" +
          '<button type="button" class="icon-btn ep-reveal" aria-label="' + esc("Show " + item.label + " in its folder") + '" title="Show in folder">' + icon("folder") + "</button>" +
          '<button type="button" class="icon-btn ep-delete" aria-label="' + esc("Delete " + item.label) + '" title="Delete"' + noDelete + ">" + icon("trash") + "</button>" +
        "</td></tr>";
    });
    if (!(show.items || []).length) {
      itemsHtml = '<tr><td colspan="5" class="muted">No playable files in this folder.</td></tr>';
    }

    var historyHtml = (show.history || []).map(function (rec) {
      var when = fmtDateTime(rec.ts);
      var range = (rec.from !== undefined && rec.to !== undefined)
        ? "Episode " + esc(rec.from) + " to " + esc(rec.to)
        : "";
      return "<li>" + range +
        ' <span class="h-meta">' + esc([when, rec.kind === "undo" ? "undone" : ""].filter(Boolean).join(", ")) + "</span></li>";
    }).join("");
    if (!historyHtml) historyHtml = '<li class="muted">No progress changes yet.</li>';

    var hasDetails = !!(show.title_romaji || show.title_english || show.total || show.score || show.status || show.description);

    $("#detail-body").innerHTML =
      '<article class="hero tinted"' + tint(show) + ">" +
        '<div class="cover-plate">' + coverHtml(show, true) + "</div>" +
        '<div class="hero-main">' +
          "<h1>" + esc(show.title || show.name) + "</h1>" +
          (altTitles.length ? '<p class="alt-titles">' + altTitles.map(function (a) { return "<span>" + esc(a) + "</span>"; }).join("") + "</p>" : "") +
          (factsText(show) ? "<p>" + esc(factsText(show)) + "</p>" : "") +
          '<div class="cta">' +
            (show.next_on_disk
              ? '<button type="button" id="play-next-btn" class="primary">' + icon("play") + "Play episode " + esc(show.next_on_disk) + "</button>"
              : "") +
            '<div class="stepper" role="group" aria-label="Watched episodes">' +
              '<button type="button" id="watch-minus" class="icon-btn" aria-label="One less watched"' + (show.watched <= 0 ? " disabled" : "") + ">" + icon("minus") + "</button>" +
              '<input type="number" id="watch-set-input" min="0" value="' + esc(show.watched) + '" aria-label="Watched count">' +
              "<span>of " + esc(p.total ? lastEpisode(show) : "?") + " watched</span>" +
              '<button type="button" id="watch-plus" class="icon-btn" aria-label="One more watched">' + icon("plus") + "</button>" +
              '<button type="button" id="watch-undo" class="icon-btn" aria-label="Undo last progress change" title="Undo last progress change (u)">' + icon("undo") + "</button>" +
            "</div>" +
          "</div>" +
          '<div id="blocks">' + blocksHtml(show) + "</div>" +
          "<p>" + esc(statusText(show)) + "</p>" +
          (show.missing.length
            ? '<p class="missing-note">' +
                (show.hide_missing ? "Missing-episode warning hidden for this show. " : '<span class="warn-text">' + esc(missingText(show)) + ".</span> ") +
                '<button type="button" id="missing-btn" class="quiet">' +
                (show.hide_missing ? "Show again" : "Hide for this show") + "</button></p>"
            : "") +
          synopsis + relatedHtml(show) +
          '<div class="detail-actions">' +
            '<button type="button" id="fav-btn" class="quiet' + (show.favorite ? " is-fav" : "") + '" aria-pressed="' + !!show.favorite + '">' + icon("heart") + (show.favorite ? "Favorited" : "Favorite") + "</button>" +
            '<button type="button" id="open-folder-btn" class="quiet">' + icon("folder") + "Open folder</button>" +
            (moveTarget(show)
              ? '<button type="button" id="move-to-btn" class="quiet"' + moveAttrs(show) + ">" + moveIcon(moveTarget(show)) + moveLabel(moveTarget(show)) + "</button>"
              : "") +
            (show.finished
              ? '<button type="button" id="rewatch-btn" class="quiet">' + icon("check") + "Log a rewatch</button>"
              : '<button type="button" id="finish-btn" class="quiet">' + icon("check") + "Mark finished</button>") +
            '<details class="menu"><summary class="quiet">' + icon("more") + "More</summary>" +
              '<div class="menu-items">' +
                (show.finished ? '<button type="button" id="unfinish-btn">Unmark finished</button>' : "") +
                '<button type="button" id="hold-btn">' + (show.on_hold ? "Take off hold" : "Put on hold") + "</button>" +
                '<button type="button" id="move-btn">Move to another library folder…</button>' +
                '<button type="button" id="refresh-one-btn">Refresh details</button>' +
                '<button type="button" id="pin-btn">' + (hasDetails ? "Re-pin to another AniList entry…" : "Pin to an AniList entry…") + "</button>" +
                '<button type="button" id="unpin-btn"' + (hasDetails ? "" : " disabled") + ">Unpin from AniList</button>" +
                '<button type="button" id="anilist-link">Open on AniList</button>' +
                '<button type="button" id="nyaa-link">Search on Nyaa</button>' +
              "</div></details>" +
          "</div>" +
        "</div>" +
      "</article>" +
      '<div class="detail-grid">' +
        '<section class="episodes">' +
          '<div class="ep-head"><h2>Episodes on disk</h2>' +
            '<button type="button" id="delete-watched-btn" class="quiet"' + (watchedItems(show).length ? "" : " disabled") + ">Delete watched…</button>" +
            '<button type="button" id="delete-selected-btn" class="quiet"></button>' +
          "</div>" +
          '<table class="ep-table"><tbody>' + itemsHtml + "</tbody></table></section>" +
        '<aside class="side-col"><h2>Recent history</h2>' +
          '<ul class="history-list">' + historyHtml + "</ul></aside>" +
      "</div>";

    wireDetail(show);
    animateProgress(show);
  }

  // Newly watched blocks fill one after another. A change renders the page
  // more than once, so a later render picks the animation up where it was.
  var progress = { key: null, watched: 0, from: 0, at: 0 };
  function animateProgress(show) {
    if (progress.key !== show.key || show.watched !== progress.watched) {
      progress = {
        key: show.key, watched: show.watched, at: performance.now(),
        from: progress.key === show.key ? progress.watched : show.watched
      };
    }
    var elapsed = performance.now() - progress.at;
    if (reducedMotion.matches || elapsed > 700) return;
    var count = show.watched - progress.from;
    document.querySelectorAll("#blocks .seen").forEach(function (block) {
      var place = Number(block.textContent) - progress.from - 1;
      if (place < 0) return;
      block.animate(
        [{ opacity: 0.25, transform: "scale(0.7)" }, { opacity: 1, transform: "none" }],
        { duration: 260, delay: place * Math.min(35, 400 / count), easing: "cubic-bezier(0.2, 0.8, 0.2, 1)", fill: "backwards" }
      ).currentTime = elapsed;
    });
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
    var minus = $("#watch-minus");
    if (minus) minus.onclick = function () { setWatched(Math.max(0, show.watched - 1)); };
    $("#watch-plus").onclick = function () { setWatched(show.watched + 1); };
    $("#watch-set-input").onchange = function () {
      var v = parseInt(this.value, 10);
      if (isNaN(v) || v < 0) {
        this.value = show.watched;
        toast("Enter a count of 0 or more.", true);
        return;
      }
      if (v !== show.watched) setWatched(v);
    };
    $("#blocks").onclick = function (ev) {
      var btn = ev.target.closest("button");
      if (!btn) return;
      if (btn.hasAttribute("data-item")) { playItem(show.key, Number(btn.getAttribute("data-item"))); return; }
      state.episodePage = Number(btn.getAttribute("data-page"));
      this.innerHTML = blocksHtml(show);
      $('[data-page="' + state.episodePage + '"]', this).focus();
    };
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
    if ($("#move-to-btn")) $("#move-to-btn").onclick = function () { moveShow(show); };
    $("#move-btn").onclick = function () { openMoveDialog(show); };
    $("#pin-btn").onclick = function () { openPinDialog(show); };
    $("#unpin-btn").onclick = function () {
      api("/api/unpin", { method: "POST", body: { key: show.key } })
        .then(function () { return afterDetailMutation("Unpinned."); })
        .catch(toastError);
    };
    $("#refresh-one-btn").onclick = function () {
      toast("Refreshing details…");
      api("/api/refresh-one", { method: "POST", body: { key: show.key } })
        .then(function (r) {
          return afterDetailMutation(r.matched
            ? "Details refreshed."
            : "No matching AniList entry found. You can pin one yourself under More.");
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
    btn.textContent = "Delete " + count + " selected…";
    btn.hidden = count === 0;
  }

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
      var unsure = mode === "watched" && (item.group !== "." || item.special);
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
    return Array.prototype.slice.call(document.querySelectorAll("#library .card"));
  }
  function selectEntry(key, focus) {
    state.selectedKey = key;
    visibleCards().forEach(function (card) {
      var on = card.getAttribute("data-key") === key;
      card.classList.toggle("selected", on);
      if (on && focus) { card.focus(); card.scrollIntoView({ block: "nearest" }); }
    });
  }
  // Rows differ in width and count, so up and down go by position on screen:
  // the nearest row that way, then the closest card in it.
  function moveSelection(deltaCols, deltaRows) {
    var cards = visibleCards();
    if (!cards.length) return;
    var idx = cards.findIndex(function (c) { return c.getAttribute("data-key") === state.selectedKey; });
    var next = cards[idx < 0 ? 0 : Math.max(0, Math.min(cards.length - 1, idx + deltaCols))];
    if (idx >= 0 && deltaRows) {
      var from = cards[idx].getBoundingClientRect();
      var best = Infinity;
      cards.forEach(function (card) {
        var box = card.getBoundingClientRect();
        var down = (box.top - from.top) * deltaRows;
        if (down < 1) return;
        var score = down * 10000 + Math.abs(box.left - from.left);
        if (score < best) { best = score; next = card; }
      });
    }
    selectEntry(next.getAttribute("data-key"), true);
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
      var menu = $("details.menu[open]");
      if (menu) { menu.open = false; $("summary", menu).focus(); return; }
      if (state.detailKey) closeDetail();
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
        if (document.activeElement.closest("button, a, summary")) break; // Enter presses it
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
      ["completed", "ongoing", "later"].forEach(function (k) {
        var btn = $(".kind-" + k, ctx.container);
        if (btn) btn.classList.toggle("active", kind === k);
      });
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
        var upBtn = $(".picker-up", ctx.container);
        if (upBtn) upBtn.disabled = !data.parent;
        var dirs = $(".picker-dirs", ctx.container);
        dirs.innerHTML = (data.dirs || []).length
          ? data.dirs.map(function (d) {
              return '<button type="button" class="picker-dir" data-path="' + esc(d.path) + '">' + esc(d.name) + "</button>";
            }).join("")
          : '<div class="muted picker-none">No subfolders.</div>';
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
        '<div class="picker-error" hidden></div>' +
        '<div class="picker-dirs"></div>' +
        '<div class="picker-foot">' +
          '<input type="text" class="picker-paste" placeholder="Paste a folder path…" aria-label="Paste a folder path">' +
          '<span class="kind-toggle" role="group" aria-label="Root type">' +
            '<button type="button" class="kind-completed active">Completed</button>' +
            '<button type="button" class="kind-ongoing">Ongoing</button>' +
            '<button type="button" class="kind-later">Later</button>' +
          "</span>" +
          '<button type="button" class="primary picker-add">Add this folder</button>' +
        "</div>" +
      "</div>";
    $(".kind-completed", container).onclick = function () { ctx.setKind("completed"); };
    $(".kind-ongoing", container).onclick = function () { ctx.setKind("ongoing"); };
    $(".kind-later", container).onclick = function () { ctx.setKind("later"); };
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
    body.setAttribute("data-key", show.key);
    var sourcePath = show.key || "";
    var roots = state.roots.length ? state.roots : [];
    var rows = roots.map(function (r) {
      var isCurrent = r.path === show.root_path;
      return '<div class="move-root-row' + (isCurrent ? "" : " selectable") + '" data-path="' + esc(r.path) + '"' +
        (isCurrent ? ' data-current="1"' : "") + ">" +
        '<span class="kind-badge ' + esc(r.kind) + '">' + esc(r.kind) + "</span>" +
        '<span class="path">' + esc(r.path) + "</span>" +
        (isCurrent ? '<span class="muted">Current</span>' : "") +
        "</div>";
    }).join("");
    body.innerHTML =
      '<div class="field"><label>Source</label><div class="path-display">' + esc(sourcePath) + "</div></div>" +
      '<div class="field"><label>Destination library folder</label>' + rows + "</div>" +
      '<div class="move-confirm muted">Pick a destination folder.</div>' +
      '<div class="inline-error move-error" hidden></div>' +
      '<div class="dialog-actions"><button type="button" id="move-cancel">Cancel</button>' +
      '<button type="button" id="move-confirm" class="primary" disabled>Move entry</button></div>';
    var chosen = null;
    body.querySelectorAll(".move-root-row.selectable").forEach(function (row) {
      row.addEventListener("click", function () {
        body.querySelectorAll(".move-root-row").forEach(function (r) { r.classList.remove("selected"); });
        row.classList.add("selected");
        chosen = row.getAttribute("data-path");
        $(".move-confirm", body).textContent = "Move “" + (show.name || "") + "” to " + chosen;
        var confirm = $("#move-confirm", body);
        confirm.setAttribute("data-move", show.key); // so setMoving covers it
        confirm.disabled = !!state.moving[show.key];
        var errBox = $(".move-error", body);
        errBox.hidden = true; errBox.textContent = "";
      });
    });
    $("#move-cancel", body).onclick = function () { closeOverlay("#move-dialog"); };
    $("#move-confirm", body).onclick = function () {
      if (!chosen) return;
      var errBox = $(".move-error", body);
      errBox.hidden = true; errBox.textContent = "";
      runMove(show, chosen);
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
          var meta = [r.year, r.score !== null && r.score !== undefined ? "Score " + fmtScore(r.score) : "", r.title_native]
            .filter(Boolean).join(", ");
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
        toast("Refreshing show details in the background…");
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
        if (syncAsked) toast("Refreshing show details… " + s.done + "/" + s.total);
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
          toast("Show details refreshed.");
        }
      });
    }).catch(function () { syncPolling = false; syncAsked = false; });
  }

  // Menus close when one of their items is used or anything else is clicked.
  document.addEventListener("click", function (ev) {
    document.querySelectorAll("details.menu[open]").forEach(function (menu) {
      if (!menu.contains(ev.target) || ev.target.closest(".menu-items button")) menu.open = false;
    });
  });

  // "toggle" does not bubble. A menu near the bottom edge scrolls into view.
  document.addEventListener("toggle", function (ev) {
    if (ev.target.matches("details.menu[open]")) $(".menu-items", ev.target).scrollIntoView({ block: "nearest" });
  }, true);

  // The theme follows the system until it is switched here, and again once
  // it is switched back to match.
  var lightQuery = matchMedia("(prefers-color-scheme: light)");
  function setTheme(theme) {
    document.documentElement.dataset.theme = theme;
    var label = "Switch to " + (theme === "dark" ? "light" : "dark") + " mode";
    var btn = $("#theme-btn");
    btn.innerHTML = icon(theme === "dark" ? "sun" : "moon");
    btn.title = label;
    btn.setAttribute("aria-label", label);
  }
  function systemTheme() { return lightQuery.matches ? "light" : "dark"; }
  $("#theme-btn").addEventListener("click", function () {
    var theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    transition(function () { setTheme(theme); });
    try {
      if (theme === systemTheme()) localStorage.removeItem("theme");
      else localStorage.setItem("theme", theme);
    } catch (e) { /* storage blocked: lasts until the page is reloaded */ }
  });
  lightQuery.addEventListener("change", function () {
    var saved = null;
    try { saved = localStorage.getItem("theme"); } catch (e) { /* see above */ }
    if (!saved) setTheme(systemTheme());
  });
  setTheme(document.documentElement.dataset.theme);
  $("#settings-btn").innerHTML = icon("settings");
  $("#topbar .menu summary").innerHTML = icon("more");
  $("#detail-back").innerHTML = icon("back") + "Library";

  $("#livechart-btn").addEventListener("click", function () { openExternal("livechart"); });
  $("#settings-btn").addEventListener("click", openSettings);
  $("#detail-back").addEventListener("click", closeDetail);

  document.querySelectorAll("#tabs button[data-tab]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      openTab(btn.getAttribute("data-tab"));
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
    $("#sort-dir-btn").textContent = state.sortDir === 1 ? "Ascending" : "Descending";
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
