import ctypes
import os
import shutil
import stat
import struct
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import pytest

from anime_tracker import trash as trash_module
from anime_tracker.trash import (
    LinuxTrash,
    TrashError,
    TrashedCopy,
    WindowsTrash,
    default_trash,
    parse_recycle_info,
)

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
        f"Path={quote(str(src))}",
        "DeletionDate=2026-12-25T18:30:00",
    ]
    assert copy.size == 5
    assert home.status(copy) == "present"


def test_other_drive_uses_its_own_trash_with_relative_path(drive):
    top, trash = drive
    copy = trash.move(make(top / "Anime" / "ep.mkv"))
    assert Path(copy.trashed_path) == top / ".Trash-1000" / "files" / "ep.mkv"
    relative = quote(str(Path("Anime", "ep.mkv")))  # "\\" is encoded on Windows
    assert f"Path={relative}" in Path(copy.info_path).read_text()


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
    pytest.param(
        0o1777, Path(".Trash") / "1000",
        marks=pytest.mark.skipif(os.name == "nt", reason="Windows has no sticky bit"),
    ),
    (0o777, Path(".Trash-1000")),
])
def test_shared_trash_is_used_only_with_sticky_bit(drive, mode, expected):
    top, trash = drive
    (top / ".Trash").mkdir()
    (top / ".Trash").chmod(mode)
    copy = trash.move(make(top / "ep.mkv"))
    assert Path(copy.trashed_path) == top / expected / "files" / "ep.mkv"


@pytest.mark.skipif(os.name == "nt", reason="Windows has no sticky bit or mode bits")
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
    pytest.param(  # 255 bytes, the file system's limit
        "a" * 251 + ".mkv", ".mkv",
        marks=pytest.mark.skipif(
            os.name == "nt", reason="the path is over 260 characters on Windows"
        ),
    ),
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


# --- Windows Recycle Bin -------------------------------------------------


def info_v2(original: str, filetime: int, size: int = 5) -> bytes:
    return (struct.pack("<qqq", 2, size, filetime)
            + struct.pack("<i", len(original) + 1)
            + (original + "\0").encode("utf-16-le"))


def fake_bin(tmp_path, *, record=lambda original: original, filetime=2000):
    """A Recycle Bin folder and a ``recycle`` that fills it as Windows does."""
    folder = tmp_path / "bin" / "S-1-5"

    def recycle(path: str) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        os.rename(path, folder / "$RABC123.mkv")
        (folder / "$IABC123.mkv").write_bytes(info_v2(record(path), filetime))

    return folder, recycle


def windows(folder, recycle, **kwargs) -> WindowsTrash:
    kwargs.setdefault("preflight", lambda path, size: None)
    kwargs.setdefault("bin_dirs", lambda path: [folder] if folder.is_dir() else [])
    return WindowsTrash(recycle=recycle, **kwargs)


def test_parse_recycle_info_versions():
    path = "D:\\Anime\\Show é\\ep.mkv"
    head = lambda v: struct.pack("<qqq", v, 5, 1234)
    v1 = head(1) + path.encode("utf-16-le").ljust(520, b"\0")
    v2 = head(2) + struct.pack("<i", len(path) + 1) + (path + "\0").encode("utf-16-le")
    assert parse_recycle_info(v1) == parse_recycle_info(v2) == (path, 5, 1234)
    assert parse_recycle_info(b"junk") is None


@pytest.mark.parametrize("data", [
    b"",
    struct.pack("<qqq", 3, 5, 1) + bytes(520),  # unknown version
    struct.pack("<qqq", 1, 5, 1) + bytes(100),  # version 1 cut short
    struct.pack("<qqq", 1, 5, 1) + bytes(520),  # empty path
    struct.pack("<qqq", 2, 5, 1),  # no character count
    struct.pack("<qqqi", 2, 5, 1, 50) + bytes(10),  # path cut short
    struct.pack("<qqqi", 2, 5, 1, -4) + bytes(10),
])
def test_parse_recycle_info_rejects_malformed(data):
    assert parse_recycle_info(data) is None


