"""Move items to the system trash, recognise them later, and purge them.

Linux follows the freedesktop.org trash specification directly, so
trashed items show up in the desktop file manager. Windows asks the
shell to recycle, then finds the item again through the Recycle Bin's
``$I`` record files.

Safety rules:

- Nothing is ever copied and deleted: an item goes to the trash of its
  own drive (on Linux by a single ``os.rename``). If that fails,
  :class:`TrashError` is raised and the item stays where it was. Windows
  is asked to recycle only where it is expected not to delete for good.
- ``purge`` removes only a copy that still matches what ``move``
  recorded (info file path and date, size), and only when the item and
  info paths are the two halves of one trash entry.
- Symlinks are moved and unlinked as links, never followed.

Constructing a trash object does no filesystem work.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import stat
import struct
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PureWindowsPath
from typing import Literal
from urllib.parse import quote

# A trashed name must leave room for ".trashinfo" within the usual
# 255-byte file name limit.
_MAX_NAME_BYTES = 255 - len(".trashinfo")

# Win32 values (shellapi.h, fileapi.h).
_FO_DELETE = 0x3
_FOF_SILENT = 0x4
_FOF_NOCONFIRMATION = 0x10
_FOF_ALLOWUNDO = 0x40
_FOF_NOERRORUI = 0x400
_FOF_WANTNUKEWARNING = 0x4000
_RECYCLE_FLAGS = (
    _FOF_ALLOWUNDO
    | _FOF_NOCONFIRMATION
    | _FOF_SILENT
    | _FOF_NOERRORUI
    | _FOF_WANTNUKEWARNING
)
_DRIVE_FIXED = 3
_MAX_PATH = 260
_BITBUCKET_KEY = (
    r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume"
)


# Fixed-width field types: ctypes.wintypes has other sizes off Windows.
# shellapi.h packs its structures to 1 byte on 32-bit Windows only.
class _SHFILEOPSTRUCTW(ctypes.Structure):
    if ctypes.sizeof(ctypes.c_void_p) == 4:
        _pack_ = 1
        _layout_ = "ms"
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("wFunc", ctypes.c_uint32),
        ("pFrom", ctypes.c_void_p),
        ("pTo", ctypes.c_void_p),
        ("fFlags", ctypes.c_uint16),
        ("fAnyOperationsAborted", ctypes.c_int32),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", ctypes.c_void_p),
    ]


class _SHQUERYRBINFO(ctypes.Structure):
    if ctypes.sizeof(ctypes.c_void_p) == 4:
        _pack_ = 1
        _layout_ = "ms"
    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("i64Size", ctypes.c_int64),
        ("i64NumItems", ctypes.c_int64),
    ]

__all__ = [
    "TrashError",
    "TrashedCopy",
    "CopyStatus",
    "path_size",
    "parse_recycle_info",
    "LinuxTrash",
    "WindowsTrash",
    "default_trash",
]


class TrashError(Exception):
    """An item could not be trashed; message is user-facing, no paths."""


@dataclass(frozen=True)
class TrashedCopy:
    """What is needed to find one trashed item again."""

    trashed_path: str | None  # None: trashed, but could not be found again
    info_path: str | None
    info_original: str  # original path exactly as the info file states it
    stamp: str  # deletion time exactly as the info file states it
    size: int


CopyStatus = Literal["present", "gone", "unknown"]


def path_size(path: Path) -> int:
    """Size of a file, or the recursive total of a folder's files.

    Symlinks count as themselves and are not followed. Raises
    ``OSError`` rather than undercounting an unreadable folder.
    """
    info = os.lstat(path)
    if not stat.S_ISDIR(info.st_mode):
        return info.st_size
    with os.scandir(path) as children:
        return sum(path_size(Path(child.path)) for child in children)


def _same_volume(a: Path, b: Path) -> bool:
    return os.stat(a).st_dev == os.stat(b).st_dev


def _mount_root(path: Path) -> Path:
    """The top folder of the drive holding the folder *path*."""
    while not os.path.ismount(path) and path != path.parent:
        path = path.parent
    return path


def _default_home_trash() -> Path:
    data_home = os.environ.get("XDG_DATA_HOME", "")
    # The XDG spec says relative values are to be ignored.
    if not os.path.isabs(data_home):
        return Path.home() / ".local" / "share" / "Trash"
    return Path(data_home) / "Trash"


def _read_info(path: Path) -> tuple[str, str] | None:
    """The raw ``(Path, DeletionDate)`` of an info file, or None."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    if not lines or lines[0] != "[Trash Info]":
        return None
    fields: dict[str, str] = {}
    for line in lines[1:]:
        key, sep, value = line.partition("=")
        if sep:
            fields.setdefault(key, value)
    if "Path" not in fields or "DeletionDate" not in fields:
        return None
    return fields["Path"], fields["DeletionDate"]


