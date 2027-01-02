"""Task 5: root picker backend — validation, overlap rule, listing."""

from __future__ import annotations

import ntpath
import os
import sys
from pathlib import Path

import pytest

from anime_tracker import picker, settings


def _root(path: Path, kind: str = "ongoing") -> settings.Root:
    return settings.Root(path=str(path), kind=kind)  # type: ignore[arg-type]


# ------------------------------------------------------------- paths_overlap

@pytest.mark.parametrize(
    "a,b,expected",
    [
        ("/lib/Anime", "/lib/Anime", True),                 # equal
        ("/lib/Anime", "/lib/Anime/Show", True),            # descendant
        ("/lib/Anime/Show", "/lib/Anime", True),            # ancestor
        ("/lib/Anime", "/lib/Anime2", False),               # common string prefix, siblings
        ("/lib/Anime2", "/lib/Anime", False),
        ("/lib/Anime", "/lib/Manga", False),                # disjoint
        ("/lib/Anime/", "/lib/Anime", True),                # trailing slash
        ("/", "/lib/Anime", True),                          # filesystem root contains all
        ("/lib/Anime", "/lib/Anime/../Anime2", False),      # .. collapses before compare
        ("/lib/Anime", "/lib/x/../Anime", True),            # .. collapses to equal
    ],
)
def test_paths_overlap_matrix(a, b, expected):
    assert picker.paths_overlap(a, b) is expected


def test_paths_overlap_case_variant_via_injected_normcase():
    assert picker.paths_overlap("/Lib/ANIME", "/lib/anime/show", normcase=str.lower) is True
    assert picker.paths_overlap("/Lib/ANIME", "/lib/ANIME2", normcase=str.lower) is False


def test_paths_overlap_with_ntpath_normcase_on_posix_paths():
    # Regression (Windows CI): ntpath.normcase converts "/" to "\\" — the
    # segment split must survive that on any host.
    assert picker.paths_overlap("/lib/Anime", "/lib/Anime/Show", normcase=ntpath.normcase) is True
    assert picker.paths_overlap("/lib/Anime", "/lib/Anime2", normcase=ntpath.normcase) is False
    assert picker.paths_overlap(r"C:\Anime", r"c:\anime\show", normcase=ntpath.normcase) is True


def test_paths_overlap_windows_style_paths_via_injected_normcase():
    lower = lambda s: s.lower()  # noqa: E731 - stand-in for ntpath.normcase
    assert picker.paths_overlap(r"C:\Anime", r"c:\anime\show", normcase=lower) is True
    assert picker.paths_overlap(r"C:\Anime", r"C:\Anime2", normcase=lower) is False
    assert picker.paths_overlap(r"D:\Anime", r"C:\Anime", normcase=lower) is False


# --------------------------------------------------------- normalize_path_str

def test_normalize_path_str_resolves_existing_path(tmp_path):
    target = tmp_path / "shows"
    target.mkdir()
    result = picker.normalize_path_str(str(tmp_path / "x" / ".." / "shows"))
    assert Path(result) == target.resolve()
    assert os.path.isabs(result)


def test_normalize_path_str_nonexistent_is_absolute_and_clean(tmp_path):
    result = picker.normalize_path_str(str(tmp_path / "x" / ".." / "shows"))
    assert Path(result).is_absolute()
    assert ".." not in Path(result).parts
    assert Path(result).name == "shows"