def test_windows_move_status_purge_leaves_unrelated(tmp_path):
    src = make(tmp_path / "lib" / "ep.mkv")
    folder, recycle = fake_bin(tmp_path, record=str.upper)
    unrelated_r = make(folder / "$ROLD.mkv")
    unrelated_i = folder / "$IOLD.mkv"
    # Same path and newer than the new record, but there before the call.
    unrelated_i.write_bytes(info_v2(str(src), 9000))
    trash = windows(folder, recycle)

    copy = trash.move(src)
    assert not src.exists()
    assert Path(copy.trashed_path).name == "$RABC123.mkv"
    assert Path(copy.info_path).name == "$IABC123.mkv"
    assert (copy.info_original, copy.stamp, copy.size) == (str(src).upper(), "2000", 5)
    assert trash.status(copy) == "present"
    assert trash.purge(copy) is True
    assert trash.status(copy) == "gone"
    assert not Path(copy.info_path).exists()
    assert unrelated_r.exists() and unrelated_i.exists()


def test_windows_newest_new_matching_record_wins(tmp_path):
    src = make(tmp_path / "lib" / "ep.mkv")
    folder, recycle = fake_bin(tmp_path)

    def recycle_among_others(path):
        recycle(path)
        (folder / "$IOLDER.mkv").write_bytes(info_v2(path, 1000))
        (folder / "$IOTHER.mkv").write_bytes(info_v2(path + ".x", 3000))
        (folder / "$IJUNK.mkv").write_bytes(b"junk")

    copy = windows(folder, recycle_among_others).move(src)
    assert Path(copy.info_path).name == "$IABC123.mkv"


def test_windows_preflight_refusal_keeps_file(tmp_path):
    src = make(tmp_path / "lib" / "ep.mkv")
    seen, calls = [], []

    def refuse(path, size):
        seen.append((path, size))
        return "This drive has no Recycle Bin."

    trash = WindowsTrash(recycle=calls.append, preflight=refuse, bin_dirs=lambda p: [])
    with pytest.raises(TrashError, match="^This drive has no Recycle Bin.$"):
        trash.move(src)
    assert seen == [(src, 5)]
    assert src.exists() and calls == []


def test_windows_unfindable_copy_is_unknown(tmp_path):
    src = make(tmp_path / "lib" / "ep.mkv")
    folder, recycle = fake_bin(tmp_path)
    trash = windows(folder, recycle, bin_dirs=lambda p: [])
    copy = trash.move(src)
    assert copy.trashed_path is None and copy.info_path is None
    assert trash.status(copy) == "unknown"
    assert trash.purge(copy) is False
    assert (folder / "$RABC123.mkv").exists()


@pytest.mark.parametrize("error", [None, OSError("SHFileOperationW failed")])
def test_windows_file_still_there_raises(tmp_path, error):
    src = make(tmp_path / "lib" / "ep.mkv")

    def recycle(path):
        if error:
            raise error

    with pytest.raises(TrashError) as err:
        windows(tmp_path / "bin", recycle).move(src)
    assert "left in place" in str(err.value)
    assert str(tmp_path) not in str(err.value)
    assert src.exists()


def test_windows_error_after_the_file_left_still_finds_the_copy(tmp_path):
    src = make(tmp_path / "lib" / "ep.mkv")
    folder, recycle = fake_bin(tmp_path)

    def recycle_then_fail(path):
        recycle(path)
        raise OSError("aborted")

    trash = windows(folder, recycle_then_fail)
    assert trash.status(trash.move(src)) == "present"


