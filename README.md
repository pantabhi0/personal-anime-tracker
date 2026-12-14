# Personal Anime Tracker

A local, single-user web app for tracking anime episode progress in folders
you already have on disk. Register one or more library folders (Windows or
Linux), and Anime Tracker finds your shows, shows covers and episode counts
from [AniList](https://anilist.co), plays episodes in your chosen player,
and remembers how far you've watched — with a tiny `N.txt` marker file
inside each show folder as the source of truth.

- **Local only.** The server binds to `127.0.0.1` (your machine) — no LAN
  exposure, no account, no auth, no database.
- **Your files stay your files.** The app never deletes episodes. Its writes
  to your library are the `N.txt` progress markers and entry-folder moves
  you explicitly ask for.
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
> it could change your progress, settings, and move your folders.

## First-run setup

On first launch a setup wizard asks you to add your library folders
("roots"):

1. Use the folder picker to navigate to a folder that holds your shows
   (on Windows you can browse drives; you can also paste a path). Picking
   is read-only browsing — nothing is registered until you add it.
2. Label the root **completed** (finished series) or **ongoing**
   (currently airing / in progress). The two kinds are kept apart in the
   library view.
3. Add as many roots as you like, then press **Finish**.

Rules worth knowing:

- **Roots must not overlap.** A root that is equal to, contains, or sits
  inside an existing root is rejected (comparison is Windows-normalized
  for case and drives).
- **An entry (show) is the highest folder under a root that directly
  contains episodes.** Folders above it are just containers; everything
  below it (subfolders, season folders) belongs to that one entry.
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

## Progress: `N.txt`

Each entry folder holds a small text file, `N.txt`, containing the number
of episodes watched. It is the progress source of truth — the app reads it
when browsing and rewrites it when you mark episodes watched, set a count,
or undo. Copy or move a show folder and its progress travels with it.

Everything else (settings, favorites, history, finished log, AniList cache
and covers, pinned matches) lives in the OS app-data directory below —
never inside your library roots, except for `N.txt`.

## Metadata (AniList)

AniList is the only metadata provider in v1. Matching is automatic where
confident; ambiguous matches stay unmatched until you search and pin the
right AniList entry from the show view (pins are remembered). Fetched
metadata and covers are cached locally with refresh intervals depending on
whether a show is airing or finished, and a failed fetch never overwrites
a good cached entry — shows you've already matched keep displaying offline
and through AniList outages. Brand-new unmatched folders need a successful
AniList fetch (internet) to gain a cover, total, and synopsis.

## Settings

Open **Settings** in the app to change:

- **Library folders** — add/remove roots (typed completed/ongoing, no overlaps).
- **Player** — Auto-detect, a platform preset, or a custom executable path.
- **File manager** — Auto-detect, a platform preset, or a custom executable path.
- **Open browser on launch** — on/off (equivalent to `--no-browser`).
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
- **Displays & name mode** cycle from the header button as well as Settings.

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

Post-v1 ideas include read-only media support, a metadata-provider
fallback, LAN access with authentication, playlist-level BDMV rows,
backup/restore, and macOS support. None of that is v1 scope.

## License

MIT — see [LICENSE](LICENSE). Bundled fonts (IBM Plex Sans, JetBrains Mono,
Zen Kaku Gothic New) are under the SIL Open Font License 1.1; attributions
and the full license text are in [NOTICE](NOTICE).
