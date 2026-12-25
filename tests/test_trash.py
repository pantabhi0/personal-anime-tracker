from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import pytest

from anime_tracker.trash import LinuxTrash, TrashError

WHEN = datetime(2026, 12, 25, 18, 30, 0)


def make(path: Path, content=b"video") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


@pytest.fixture()
def home(tmp_path):
    return LinuxTrash(home_trash=tmp_path / "Trash", uid=1000, clock=lambda: WHEN)


@pytest.fixture()
def drive(tmp_path):
    top = tmp_path / "drive"
    top.mkdir()
    return top, LinuxTrash(home_trash=tmp_path / "Trash", uid=1000, clock=lambda: WHEN,
                           same_volume=lambda a, b: False, mount_root=lambda p: top)


def test_move_to_home_trash(home, tmp_path):
    src = make(tmp_path / "lib" / "Show - 01.mkv")
    copy = home.move(src)
    assert not src.exists()
    assert Path(copy.trashed_path) == tmp_path / "Trash" / "files" / "Show - 01.mkv"
    assert Path(copy.info_path).read_text().splitlines() == [
        "[Trash Info]",
        f"Path={str(src).replace(' ', '%20')}",
        "DeletionDate=2026-12-25T18:30:00",
    ]
    assert copy.size == 5
    assert home.status(copy) == "present"


def test_other_drive_uses_its_own_trash_with_relative_path(drive):
    top, trash = drive
    copy = trash.move(make(top / "Anime" / "ep.mkv"))
    assert Path(copy.trashed_path) == top / ".Trash-1000" / "files" / "ep.mkv"
    assert "Path=Anime/ep.mkv" in Path(copy.info_path).read_text()


def test_awkward_and_colliding_names(home, tmp_path):
    name = "100% [é] #1.mkv"
    first = home.move(make(tmp_path / "a" / name, b"one"))
    second = home.move(make(tmp_path / "b" / name, b"three"))
    assert Path(second.trashed_path).name == "100% [é] #1 2.mkv"
    assert home.purge(first) is True
    assert home.status(first) == "gone"
    assert Path(second.trashed_path).read_bytes() == b"three"
    assert home.status(second) == "present"


def test_folder_is_moved_and_purged_whole(home, tmp_path):
    make(tmp_path / "lib" / "Disc 1" / "BDMV" / "index.bdmv", b"abc")
    copy = home.move(tmp_path / "lib" / "Disc 1")
    assert copy.size == 3
    assert home.purge(copy) is True
    assert not Path(copy.trashed_path).exists() and not Path(copy.info_path).exists()


def test_failed_rename_leaves_file_and_no_info(home, tmp_path, monkeypatch):
    src = make(tmp_path / "lib" / "ep.mkv")
    def boom(*_a, **_k):
        raise OSError(18, "Invalid cross-device link")
    monkeypatch.setattr("anime_tracker.trash.os.rename", boom)
    with pytest.raises(TrashError) as err:
        home.move(src)
    assert str(tmp_path) not in str(err.value)
    assert src.exists()
    assert list((tmp_path / "Trash" / "info").iterdir()) == []


def test_changed_copy_is_unknown_and_not_purged(home, tmp_path):
    copy = home.move(make(tmp_path / "lib" / "ep.mkv"))
    Path(copy.trashed_path).write_bytes(b"something else")
    assert home.status(copy) == "unknown"
    assert home.purge(copy) is False
    assert Path(copy.trashed_path).exists()


def test_name_reused_by_another_file_is_gone(home, tmp_path):
    copy = home.move(make(tmp_path / "lib" / "ep.mkv"))
    info = Path(copy.info_path)
    info.write_text(info.read_text().replace("lib", "other"))
    assert home.status(copy) == "gone"
    assert home.purge(copy) is False
    assert Path(copy.trashed_path).exists()