@pytest.mark.parametrize("fails", ["missing", "preflight", "bin_dirs"])
def test_windows_system_errors(tmp_path, fails):
    src = tmp_path / "lib" / "ep.mkv"
    if fails != "missing":
        make(src)
    calls = []

    def boom(*_args):
        raise PermissionError(13, "Permission denied", str(src))

    trash = WindowsTrash(
        recycle=calls.append,
        preflight=boom if fails == "preflight" else lambda p, s: None,
        bin_dirs=boom if fails == "bin_dirs" else lambda p: [],
    )
    with pytest.raises(TrashError) as err:
        trash.move(src)
    assert str(tmp_path) not in str(err.value)
    # A bin that cannot be listed does not block; the recycle call decides.
    assert len(calls) == (1 if fails == "bin_dirs" else 0)


@pytest.mark.parametrize("damage, expected", [
    (lambda r, i: r.write_bytes(b"something else"), "unknown"),
    (lambda r, i: i.unlink(), "unknown"),
    (lambda r, i: i.write_bytes(b"junk"), "unknown"),
    (lambda r, i: i.write_bytes(info_v2("D:\\other.mkv", 2000)), "gone"),
    (lambda r, i: i.write_bytes(info_v2(str(r), 2001)), "gone"),
    (lambda r, i: r.unlink(), "gone"),
])
def test_windows_changed_copy_is_not_purged(tmp_path, damage, expected):
    folder, recycle = fake_bin(tmp_path)
    trash = windows(folder, recycle)
    copy = trash.move(make(tmp_path / "lib" / "ep.mkv"))
    damage(Path(copy.trashed_path), Path(copy.info_path))
    existed = Path(copy.trashed_path).exists()
    assert trash.status(copy) == expected
    assert trash.purge(copy) is False
    assert Path(copy.trashed_path).exists() == existed


def test_windows_folder_is_purged_whole(tmp_path):
    make(tmp_path / "lib" / "Disc 1" / "BDMV" / "index.bdmv", b"abc")
    folder, recycle = fake_bin(tmp_path)
    trash = windows(folder, recycle)
    copy = trash.move(tmp_path / "lib" / "Disc 1")
    assert copy.size == 3  # not the size Windows wrote into the $I file
    assert trash.purge(copy) is True
    assert not Path(copy.trashed_path).exists()


def check(path="D:\\Anime\\ep.mkv", size=2 * 1024 * 1024, *,
          drive_type=3, has_bin=True, settings=(None, None)):
    def answer(value):
        def probe(root):
            if isinstance(value, Exception):
                raise value
            return value
        return probe

    return trash_module._check_recyclable(
        path, size, "D:\\", drive_type=answer(drive_type),
        has_bin=answer(has_bin), bin_settings=answer(settings))


@pytest.mark.parametrize("kwargs", [
    {},
    {"settings": (0, 2)},  # exactly the capacity
    {"path": "D:\\" + "a" * 256},  # 259 characters
])
def test_windows_preflight_allows(kwargs):
    assert check(**kwargs) is None


@pytest.mark.parametrize("kwargs", [
    {"path": "D:\\" + "a" * 257},  # 260 characters
    {"path": "D:\\" + "\U0001F600" * 129},  # 261 UTF-16 units
    {"drive_type": 2},
    {"drive_type": 4},
    {"has_bin": False},
    {"settings": (1, None)},
    {"settings": (0, 1)},
    {"drive_type": OSError("x")},
    {"has_bin": OSError("x")},
    {"settings": OSError("x")},
])
def test_windows_preflight_refuses(kwargs):
    message = check(**kwargs)
    assert message and "\\" not in message


def test_windows_bin_folders_skip_unreadable_and_files(tmp_path, monkeypatch):
    for name in ("S-1-5-mine", "S-1-5-theirs"):
        (tmp_path / name).mkdir()
    make(tmp_path / "desktop.ini")
    real = os.scandir

    def scandir(path):
        if str(path).endswith("theirs"):
            raise PermissionError(13, "Permission denied")
        return real(path)

    monkeypatch.setattr("anime_tracker.trash.os.scandir", scandir)
    assert trash_module._readable_subfolders(tmp_path) == [tmp_path / "S-1-5-mine"]
    assert trash_module._readable_subfolders(tmp_path / "absent") == []


