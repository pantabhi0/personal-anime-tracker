"""CLI tests (Task 10): hermetic — create_app/run/browser are faked.

Never serves for real: the fake app's ``run`` only records kwargs (or
raises the busy-port OSError). App dirs come from the ``app_dirs``
conftest fixture (env-redirected to tmp).
"""

from __future__ import annotations

import pytest

from anime_tracker import __version__
from anime_tracker.settings import Settings
from anime_tracker import cli


class FakeServices:
    def __init__(self, open_browser: bool = True):
        self.settings = Settings(open_browser=open_browser)


class FakeApp:
    def __init__(self, events, *, open_browser=True, run_error=None):
        self.extensions = {"tracker": FakeServices(open_browser=open_browser)}
        self._events = events
        self._run_error = run_error
        self.run_calls = []

    def run(self, **kwargs):
        self.run_calls.append(kwargs)
        # Record whether the browser timer had already been scheduled
        # at the moment run() was entered (ordering contract).
        self._events.append(("run", kwargs, self._events_timer_scheduled()))
        if self._run_error is not None:
            raise self._run_error

    def _events_timer_scheduled(self):
        return any(kind == "timer" for kind, *_ in self._events)


class FakeTimer:
    """Records scheduling; start() invokes the target synchronously."""

    instances: list["FakeTimer"] = []

    def __init__(self, interval, function, args=None, kwargs=None):
        self.interval = interval
        self.function = function
        self.args = list(args or [])
        self.kwargs = dict(kwargs or {})
        self.started = False
        FakeTimer.instances.append(self)

    def start(self):
        self.started = True
        self.function(*self.args, **self.kwargs)


@pytest.fixture()
def harness(app_dirs, monkeypatch):
    """Patch create_app / webbrowser.open / threading.Timer in cli.

    Returns a dict: events, opened_urls, apps (fake apps created).
    ``configure(open_browser=..., run_error=...)`` adjusts the fake app.
    """
    FakeTimer.instances = []
    events: list = []
    opened: list[str] = []
    apps: list[FakeApp] = []
    state = {"open_browser": True, "run_error": None, "create_calls": 0}

    def fake_create_app(**kwargs):
        state["create_calls"] += 1
        app = FakeApp(
            events,
            open_browser=state["open_browser"],
            run_error=state["run_error"],
        )
        apps.append(app)
        return app

    def fake_open(url, *args, **kwargs):
        opened.append(url)
        events.append(("open", url))
        return True

    class RecordingTimer(FakeTimer):
        def __init__(self, interval, function, args=None, kwargs=None):
            super().__init__(interval, function, args, kwargs)
            events.append(("timer", interval, list(args or [])))

        def start(self):
            self.started = True
            # Invoke synchronously so tests can assert the open happened;
            # events order (timer before open before run) proves scheduling.
            self.function(*self.args, **self.kwargs)

    monkeypatch.setattr(cli, "create_app", fake_create_app)
    monkeypatch.setattr(cli.webbrowser, "open", fake_open)
    monkeypatch.setattr(cli.threading, "Timer", RecordingTimer)
    monkeypatch.delenv("ANIME_TRACKER_PORT", raising=False)

    def configure(*, open_browser=True, run_error=None):
        state["open_browser"] = open_browser
        state["run_error"] = run_error

    return {
        "events": events,
        "opened": opened,
        "apps": apps,
        "state": state,
        "configure": configure,
        "app_dirs": app_dirs,
    }


# ---------------------------------------------------------------------------
# Defaults / browser behaviour
# ---------------------------------------------------------------------------


def test_defaults_bind_loopback_8765_and_open_browser(harness, capsys):
    result = cli.main([])

    assert result == 0
    assert len(harness["apps"]) == 1
    assert harness["apps"][0].run_calls == [
        {"host": "127.0.0.1", "port": 8765}
    ]
    assert harness["opened"] == ["http://127.0.0.1:8765/"]
    out = capsys.readouterr().out
    assert "http://127.0.0.1:8765/" in out


def test_browser_timer_scheduled_before_run(harness):
    cli.main([])

    kinds = [e[0] for e in harness["events"]]
    assert kinds.index("timer") < kinds.index("run")
    run_event = next(e for e in harness["events"] if e[0] == "run")
    assert run_event[2] is True  # timer already scheduled when run entered
    timer = FakeTimer.instances[0]
    assert timer.interval == 0.6
    assert timer.args == ["http://127.0.0.1:8765/"]


