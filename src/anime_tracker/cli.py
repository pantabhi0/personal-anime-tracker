"""CLI entry point (``anime-tracker``).

Parses ``--port`` / ``--no-browser`` / ``--version``, ensures the OS
app-data dirs, builds the Flask app via ``app.create_app()`` (which
resolves config/data dirs and loads settings itself — corrupt settings
fall back to defaults there, so the browser decision reads the same
``Settings`` the app serves with), prints the loopback URL, optionally
schedules a browser open, and serves on ``127.0.0.1`` only.

Port precedence: explicit ``--port`` > ``ANIME_TRACKER_PORT`` env > 8765.
A malformed/out-of-range env port is a hard error (stderr + exit 2)
rather than silently ignored — unless ``--port`` was given, in which
case the env value is not consulted at all.
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import webbrowser

from anime_tracker import __version__
from anime_tracker.app import create_app
from anime_tracker.paths import ensure_app_dirs

DEFAULT_PORT = 8765
PORT_ENV = "ANIME_TRACKER_PORT"
HOST = "127.0.0.1"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="anime-tracker",
        description="Personal Anime Tracker — local anime library web UI.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help=(
            f"Port for the local server "
            f"(default: ${PORT_ENV} if set, else {DEFAULT_PORT})."
        ),
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not open the default browser on launch.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=__version__,
        help="Show the Anime Tracker version and exit.",
    )
    return parser


def _resolve_port(cli_port: int | None) -> int:
    """Explicit ``--port`` > ``ANIME_TRACKER_PORT`` > 8765.

    Bad env values (non-integer or out of range) print a clear message
    to stderr and raise ``SystemExit(2)``; the env var is only parsed
    at all when no explicit ``--port`` was given.
    """
    if cli_port is not None:
        port = cli_port
    else:
        raw = os.environ.get(PORT_ENV)
        if raw is None or not str(raw).strip():
            return DEFAULT_PORT
        try:
            port = int(str(raw).strip())
        except ValueError:
            print(
                f"error: {PORT_ENV}={raw!r} is not a valid port number; "
                f"set {PORT_ENV} to an integer between 1 and 65535, "
                f"or pass --port explicitly.",
                file=sys.stderr,
            )
            raise SystemExit(2) from None
    if not 1 <= port <= 65535:
        print(
            f"error: port {port} is out of range (must be between 1 and 65535).",
            file=sys.stderr,
        )
        raise SystemExit(2)
    return port


def _open_browser_enabled(app, args) -> bool:
    if args.no_browser:
        return False
    services = app.extensions.get("tracker") if hasattr(app, "extensions") else None
    settings = getattr(services, "settings", None)
    # create_app always wires services; default to opening only if the
    # attribute is somehow absent (matches Settings.open_browser default).
    return bool(getattr(settings, "open_browser", True))


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    port = _resolve_port(args.port)
    url = f"http://{HOST}:{port}/"

    ensure_app_dirs()
    app = create_app()

    print(f"Anime Tracker serving at {url}")

    if _open_browser_enabled(app, args):
        threading.Timer(0.6, webbrowser.open, [url]).start()

    def _busy_port_exit() -> SystemExit:
        print(
            f"error: could not start the server on {HOST}:{port} — "
            f"that port is likely already in use (another Anime Tracker "
            f"instance may already be running). Stop it, or restart with "
            f"--port <free port>.",
            file=sys.stderr,
        )
        return SystemExit(2)

    try:
        app.run(host=HOST, port=port)
    except OSError:
        raise _busy_port_exit() from None
    except SystemExit as exc:
        # Werkzeug's run_simple swallows the bind OSError itself: it
        # prints "Address already in use" guidance and calls sys.exit(1).
        # Map that exit to our documented code 2 (message already shown
        # by Werkzeug; ours adds the other-instance hint).
        if exc.code in (1, "1"):
            raise _busy_port_exit() from None
        raise
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