def test_normalize_path_str_relative_becomes_absolute(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = picker.normalize_path_str("shows")
    assert Path(result) == tmp_path.resolve() / "shows"


# ---------------------------------------------------------------- validate

def test_validate_accepts_fresh_sibling_root(tmp_path):
    existing_dir = tmp_path / "Anime"
    sibling = tmp_path / "Anime2"
    existing_dir.mkdir()
    sibling.mkdir()
    root = picker.validate_new_root(str(sibling), "completed", [_root(existing_dir)])
    assert isinstance(root, settings.Root)
    assert Path(root.path) == sibling.resolve()
    assert root.kind == "completed"


def test_validate_resolves_dotdot_and_preserves_case(tmp_path):
    sibling = tmp_path / "MyAnime"
    sibling.mkdir()
    root = picker.validate_new_root(str(tmp_path / "x" / ".." / "MyAnime"), "ongoing", [])
    assert Path(root.path) == sibling.resolve()
    assert root.path.endswith("MyAnime")


def test_validate_accepts_trailing_slash(tmp_path):
    d = tmp_path / "shows"
    d.mkdir()
    root = picker.validate_new_root(str(d) + "/", "ongoing", [])
    assert Path(root.path) == d.resolve()


def test_validate_rejects_bad_kind(tmp_path):
    d = tmp_path / "shows"
    d.mkdir()
    for bad in ("watching", "", "COMPLETED", None):
        with pytest.raises(ValueError) as excinfo:
            picker.validate_new_root(str(d), bad, [])  # type: ignore[arg-type]
        assert str(excinfo.value).strip()


@pytest.mark.parametrize("raw", ["", "   ", None])
def test_validate_rejects_empty_path(tmp_path, raw):
    with pytest.raises(ValueError) as excinfo:
        picker.validate_new_root(raw, "ongoing", [])  # type: ignore[arg-type]
    assert str(excinfo.value).strip()


def test_validate_rejects_nonexistent_path(tmp_path):
    with pytest.raises(ValueError) as excinfo:
        picker.validate_new_root(str(tmp_path / "nope"), "ongoing", [])
    assert str(excinfo.value).strip()


def test_validate_rejects_file_path(tmp_path):
    f = tmp_path / "file.txt"
    f.touch()
    with pytest.raises(ValueError) as excinfo:
        picker.validate_new_root(str(f), "ongoing", [])
    assert str(excinfo.value).strip()


@pytest.mark.parametrize(
    "candidate_rel",
    ["Anime", "Anime/Show", "."],  # equal, descendant, ancestor (contains existing)
)
def test_validate_rejects_overlapping_root(tmp_path, candidate_rel):
    existing_dir = tmp_path / "Anime"
    (existing_dir / "Show").mkdir(parents=True)
    candidate = (tmp_path / candidate_rel) if candidate_rel != "." else tmp_path
    with pytest.raises(ValueError) as excinfo:
        picker.validate_new_root(str(candidate), "ongoing", [_root(existing_dir)])
    assert str(excinfo.value).strip()


# ------------------------------------------------------------ list_child_dirs

def test_list_child_dirs_only_dirs_no_dotdirs_sorted(make_tree, tmp_path):
    root = make_tree(
        tmp_path,
        ["Bravo/", "alpha/", ".hidden/", "file.txt", "alpha/inner/", ".hidden/sub/"],
    )
    result = picker.list_child_dirs(root)
    assert result == [root / "alpha", root / "Bravo"]
    assert all(isinstance(p, Path) for p in result)


def test_list_child_dirs_missing_raises_value_error(tmp_path):
    with pytest.raises(ValueError) as excinfo:
        picker.list_child_dirs(tmp_path / "missing")
    assert str(excinfo.value).strip()


def test_list_child_dirs_file_raises_value_error(tmp_path):
    f = tmp_path / "file.txt"
    f.touch()
    with pytest.raises(ValueError) as excinfo:
        picker.list_child_dirs(f)
    assert str(excinfo.value).strip()


def test_list_child_dirs_empty_dir(tmp_path):
    assert picker.list_child_dirs(tmp_path) == []


# ------------------------------------------------------- drives / start point

def test_list_drives_non_windows():
    if sys.platform == "win32":
        pytest.skip("POSIX drive listing")
    assert picker.list_drives() == [Path.home(), Path("/")]


def test_list_drives_windows_branch_via_platform_seam(monkeypatch):
    class FakeRoot:
        def __init__(self, raw):
            self.raw = str(raw)

        def exists(self):
            return self.raw[0] in {"C", "D"}

        def __eq__(self, other):
            return isinstance(other, FakeRoot) and self.raw == other.raw

        def __repr__(self):
            return f"FakeRoot({self.raw!r})"

    monkeypatch.setattr(picker, "_is_windows", lambda: True)
    monkeypatch.setattr(picker, "Path", FakeRoot)
    assert picker.list_drives() == [FakeRoot("C:\\"), FakeRoot("D:\\")]


def test_default_start_is_home():
    assert picker.default_start() == Path.home()


def test_validate_accepts_later_kind(tmp_path):
    assert picker.validate_new_root(str(tmp_path), "later", []).kind == "later"