def test_windows_structures_and_path_buffer():
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        pytest.skip("layout checked for 64-bit only")
    op = trash_module._SHFILEOPSTRUCTW
    assert ctypes.sizeof(op) == 56
    assert (op.pFrom.offset, op.fFlags.offset) == (16, 32)
    assert (op.fAnyOperationsAborted.offset, op.hNameMappings.offset) == (36, 40)
    assert ctypes.sizeof(trash_module._SHQUERYRBINFO) == 24
    buffer = trash_module._double_null("D:\\ep")
    assert buffer[:] == "D:\\ep\0\0"
    assert trash_module._RECYCLE_FLAGS == 0x4454


@pytest.mark.parametrize("platform, kind", [("win32", WindowsTrash), ("linux", LinuxTrash)])
def test_default_trash_follows_the_platform(monkeypatch, platform, kind):
    monkeypatch.setattr("anime_tracker.trash.sys.platform", platform)
    assert type(default_trash()) is kind


def refusal(tmp_path, item: Path) -> str:
    """Move *item* with a permissive preflight; it must be refused."""
    calls = []
    trash = windows(tmp_path / "bin", calls.append)
    with pytest.raises(TrashError) as err:
        trash.move(item)
    assert calls == []
    assert os.path.lexists(item)
    assert str(tmp_path) not in str(err.value)
    return str(err.value)


@pytest.mark.skipif(os.name == "nt", reason="Windows cannot create a name ending in a dot or space")
@pytest.mark.parametrize("item", [
    "Gintama./ep.mkv",  # parent folder
    "Show /ep.mkv",
    "Gintama./Season 1/ep.mkv",  # folder further up
    "lib/Gintama.",  # the item itself
    "lib/Show ",
])
def test_windows_refuses_trailing_dot_or_space(tmp_path, item):
    target = make(tmp_path / item)
    assert "ends in a dot or a space" in refusal(tmp_path, target)


@pytest.mark.skipif(os.name == "nt", reason="Windows cannot create a name ending in a dot or space")
@pytest.mark.parametrize("child", ["Gintama./ep.mkv", "Show /ep.mkv", "a/ep.", "a/ep "])
def test_windows_refuses_folder_holding_such_a_name(tmp_path, child):
    make(tmp_path / "lib" / "Show" / child)
    message = refusal(tmp_path, tmp_path / "lib" / "Show")
    assert "inside" in message and "ends in a dot or a space" in message


def test_windows_accepts_dots_within_a_name(tmp_path):
    src = make(tmp_path / "lib.v2" / "Show.S01 E01" / "Show.S01E01.mkv")
    folder, recycle = fake_bin(tmp_path)
    trash = windows(folder, recycle)
    assert trash.status(trash.move(src)) == "present"


def disc_with_child_of_length(tmp_path, length: int) -> Path:
    disc = tmp_path / "Disc"
    name = "a" * (length - len(str(disc / "BDMV")) - 1)
    child = make(disc / "BDMV" / name)
    assert len(str(child)) == length and len(str(disc)) < 200
    return disc


@pytest.mark.skipif(os.name == "nt", reason="cannot create paths over 260 characters on Windows")
@pytest.mark.parametrize("length", [260, 261])
def test_windows_refuses_folder_with_a_long_path_inside(tmp_path, length):
    disc = disc_with_child_of_length(tmp_path, length)
    assert "too long" in refusal(tmp_path, disc)


def test_windows_accepts_folder_whose_longest_path_is_259(tmp_path):
    disc = disc_with_child_of_length(tmp_path, 259)
    # A recycle that only removes: a bin's longer paths would pass 260.
    trash = windows(tmp_path / "bin", shutil.rmtree)
    assert trash.move(disc).size == 5
    assert not disc.exists()