def _linux_paired(trashed: Path, info: Path) -> bool:
    """``<trash>/files/<name>`` with ``<trash>/info/<name>.trashinfo``."""
    return (
        (trashed.parent.name, info.parent.name) == ("files", "info")
        and trashed.parent.parent == info.parent.parent
        and info.name == f"{trashed.name}.trashinfo"
    )


def _windows_paired(trashed: Path, info: Path) -> bool:
    """``$R<rest>`` with ``$I<rest>`` in the same folder."""
    return (
        trashed.parent == info.parent
        and (trashed.name[:2].upper(), info.name[:2].upper()) == ("$R", "$I")
        and trashed.name[2:] == info.name[2:]
    )


def _copy_status(
    copy: TrashedCopy,
    read_info: Callable[[Path], tuple[str, str] | None],
    paired: Callable[[Path, Path], bool],
) -> CopyStatus:
    """The state of *copy*; the gate before any permanent deletion.

    ``read_info`` returns the ``(original path, deletion stamp)`` that
    an info file states, or None if it cannot be read. ``paired`` says
    whether an item path and an info path belong to one trash entry.
    """
    if copy.trashed_path is None or copy.info_path is None:
        return "unknown"
    # Before touching either path: the records could have been edited.
    paths = Path(copy.trashed_path), Path(copy.info_path)
    if not all(p.is_absolute() and ".." not in p.parts for p in paths):
        return "unknown"
    if not paired(*paths):
        return "unknown"
    try:
        os.lstat(copy.trashed_path)
    except (FileNotFoundError, NotADirectoryError):
        return "gone"
    except OSError:
        return "unknown"
    info = read_info(Path(copy.info_path))
    if info is None:
        return "unknown"
    if info != (copy.info_original, copy.stamp):
        return "gone"  # the name now belongs to another item
    # Compare with the size measured before the move, not with any size
    # the system recorded, which may be counted differently.
    try:
        size = path_size(Path(copy.trashed_path))
    except (OSError, RecursionError):  # RecursionError: folders too deep
        return "unknown"
    return "present" if size == copy.size else "unknown"


def _fitted_name(name: str, counter: str) -> str:
    """*name* with *counter* before the suffix, shortened to fit.

    The stem is cut by whole characters and the suffix kept, unless
    the suffix leaves no room for a stem: then the whole name is cut.
    """
    stem, suffix = Path(name).stem, Path(name).suffix
    if len(os.fsencode(name[:1] + counter + suffix)) > _MAX_NAME_BYTES:
        stem, suffix = name, ""
    while len(os.fsencode(stem + counter + suffix)) > _MAX_NAME_BYTES:
        stem = stem[:-1]
    return stem + counter + suffix


