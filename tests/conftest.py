"""Hermetic fixtures: redirected app dirs + a file-tree builder.

No test touches the real user dirs, `.old/`, or any real library root.
"""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture()
def app_dirs(tmp_path, monkeypatch):
    """Redirect config/data dirs into tmp_path via the env overrides."""
    config = tmp_path / "config"
    data = tmp_path / "data"
    monkeypatch.setenv("ANIME_TRACKER_CONFIG_DIR", str(config))
    monkeypatch.setenv("ANIME_TRACKER_DATA_DIR", str(data))
    return {"config": config, "data": data, "covers": data / "covers"}


@pytest.fixture()
def make_files():
    """Create empty files (with parent dirs) from paths relative to *root*."""

    def _make(root: Path, *relpaths) -> Path:
        for rel in relpaths:
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.touch(exist_ok=True)
        return root

    return _make


@pytest.fixture()
def make_bdmv():
    """Turn *dir* into a dummy BDMV disc: BDMV/index.bdmv + STREAM/00000.m2ts."""

    def _make(dir_path: Path) -> Path:
        stream = Path(dir_path) / "BDMV" / "STREAM"
        stream.mkdir(parents=True, exist_ok=True)
        (Path(dir_path) / "BDMV" / "index.bdmv").touch(exist_ok=True)
        (stream / "00000.m2ts").touch(exist_ok=True)
        return Path(dir_path)

    return _make


@pytest.fixture()
def make_tree(tmp_path):
    """Build files/dirs from relative paths; trailing '/' means a directory."""

    def _make(root: Path, rel_paths) -> Path:
        for rel in rel_paths:
            if rel.endswith("/"):
                (root / rel.rstrip("/")).mkdir(parents=True, exist_ok=True)
            else:
                p = root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.touch(exist_ok=True)
        return root

    return _make