def test_windows_refuses_folder_that_cannot_be_read_completely(tmp_path, monkeypatch):
    make(tmp_path / "Disc" / "BDMV" / "index.bdmv")
    real = os.scandir

    def scandir(path):
        if str(path).endswith("BDMV"):
            raise PermissionError(13, "Permission denied", str(path))
        return real(path)

    monkeypatch.setattr("anime_tracker.trash.os.scandir", scandir)
    assert "Could not read everything" in refusal(tmp_path, tmp_path / "Disc")


def lock(monkeypatch, *names: str) -> list[str]:
    """Make unlinking *names* fail, as on Windows, until they are chmodded."""
    locked, chmodded = set(names), []
    real_unlink, real_chmod = os.unlink, os.chmod

    def unlink(path, *, dir_fd=None):
        if os.path.basename(path) in locked:
            raise PermissionError(13, "Access is denied")
        real_unlink(path, dir_fd=dir_fd)

    def chmod(path, mode, **kwargs):
        chmodded.append(os.path.basename(path))
        locked.discard(os.path.basename(path))
        real_chmod(path, mode, **kwargs)

    monkeypatch.setattr("anime_tracker.trash.os.unlink", unlink)
    monkeypatch.setattr("anime_tracker.trash.os.chmod", chmod)
    return chmodded


def test_read_only_file_is_purged(tmp_path, monkeypatch):
    folder, recycle = fake_bin(tmp_path)
    trash = windows(folder, recycle)
    copy = trash.move(make(tmp_path / "lib" / "ep.mkv"))
    chmodded = lock(monkeypatch, "$RABC123.mkv")
    assert trash.purge(copy) is True
    assert chmodded == ["$RABC123.mkv"]
    assert not Path(copy.trashed_path).exists()
    assert not Path(copy.info_path).exists()


def test_folder_with_a_read_only_file_is_purged_whole(tmp_path, monkeypatch):
    for name in ("a.m2ts", "b.m2ts", "c.m2ts"):
        make(tmp_path / "lib" / "Disc" / "BDMV" / name)
    folder, recycle = fake_bin(tmp_path)
    trash = windows(folder, recycle)
    copy = trash.move(tmp_path / "lib" / "Disc")
    chmodded = lock(monkeypatch, "b.m2ts")
    assert trash.purge(copy) is True
    assert chmodded == ["b.m2ts"]
    assert not Path(copy.trashed_path).exists()


def test_making_writable_never_touches_a_symlink_target(tmp_path):
    target = make(tmp_path / "real.mkv")
    target.chmod(stat.S_IREAD)  # read-only on every system
    read_only = target.stat().st_mode
    (tmp_path / "link.mkv").symlink_to(target)
    trash_module._make_writable(str(tmp_path / "link.mkv"))
    assert target.stat().st_mode == read_only
    trash_module._make_writable(str(target))
    assert target.stat().st_mode & stat.S_IWRITE