def test_open_browser_false_setting_skips_browser(harness):
    harness["configure"](open_browser=False)

    result = cli.main([])

    assert result == 0
    assert harness["opened"] == []
    assert FakeTimer.instances == []
    assert harness["apps"][0].run_calls == [
        {"host": "127.0.0.1", "port": 8765}
    ]


def test_no_browser_flag_overrides_true_setting(harness):
    harness["configure"](open_browser=True)

    result = cli.main(["--no-browser"])

    assert result == 0
    assert harness["opened"] == []
    assert FakeTimer.instances == []


def test_ensures_app_dirs_created(harness):
    cli.main(["--no-browser"])

    dirs = harness["app_dirs"]
    assert dirs["config"].is_dir()
    assert dirs["data"].is_dir()
    assert dirs["covers"].is_dir()


# ---------------------------------------------------------------------------
# Port precedence: --port > ANIME_TRACKER_PORT > 8765
# ---------------------------------------------------------------------------


def test_port_flag_passed_through(harness):
    cli.main(["--port", "9000", "--no-browser"])

    assert harness["apps"][0].run_calls == [
        {"host": "127.0.0.1", "port": 9000}
    ]
    assert harness["opened"] == []


def test_env_port_used_when_no_flag(harness, monkeypatch):
    monkeypatch.setenv("ANIME_TRACKER_PORT", "9001")

    cli.main([])

    assert harness["apps"][0].run_calls == [
        {"host": "127.0.0.1", "port": 9001}
    ]
    assert harness["opened"] == ["http://127.0.0.1:9001/"]


def test_port_flag_wins_over_env(harness, monkeypatch):
    monkeypatch.setenv("ANIME_TRACKER_PORT", "9001")

    cli.main(["--port", "9000"])

    assert harness["apps"][0].run_calls == [
        {"host": "127.0.0.1", "port": 9000}
    ]


def test_bad_env_port_exits_2_with_stderr(harness, monkeypatch, capsys):
    monkeypatch.setenv("ANIME_TRACKER_PORT", "not-a-port")

    with pytest.raises(SystemExit) as excinfo:
        cli.main([])

    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    assert "ANIME_TRACKER_PORT" in err
    assert "not-a-port" in err
    assert "Traceback" not in err
    # Nothing was served.
    assert harness["state"]["create_calls"] == 0
    assert harness["apps"] == []


def test_bad_env_port_ignored_when_flag_given(harness, monkeypatch):
    monkeypatch.setenv("ANIME_TRACKER_PORT", "not-a-port")

    result = cli.main(["--port", "9000", "--no-browser"])

    assert result == 0
    assert harness["apps"][0].run_calls == [
        {"host": "127.0.0.1", "port": 9000}
    ]


def test_out_of_range_env_port_exits_2(harness, monkeypatch, capsys):
    monkeypatch.setenv("ANIME_TRACKER_PORT", "70000")

    with pytest.raises(SystemExit) as excinfo:
        cli.main([])

    assert excinfo.value.code == 2
    assert harness["apps"] == []


# ---------------------------------------------------------------------------
# Busy port / version
# ---------------------------------------------------------------------------


def test_occupied_port_exits_2_clear_message_no_traceback(harness, capsys):
    harness["configure"](
        run_error=OSError(98, "Address already in use")
    )

    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--port", "9000", "--no-browser"])

    assert excinfo.value.code == 2
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "9000" in captured.err
    assert "another" in captured.err.lower() or "already" in combined.lower()
    assert "Traceback" not in combined


def test_werkzeug_style_exit1_from_run_becomes_exit2(harness, capsys):
    # Real Werkzeug run_simple swallows the bind OSError, prints its own
    # "already in use" guidance, and calls sys.exit(1) — never propagates
    # OSError to the caller. The CLI must still end at exit code 2.
    harness["configure"](run_error=SystemExit(1))

    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--port", "9000", "--no-browser"])

    assert excinfo.value.code == 2
    captured = capsys.readouterr()
    assert "9000" in captured.err
    assert "Traceback" not in captured.out + captured.err


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--version"])

    assert excinfo.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_build_parser_still_available():
    parser = cli.build_parser()
    args = parser.parse_args(["--no-browser"])
    assert args.no_browser is True