@pytest.mark.parametrize("mode, expected", [
    (0o1777, Path(".Trash") / "1000"),
    (0o777, Path(".Trash-1000")),
])
def test_shared_trash_is_used_only_with_sticky_bit(drive, mode, expected):
    top, trash = drive
    (top / ".Trash").mkdir()
    (top / ".Trash").chmod(mode)
    copy = trash.move(make(top / "ep.mkv"))
    assert Path(copy.trashed_path) == top / expected / "files" / "ep.mkv"


def test_symlinked_shared_trash_is_refused(drive, tmp_path):
    top, trash = drive
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere").chmod(0o1777)
    (top / ".Trash").symlink_to(tmp_path / "elsewhere")
    copy = trash.move(make(top / "ep.mkv"))
    assert Path(copy.trashed_path) == top / ".Trash-1000" / "files" / "ep.mkv"
    assert (top / ".Trash-1000").stat().st_mode & 0o777 == 0o700


def test_symlinks_are_moved_and_purged_without_following(home, tmp_path):
    target = make(tmp_path / "real" / "ep.mkv")
    make(tmp_path / "lib" / "folder" / "a.mkv", b"ab")
    (tmp_path / "lib" / "folder" / "inner").symlink_to(tmp_path / "real")
    (tmp_path / "lib" / "link.mkv").symlink_to(target)
    for name in ("link.mkv", "folder"):
        copy = home.move(tmp_path / "lib" / name)
        assert home.purge(copy) is True
    assert target.read_bytes() == b"video"


def test_name_taken_by_an_orphan_file_is_not_overwritten(home, tmp_path):
    orphan = make(tmp_path / "Trash" / "files" / "ep.mkv", b"keep")
    copy = home.move(make(tmp_path / "lib" / "ep.mkv"))
    assert Path(copy.trashed_path).name == "ep 2.mkv"
    assert orphan.read_bytes() == b"keep"


def test_missing_source_raises_without_paths(home, tmp_path):
    with pytest.raises(TrashError) as err:
        home.move(tmp_path / "lib" / "nope.mkv")
    assert str(tmp_path) not in str(err.value)


@pytest.mark.parametrize("damage", [
    lambda info: info.unlink(),
    lambda info: info.write_bytes(b"\xff\xfe garbage"),
])
def test_unreadable_info_is_unknown(home, tmp_path, damage):
    copy = home.move(make(tmp_path / "lib" / "ep.mkv"))
    damage(Path(copy.info_path))
    assert home.status(copy) == "unknown"
    assert home.purge(copy) is False
    assert Path(copy.trashed_path).exists()


def test_failed_purge_keeps_info(home, tmp_path, monkeypatch):
    copy = home.move(make(tmp_path / "lib" / "ep.mkv"))
    def boom(*_a, **_k):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr("anime_tracker.trash.os.unlink", boom)
    assert home.purge(copy) is False
    assert Path(copy.info_path).exists()


@pytest.mark.parametrize("name, ending", [
    ("あ" * 83 + ".mkv", ".mkv"),  # 253 bytes
    ("a" * 251 + ".mkv", ".mkv"),  # 255 bytes, the file system's limit
    ("ep." + "あ" * 84, "あ"),  # suffix too long to keep
])
def test_long_names_are_shortened_inside_the_trash(home, tmp_path, name, ending):
    sources = [tmp_path / folder / name for folder in ("a", "b")]
    copies = [home.move(make(source)) for source in sources]
    assert copies[0].trashed_path != copies[1].trashed_path
    for source, copy in zip(sources, copies):
        trashed, info = Path(copy.trashed_path), Path(copy.info_path)
        assert info.name == f"{trashed.name}.trashinfo"
        assert len(info.name.encode()) <= 255
        assert trashed.name.removesuffix(" 2").endswith(ending)
        assert f"Path={quote(str(source))}" in info.read_text().splitlines()
        assert home.status(copy) == "present"
    assert " 2" in Path(copies[1].trashed_path).name
    assert all(home.purge(copy) for copy in copies)