def test_both_trashes_share_the_status_check(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr("anime_tracker.trash._copy_status",
                        lambda copy, read_info, paired: seen.append(copy) or "gone")
    copy = TrashedCopy("x", "y", "z", "1", 1)
    assert LinuxTrash(home_trash=tmp_path).status(copy) == "gone"
    assert WindowsTrash().status(copy) == "gone"
    assert seen == [copy, copy]


@pytest.mark.parametrize("unreadable", [False, True])
def test_windows_partly_recycled_folder_is_reported(tmp_path, monkeypatch, unreadable):
    disc = tmp_path / "lib" / "Disc"
    moved = make(disc / "a.m2ts")
    kept = make(disc / "b.m2ts")

    def recycle(path):
        os.rename(moved, tmp_path / "a.m2ts")
        if unreadable:
            def denied(_path):
                raise PermissionError(13, "Access is denied", str(disc))
            monkeypatch.setattr("anime_tracker.trash.path_size", denied)
        raise OSError("aborted")

    with pytest.raises(TrashError) as err:
        windows(tmp_path / "bin", recycle).move(disc)
    message = str(err.value)
    assert "Only part" in message and "Recycle Bin" in message
    assert "It was left in place" not in message
    assert str(tmp_path) not in message
    assert kept.exists()


# --- the two paths of a copy must belong together ------------------------


@pytest.fixture(params=["linux", "windows"])
def trashed(request, tmp_path):
    """``(trash, copy, folder of the trashed item)`` for each trash class."""
    src = make(tmp_path / "lib" / "ep.mkv")
    if request.param == "linux":
        trash = LinuxTrash(home_trash=tmp_path / "Trash", uid=1000)
    else:
        trash = windows(*fake_bin(tmp_path))
    copy = trash.move(src)
    assert trash.status(copy) == "present"
    return trash, copy, Path(copy.trashed_path).parent


@pytest.mark.parametrize("where", ["outside", "neighbour", "dotdot", "relative"])
def test_unpaired_trashed_path_is_never_purged(
    trashed, tmp_path, monkeypatch, where
):
    trash, copy, folder = trashed
    name = Path(copy.trashed_path).name
    if where == "outside":
        victim = other = make(tmp_path / "keep" / "precious.mkv")
    elif where == "neighbour":
        victim = other = make(folder / "$ROTHER.mkv")
    elif where == "dotdot":
        victim = Path(copy.trashed_path)
        other = f"{folder}/../{folder.name}/{name}"
    else:
        victim = Path(copy.trashed_path)
        monkeypatch.chdir(folder.parent)
        other = f"{folder.name}/{name}"
    wrong = replace(copy, trashed_path=str(other))
    if where == "relative":
        relative_info = os.path.relpath(copy.info_path)
        wrong = replace(wrong, info_path=relative_info)

    assert trash.status(wrong) == "unknown"
    assert trash.purge(wrong) is False
    assert victim.read_bytes() == b"video"


@pytest.mark.parametrize("trashed_name, info_name", [
    ("files/ep.mkv", "files/ep.mkv.trashinfo"),  # wrong info folder
    ("other/ep.mkv", "info/ep.mkv.trashinfo"),  # wrong files folder
])
def test_linux_pair_needs_the_trash_layout(home, tmp_path, trashed_name, info_name):
    copy = home.move(make(tmp_path / "lib" / "ep.mkv"))
    wrong_trashed = make(tmp_path / "Trash" / trashed_name)
    wrong_info = make(
        tmp_path / "Trash" / info_name, Path(copy.info_path).read_bytes()
    )
    wrong = replace(
        copy, trashed_path=str(wrong_trashed), info_path=str(wrong_info)
    )
    assert home.status(wrong) == "unknown"
    assert home.purge(wrong) is False
    assert wrong_trashed.exists()


def test_home_trash_spelled_with_dot_dot_still_pairs(tmp_path):
    (tmp_path / "sub").mkdir()
    trash = LinuxTrash(home_trash=tmp_path / "sub" / ".." / "Trash", uid=1000)
    copy = trash.move(make(tmp_path / "lib" / "ep.mkv"))
    assert trash.purge(copy) is True


def nest(path: Path, depth: int = 1200) -> list[Path]:
    """Make folders *depth* deep at *path*; returned deepest last."""
    folders = [path]
    for _ in range(depth):
        folders.append(folders[-1] / "d")
    for folder in folders:
        folder.mkdir()
    return folders


@pytest.mark.skipif(os.name == "nt", reason="cannot create paths over 260 characters on Windows")
def test_over_deep_folder_is_unknown(home, tmp_path):
    copy = home.move(make(tmp_path / "lib" / "ep.mkv"))
    Path(copy.trashed_path).unlink()
    folders = nest(Path(copy.trashed_path))
    try:
        assert home.status(copy) == "unknown"
        assert home.purge(copy) is False
    finally:
        for folder in reversed(folders):
            folder.rmdir()
