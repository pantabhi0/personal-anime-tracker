"""Move items to the system trash, recognise them later, and purge them.

Linux follows the freedesktop.org trash specification directly, so
trashed items show up in the desktop file manager.

Safety rules:

- Nothing is ever copied and deleted: an item goes to the trash of its
  own drive by a single ``os.rename``. If that fails, :class:`TrashError`
  is raised and the item stays where it was.
- :meth:`LinuxTrash.purge` removes only a copy that still matches what
  :meth:`LinuxTrash.move` recorded (info file path and date, size).
- Symlinks are moved and unlinked as links, never followed.

Constructing a trash object does no filesystem work.
"""

from __future__ import annotations

import os
import shutil
import stat
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal
from urllib.parse import quote

# A trashed name must leave room for ".trashinfo" within the usual
# 255-byte file name limit.
_MAX_NAME_BYTES = 255 - len(".trashinfo")

__all__ = [
    "TrashError",
    "TrashedCopy",
    "CopyStatus",
    "path_size",
    "LinuxTrash",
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
        if copy.trashed_path is None:
            return "unknown"
        try:
            os.lstat(copy.trashed_path)
        except (FileNotFoundError, NotADirectoryError):
            return "gone"
        except OSError:
            return "unknown"
        if copy.info_path is None:
            return "unknown"
        info = _read_info(Path(copy.info_path))
        if info is None:
            return "unknown"
        if info != (copy.info_original, copy.stamp):
            return "gone"  # the name now belongs to another item
        try:
            size = path_size(Path(copy.trashed_path))
        except OSError:
            return "unknown"
        return "present" if size == copy.size else "unknown"

    def purge(self, copy: TrashedCopy) -> bool:
        """Permanently remove *copy*; True only if it was and now is not."""
        if self.status(copy) != "present":
            return False
        target = Path(copy.trashed_path)
        try:
            if stat.S_ISDIR(os.lstat(target).st_mode):
                shutil.rmtree(target)  # never follows symlinks
            else:
                os.unlink(target)
        except OSError:
            return False  # keep the info file so the item stays listed
        # Content first, then info: a leftover info file is harmless.
        _unlink_quietly(Path(copy.info_path))
        return True


def default_trash() -> LinuxTrash:
    """The trash of the system the app is running on."""
    return LinuxTrash()