def _reserve_name(trash: Path, name: str) -> tuple[Path, Path, int]:
    """Claim a free name: ``(files path, info path, open info fd)``.

    Creating the info file with ``O_EXCL`` is what claims the name. A
    name whose ``files`` entry exists is skipped too, because the later
    rename would silently overwrite it.
    """
    number = 1
    while True:
        candidate = _fitted_name(name, f" {number}" if number > 1 else "")
        target = trash / "files" / candidate
        info = trash / "info" / f"{candidate}.trashinfo"
        if not os.path.lexists(target):
            try:
                fd = os.open(info, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                return target, info, fd
        number += 1


def _unlink_quietly(path: Path) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


class LinuxTrash:
    """The freedesktop.org trash: the home trash or a drive's own."""

    def __init__(
        self,
        *,
        home_trash: Path | None = None,
        uid: int | None = None,
        same_volume: Callable[[Path, Path], bool] | None = None,
        mount_root: Callable[[Path], Path] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._home_trash = (
            Path(home_trash) if home_trash is not None else _default_home_trash()
        )
        self._uid = uid
        self._same_volume = same_volume or _same_volume
        self._mount_root = mount_root or _mount_root
        self._clock = clock or datetime.now

    def move(self, path: Path) -> TrashedCopy:
        """Move the file or folder *path* to its drive's trash."""
        path = Path(path)
        try:
            # Resolve the parent only: a symlink item is trashed itself.
            source = path.parent.resolve() / path.name
            size = path_size(source)
            trash, original = self._trash_for(source)
            for folder in (trash / "files", trash / "info"):
                folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            if ".." in trash.parts:  # status() accepts no ".." in records
                trash = trash.resolve()
            target, info, fd = _reserve_name(trash, source.name)
            info_original = quote(os.fsencode(original), safe="/")
            stamp = self._clock().strftime("%Y-%m-%dT%H:%M:%S")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(
                        f"[Trash Info]\nPath={info_original}\n"
                        f"DeletionDate={stamp}\n"
                    )
                os.rename(source, target)
            except BaseException:
                _unlink_quietly(info)
                raise
        except OSError as exc:
            # str(exc) would include paths; strerror does not.
            raise TrashError(
                f"Could not move “{path.name}” to the trash: "
                f"{exc.strerror or 'unexpected system error'}. "
                "It was left in place."
            ) from exc
        return TrashedCopy(str(target), str(info), info_original, stamp, size)

    def _trash_for(self, source: Path) -> tuple[Path, str]:
        """The trash folder for *source* and the ``Path=`` to record."""
        anchor = self._home_trash
        while not anchor.exists() and anchor != anchor.parent:
            anchor = anchor.parent
        if self._same_volume(source.parent, anchor):
            return self._home_trash, str(source)

        top = Path(self._mount_root(source.parent)).resolve()
        try:
            relative = source.relative_to(top)
        except ValueError:
            raise TrashError(
                f"Could not find the drive trash for “{source.name}”. "
                "It was left in place."
            ) from None
        return self._drive_trash(top), str(relative)

    def _drive_trash(self, top: Path) -> Path:
        uid = self._uid if self._uid is not None else os.getuid()
        shared = top / ".Trash"
        try:
            mode = os.lstat(shared).st_mode  # lstat: a symlink is not a dir
        except FileNotFoundError:
            mode = 0
        if stat.S_ISDIR(mode) and mode & stat.S_ISVTX:
            trash = shared / str(uid)
        else:
            trash = top / f".Trash-{uid}"
        trash.mkdir(mode=0o700, exist_ok=True)
        return trash

    def status(self, copy: TrashedCopy) -> CopyStatus:
        """Whether *copy* is still in the trash as it was put there."""
        return _copy_status(copy, _read_info, _linux_paired)

    def purge(self, copy: TrashedCopy) -> bool:
        """Permanently remove *copy*; True only if it was and now is not."""
        if self.status(copy) != "present":
            return False
        return _remove_copy(copy)


def _make_writable(path: str | Path) -> None:
    """Clear the read-only bit, which stops Windows deleting a file."""
    mode = os.lstat(path).st_mode
    if not stat.S_ISLNK(mode):  # chmod would change the link's target
        os.chmod(path, stat.S_IMODE(mode) | stat.S_IWRITE)


def _remove_tree(folder: Path) -> None:
    """``shutil.rmtree`` that also removes read-only items."""

    def retry(function, path, error) -> None:
        if not isinstance(error, PermissionError) or function not in (
            os.unlink,
            os.rmdir,
        ):
            raise error
        _make_writable(path)
        function(path)

    # rmtree never follows symlinks. ``onerror`` is deprecated from 3.12.
    if sys.version_info >= (3, 12):
        shutil.rmtree(folder, onexc=retry)
    else:
        shutil.rmtree(
            folder, onerror=lambda function, path, info: retry(function, path, info[1])
        )


def _remove_copy(copy: TrashedCopy) -> bool:
    """Permanently remove a copy already confirmed to be present."""
    target = Path(copy.trashed_path)
    try:
        if stat.S_ISDIR(os.lstat(target).st_mode):
            _remove_tree(target)
        else:
            try:
                os.unlink(target)
            except PermissionError:
                _make_writable(target)
                os.unlink(target)
    except OSError:
        return False  # keep the info file so the item stays listed
    # Content first, then info: a leftover info file is harmless.
    _unlink_quietly(Path(copy.info_path))
    return True


def parse_recycle_info(data: bytes) -> tuple[str, int, int] | None:
    """``(original path, size, FILETIME)`` of a ``$I`` file, or None."""
    if len(data) < 24:
        return None
    version, size, filetime = struct.unpack_from("<qqq", data)
    if version == 1:
        raw = data[24 : 24 + 520]
        if len(raw) != 520:
            return None
    elif version == 2 and len(data) >= 28:
        (count,) = struct.unpack_from("<i", data, 24)
        raw = data[28 : 28 + count * 2] if count > 0 else b""
        if len(raw) != count * 2:
            return None
    else:
        return None
    # surrogatepass: Windows allows unpaired surrogates in file names.
    try:
        original = raw.decode("utf-16-le", "surrogatepass").split("\0", 1)[0]
    except UnicodeDecodeError:
        return None
    return (original, size, filetime) if original else None


def _read_recycle_info(path: Path) -> tuple[str, int, int] | None:
    try:
        data = path.read_bytes()
    except OSError:
        return None
    return parse_recycle_info(data)


def _read_recycle_stamp(path: Path) -> tuple[str, str] | None:
    info = _read_recycle_info(path)
    return None if info is None else (info[0], str(info[2]))


def _readable_subfolders(folder: Path) -> list[Path]:
    """The subfolders of *folder* that this user may list."""
    found = []
    try:
        with os.scandir(folder) as children:
            candidates = [Path(c.path) for c in children if c.is_dir()]
    except OSError:
        return []
    for candidate in sorted(candidates):
        try:
            with os.scandir(candidate):
                found.append(candidate)
        except PermissionError:
            pass  # another user's Recycle Bin
    return found


def _too_long(path: str) -> bool:
    # Windows counts UTF-16 units, not characters.
    return len(path.encode("utf-16-le", "surrogatepass")) // 2 >= _MAX_PATH


def _ends_badly(name: str) -> bool:
    """Whether Windows would drop the end of *name* and hit a sibling."""
    return name.endswith((".", " ")) and name not in (".", "..")


def _path_refusal(given: Path, source: Path) -> str | None:
    """Why the shell must not be handed *source*, or None.

    *given* is checked too: resolving on Windows can drop the very dot
    or space being looked for. A folder is checked all the way down,
    without following symlinks.
    """
    name = given.name
    dotted = (
        f"“{name}” cannot go to the Recycle Bin: a name in its path ends "
        "in a dot or a space. It was left in place."
    )
    # parts[0] of an absolute path is the drive root, not a name.
    for path in (given, source):
        if any(map(_ends_badly, path.parts[bool(path.anchor) :])):
            return dotted
    if not stat.S_ISDIR(os.lstat(source).st_mode):
        return None  # the preflight checks the length of the item itself

    folders = [str(source)]
    try:
        while folders:
            with os.scandir(folders.pop()) as children:
                for child in children:
                    if _ends_badly(child.name):
                        return (
                            f"“{name}” cannot go to the Recycle Bin: something "
                            "inside it has a name that ends in a dot or a "
                            "space. It was left in place."
                        )
                    if _too_long(child.path):
                        return (
                            f"A path inside “{name}” is too long for the "
                            "Recycle Bin. It was left in place."
                        )
                    if child.is_dir(follow_symlinks=False):
                        folders.append(child.path)
    except OSError:
        return (
            f"Could not read everything inside “{name}”. It was left in place."
        )
    return None


def _check_recyclable(
    path: str,
    size: int,
    root: str,
    *,
    drive_type: Callable[[str], int],
    has_bin: Callable[[str], bool],
    bin_settings: Callable[[str], tuple[int | None, int | None]],
) -> str | None:
    """Why recycling *path* might delete it for good, or None if safe.

    The probes take the drive root. ``bin_settings`` returns
    ``(NukeOnDelete, MaxCapacity in MB)``, None where not set. A probe
    that raises ``OSError`` refuses: safety could not be confirmed.
    """
    name = PureWindowsPath(path).name
    if _too_long(path):
        return (
            f"The path of “{name}” is too long for the Recycle Bin. "
            "It was left in place."
        )
    try:
        if drive_type(root) != _DRIVE_FIXED or not has_bin(root):
            return "This drive has no Recycle Bin. The file was left in place."
        nuke, capacity = bin_settings(root)
    except OSError:
        return (
            "Could not check the Recycle Bin of this drive. "
            "The file was left in place."
        )
    if nuke == 1:
        return (
            "The Recycle Bin is turned off for this drive. "
            "The file was left in place."
        )
    if capacity is not None and capacity * 1024 * 1024 < size:
        return (
            f"“{name}” is larger than the Recycle Bin of this drive. "
            "It was left in place."
        )
    return None


# The functions below call Windows and cannot run elsewhere.


def _drive_type(root: str) -> int:
    function = ctypes.windll.kernel32.GetDriveTypeW
    function.argtypes = [ctypes.c_wchar_p]
    function.restype = ctypes.c_uint32
    return function(root)


def _has_recycle_bin(root: str) -> bool:
    function = ctypes.windll.shell32.SHQueryRecycleBinW
    function.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(_SHQUERYRBINFO)]
    function.restype = ctypes.c_int32  # HRESULT, checked here
    info = _SHQUERYRBINFO(cbSize=ctypes.sizeof(_SHQUERYRBINFO))
    return function(root, ctypes.byref(info)) == 0  # S_OK


def _bin_settings(root: str) -> tuple[int | None, int | None]:
    """The user's Recycle Bin settings for the drive at *root*."""
    import winreg

    function = ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW
    function.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
    function.restype = ctypes.c_int32  # BOOL
    volume = ctypes.create_unicode_buffer(50)
    if not function(root, volume, len(volume)):
        raise OSError("GetVolumeNameForVolumeMountPointW failed")
    # "\\?\Volume{guid}\" -> "{guid}"
    guid = volume.value[volume.value.index("{") : volume.value.index("}") + 1]

    values: list[int | None] = [None, None]
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, f"{_BITBUCKET_KEY}\\{guid}"
        ) as key:
            for index, name in enumerate(("NukeOnDelete", "MaxCapacity")):
                try:
                    values[index] = winreg.QueryValueEx(key, name)[0]
                except FileNotFoundError:
                    pass
    except FileNotFoundError:
        pass  # no settings of its own: the Recycle Bin is on
    return values[0], values[1]


