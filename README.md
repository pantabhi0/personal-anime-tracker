# Personal Anime Tracker

A local, single-user web app for tracking anime episode progress in folders
you already have on disk. Register one or more library folders (Windows or
Linux), and Anime Tracker finds your shows, shows covers and episode counts
from [AniList](https://anilist.co), plays episodes in your chosen player,
and remembers how far you've watched — with a tiny `N.txt` marker file
inside each show folder as the source of truth.

- **Local only.** The server binds to `127.0.0.1` (your machine) — no LAN
  exposure, no account, no auth, no database.
- **Your files stay your files.** Episodes are deleted only when you confirm
  it, and they go to your system trash. Only the Empty button in Settings
  makes the app remove them permanently. Apart from that, it changes your
  library only to write `N.txt` progress markers and to move show folders
  when you ask (creating and removing the season folders of a Later folder as
  it does).
- **Tab-free metadata.** Covers, synopses, and totals are fetched from
  AniList and cached locally; browsing and progress tracking work offline
  once entries are cached (new matches and cover downloads need internet).
- **Players & file managers.** Built-in presets (mpv, VLC, MPC-HC, MPC-BE,
  PotPlayer, SMPlayer, Haruna, Explorer, Dolphin, Nautilus, Thunar, Nemo,
  xdg-open, depending on platform) plus custom executable paths.

## Requirements

- Python **3.10 or newer**
- [uv](https://docs.astral.sh/uv/) (for installation)
- Windows or Linux. macOS is untested and out of scope for v1.

## Install

Directly from GitHub, without cloning first:

```bash
uv tool install git+https://github.com/pantabhi0/personal-anime-tracker
```

That installs the `anime-tracker` command. Re-running with `--force`
reinstalls/updates it in place:

```bash
uv tool install --force git+https://github.com/pantabhi0/personal-anime-tracker
```

Or from a local clone of this repository:

```bash
cd personal-anime-tracker
uv tool install .
```

## Run

```bash
anime-tracker
```

This starts the local server, prints its address, and opens your browser at
`http://127.0.0.1:8765/`. Stop it with `Ctrl+C`.

Options:

| Flag / env var | Effect |
|---|---|
| `--port <n>` | Listen on a different port (default 8765). |
| `ANIME_TRACKER_PORT` | Set the port via environment instead of `--port` (an explicit `--port` wins). |
| `--no-browser` | Don't open the browser on launch (you can also turn this off in Settings). |
| `--version` | Print the Anime Tracker version and exit. |
| `--help` | Show all CLI options. |

If the port is already in use, the app exits with an explanation — restart
with `--port <free port>`.

> **Localhost only — do not expose this anywhere.** Anime Tracker binds to
> `127.0.0.1` only and has no authentication. There is deliberately no LAN
> mode in v1. Do not port-forward it, put it behind a public proxy, or
> otherwise make it reachable from other machines: anyone who could reach
> it could change your progress and settings, move your folders, and delete
> your episodes.
>
> Other web pages open in your browser can't change anything either: the app
> only accepts changes sent from its own page.

## First-run setup

On first launch a setup wizard asks you to add your library folders
("roots"):

1. Use the folder picker to navigate to a folder that holds your shows
   (on Windows you can browse drives; you can also paste a path). Picking
   is read-only browsing — nothing is registered until you add it.
2. Label the root **completed** (finished series), **ongoing** (what you are
   watching now) or **later** (shows you are putting away for another time;
   see [Keeping shows for later](#keeping-shows-for-later)). The library view
   has tabs for these; the Later tab appears once you add a Later folder.
3. Add as many roots as you like, then press **Finish**.

Rules worth knowing:

- **Roots must not overlap.** A root that is equal to, contains, or sits
  inside an existing root is rejected (comparison is Windows-normalized
  for case and drives). So a Later folder goes beside your other library
  folders, not inside one of them.
- **An entry (show) is the highest folder under a root that directly
  contains episodes.** Folders above it are just containers; everything
  below it (subfolders, season folders) belongs to that one entry. A season
  folder such as `Fall 2024` directly inside a Later folder is never a show.
- Removing a root (in Settings) only unregisters it — your files and
  progress markers stay exactly where they are on disk.

## How your library is read

- **Supported video files:** `.mkv`, `.mp4`, `.avi`, `.mov`, `.mpg`,
  `.mpeg`, `.webm`, `.ts`, `.flv`, `.wmv`.
- **Blu-ray folders:** a folder is a disc when its `BDMV` subfolder holds
  `index.bdmv` or a `STREAM` subfolder; it counts as one disc item and is
  handed to your player as a disc. The `.m2ts` streams inside it are never
  listed as individual episodes, and discs count once in the episode total.
- Items under an entry are ordered deterministically (episode number, then
  name; nested folders grouped in the same order), so counts and playback
  order are stable.
- **Several seasons in one show folder** are numbered as one run: after a
  three-episode season 1, `S02E01` is episode 4. The season is read from the
  file or folder name (`S02E01`, `S2 - 01`, `Season 2`, `2nd Season`). Files
  that already continue the numbering keep their numbers, and so do specials
  (`S00`) and extras.

## Progress: `N.txt`

Each entry folder holds a small text file, `N.txt`, containing the number
of episodes watched. It is the progress source of truth — the app reads it
when browsing and rewrites it when you mark episodes watched, set a count,
or undo. In a folder with several seasons it counts from the first season on.
If you remove an earlier season outside the app, lower the count by its
episodes; episodes deleted in the app still count. Copy or move a show folder and its progress travels with it.

Everything else (settings, favorites, shows on hold, history, finished log, AniList cache
and covers, pinned matches) lives in the OS app-data directory below —
never inside your library roots, except for `N.txt`.

You can rename a show folder in your file manager, or move it to another
library folder on the same drive: the app recognizes it, and its details,
favorite, on-hold and finished marks, pin and history follow. The app must have
seen the folder under its old name first. If it cannot tell which folder is
which (two identical copies, for example), it leaves the marks alone. A renamed
folder keeps its AniList match; use **More → Refresh details** to match it again
by its new name.

## Keeping shows for later

If you pick up more shows than you watch each season, make a folder such as
`Later` and add it as a **later** library folder. Ongoing then holds only what
you leave there.

- **Moving a show:** a show in an Ongoing folder has a **Move to Later**
  button on its cover (the clock) and on its page; a show in Later has **Move to
  Ongoing**. The button appears once you have a folder of the other type, and
  asks where to move the show if you have more than one. **More → Move to
  another library folder…** works too. Nothing moves unless you click, and a
  folder with the same name at the destination stops the move. So does a
  relative link that would stop working in the new place. A subfolder such as
  `Frieren/Season 1` must be renamed before it moves to or from Later.
- **Season folders:** a show moved to Later goes into a folder named for the
  season it started airing, such as `Summer 2026`, or directly into Later if
  AniList gives no season. A folder with a season name directly inside Later is
  never listed as a show, and once the app moves the last thing out of it, the
  empty folder is removed. A show whose own folder is named like that and has no
  known season must be renamed before it can move to Later.
- **Sort them:** if shows sit directly in Later although their season is known
  (you put them there yourself, say), the Later and Completed tabs say so, and
  one click moves them into season folders.
- **Which tab:** a show in Later that is still airing, not yet aired, on a break
  or without details is under **Later**. Once it has finished airing or was
  cancelled, it is under **Completed** instead; its folder does not move. While
  you have a Later folder, Completed is grouped by season, newest first.
- **Watching** leaves out shows in Later, even ones you have started.
- **Downloads:** if your downloader still saves to the old folder, it creates a
  second show there. Point it at the new folder, or merge the two by hand.

## Watching, on hold, and missing episodes

- **Watching** lists shows you have started that have an episode ready to
  play, the most recently watched first, apart from shows in a Later folder.
  **Put on hold** on a show's page takes it off that list and keeps its
  progress.
- **Missing episodes:** a show with an unwatched gap (episodes 6 and 8, but no
  7) says so on its card and page. It stays quiet when a file in the show
  folder has no readable episode number. Subfolders are not checked, and
  episodes deleted in the app do not count as missing. **Hide for this show**
  turns the warning off.
- **Sizes:** cards and pages show the size of the episodes on disk, and you can
  sort by it.

## Deleting episodes

On a show's page you can move episodes to the trash in three ways:

- **Delete** on a row: that one item.
- **Delete selected**: the rows you have ticked.
- **Delete watched**: everything up to your watched count. Specials
  (`S00`) and items in subfolders (OVAs, for example) start unticked, so check them first.

Each one first shows the file list and total size. Your watched count does
not change. Subtitle files are left where they are. A Blu-ray disc is deleted
whole; if the show folder is itself a disc, or an episode sits in a linked
folder outside the show, delete it from your file manager instead.

- **Restoring:** use your file manager's Trash or Recycle Bin. A file restored
  to its original place shows up again.
- **Emptying:** deleting to the trash frees no space by itself. Under
  **Settings → Deleted episodes**, **Empty…** permanently removes the
  episodes this app deleted and leaves the rest of your trash alone. It lists
  any it could not remove.
- **Drives without a trash:** if a file cannot go to the trash (on Windows,
  for example, on a network or removable drive), it is not deleted.

## Sequels and time left

- A show's page lists its **prequels and sequels**. Those in your library open
  with a click; the rest say "not in your library". A folder is matched to one
  AniList entry, so if one folder holds several seasons, the later ones are
  listed as not in your library.
- Cards and pages show **about how long the unwatched episodes take**, when
  AniList knows the episode count and length.

Shows added before this version get both the next time their details refresh,
which happens by itself when you open the app.

## Metadata (AniList)

AniList is the only metadata provider in v1. Matching is automatic where
confident; ambiguous matches stay unmatched until you search and pin the
right AniList entry from the show view (pins are remembered). Fetched
metadata and covers are cached locally with refresh intervals depending on
whether a show is airing or finished, and a failed fetch never overwrites
a good cached entry — shows you've already matched keep displaying offline
and through AniList outages. Brand-new unmatched folders need a successful
AniList fetch (internet) to gain a cover, total, and synopsis.

While the app is open in your browser, it refreshes new folders and
out-of-date details by itself: airing shows after 6 hours, the rest after
30 days. A show that could not be refreshed or matched is tried again after
an hour. **Refresh all show details** (the ••• menu in the header) and a show's
**More → Refresh details** do it right away.
AniList limits how fast it can be asked, so a large new library takes a few
minutes.

## Settings

Open **Settings** in the app to change:

- **Library folders** — add/remove roots (typed completed/ongoing/later, no overlaps).
- **Player** — Auto-detect, a platform preset, or a custom executable path.
- **Resume episodes where you stopped** — on by default, and only for mpv: it
  starts mpv with `--save-position-on-quit`. Other players use their own
  resume setting.
- **File manager** — Auto-detect, a platform preset, or a custom executable path.
- **Open browser on launch** — on/off (equivalent to `--no-browser`).
- **Deleted episodes** — how much this app has in the trash, and **Empty…**.
- **Display names** — folder name, English title, or Romaji title.
- **App data** — where your config and data folders live, with copy/open buttons.

Settings details that matter:

- **Where state lives**
  - Windows: `%APPDATA%\personal-anime-tracker\` holds both config
    (`settings.json`) and data (favorites, history, finished log, metadata
    cache, and the `covers\` folder).
  - Linux: config in `~/.config/personal-anime-tracker/` and data in
    `~/.local/share/personal-anime-tracker/` (honouring
    `$XDG_CONFIG_HOME` / `$XDG_DATA_HOME` if set).
  - Power users can override both with `ANIME_TRACKER_CONFIG_DIR` and
    `ANIME_TRACKER_DATA_DIR`.
- **Display names** can also be switched from the ••• menu in the header.
- **Light and dark mode** follow your system until you use the sun/moon button
  in the header. The browser remembers your choice.

## Keyboard shortcuts

When you're not typing in a text field:

| Keys | Action |
|---|---|
| `/` | Focus search |
| `↑` / `k`, `↓` / `j` | Move selection in the library |
| `←` / `h`, `→` / `l` | Move selection in the library |
| `Enter` | Open the selected show |
| `f` | Toggle favorite on the selected/open show |
| `u` | Undo the last watched-episode increment |
| `Esc` | Close the open dialog, or step back from a show to the library |

## Development

The runtime dependency is Flask only; Python ≥ 3.10; the frontend is
vanilla HTML/CSS/JS with no build step.

```bash
uv lock                                   # after editing dependencies in pyproject.toml
uv run pytest -q                          # all tests
uv run pytest tests/test_paths_settings.py -v   # one test file
uv run pytest tests/test_library.py::test_name -v  # one test
uv run anime-tracker --help               # run from source without installing
```

Tests are hermetic (temporary directories, redirected app-data folders, no
network), so they never touch your real library.

## Roadmap / ideas

The main post-v1 idea is a metadata-provider fallback. It is not v1 scope.

## License

MIT — see [LICENSE](LICENSE). The bundled font (Schibsted Grotesk) is
under the SIL Open Font License 1.1; its attribution and the full license text
are in [NOTICE](NOTICE).