def _default_preflight(path: Path, size: int) -> str | None:
    return _check_recyclable(
        str(path),
        size,
        path.anchor,
        drive_type=_drive_type,
        has_bin=_has_recycle_bin,
        bin_settings=_bin_settings,
    )


def _double_null(path: str) -> ctypes.Array:
    """*path* as the double-null-terminated list SHFileOperationW reads."""
    return ctypes.create_unicode_buffer(path + "\0")  # adds the second null


def _default_recycle(path: str) -> None:
    function = ctypes.windll.shell32.SHFileOperationW
    function.argtypes = [ctypes.POINTER(_SHFILEOPSTRUCTW)]
    function.restype = ctypes.c_int
    source = _double_null(path)
    operation = _SHFILEOPSTRUCTW(
        wFunc=_FO_DELETE,
        pFrom=ctypes.cast(source, ctypes.c_void_p),
        fFlags=_RECYCLE_FLAGS,
    )
    result = function(ctypes.byref(operation))
    if result or operation.fAnyOperationsAborted:
        raise OSError(f"SHFileOperationW failed (code {result:#x})")


def _default_bin_dirs(path: Path) -> list[Path]:
    return _readable_subfolders(Path(path.anchor) / "$Recycle.Bin")


class WindowsTrash:
    """The Windows Recycle Bin."""

    def __init__(
        self,
        *,
        recycle: Callable[[str], None] | None = None,
        preflight: Callable[[Path, int], str | None] | None = None,
        bin_dirs: Callable[[Path], list[Path]] | None = None,
    ) -> None:
        self._recycle = recycle or _default_recycle
        self._preflight = preflight or _default_preflight
        self._bin_dirs = bin_dirs or _default_bin_dirs

    def move(self, path: Path) -> TrashedCopy:
        """Send the file or folder *path* to its drive's Recycle Bin."""
        path = Path(path)
        failed = (
            f"Could not move “{path.name}” to the Recycle Bin. "
            "It was left in place."
        )
        try:
            # The shell deletes relative paths for good: pass a full one.
            source = path.parent.resolve() / path.name
            refusal = _path_refusal(path, source)
            if refusal is None:
                size = path_size(source)
                refusal = self._preflight(source, size)
        except OSError as exc:
            raise TrashError(failed) from exc
        if refusal is not None:
            raise TrashError(refusal)

        before = set(self._records(source))
        failure = None
        try:
            self._recycle(str(source))
        except OSError as exc:
            failure = exc
        if os.path.lexists(source):
            # A folder with a file in use may have been moved only in part.
            try:
                whole = path_size(source) == size
            except OSError:
                whole = False
            if whole:
                raise TrashError(failed) from failure
            raise TrashError(
                f"Only part of “{path.name}” was moved: what is missing from "
                "it is in the Recycle Bin, and the rest was left in place."
            ) from failure

        # The file has gone: from here on, report it as trashed.
        wanted = str(source).lower()
        matches = []
        for record in self._records(source):
            if record in before:
                continue
            info = _read_recycle_info(record)
            if info is not None and info[0].lower() == wanted:
                matches.append((info[2], record, info[0]))
        if not matches:
            return TrashedCopy(None, None, str(source), "", size)
        filetime, record, original = max(matches)
        content = record.with_name("$R" + record.name[2:])
        return TrashedCopy(
            str(content), str(record), original, str(filetime), size
        )

    def _records(self, source: Path) -> list[Path]:
        """The ``$I`` files of the Recycle Bin that would hold *source*."""
        records: list[Path] = []
        try:
            folders = self._bin_dirs(source)
        except OSError:
            return records
        for folder in folders:
            try:
                with os.scandir(folder) as children:
                    records.extend(
                        Path(c.path)
                        for c in children
                        if c.name.upper().startswith("$I")
                    )
            except OSError:
                pass
        return records

    def status(self, copy: TrashedCopy) -> CopyStatus:
        """Whether *copy* is still in the Recycle Bin as it was put there."""
        return _copy_status(copy, _read_recycle_stamp, _windows_paired)

    def purge(self, copy: TrashedCopy) -> bool:
        """Permanently remove *copy*; True only if it was and now is not."""
        if self.status(copy) != "present":
            return False
        return _remove_copy(copy)


def default_trash() -> LinuxTrash | WindowsTrash:
    """The trash of the system the app is running on."""
    if sys.platform == "win32":
        return WindowsTrash()
    return LinuxTrash()
