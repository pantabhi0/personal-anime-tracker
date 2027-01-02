"""Entry-folder moves between library roots, plus state migration.

Safety rules (spec §8.12 / Review Focus #2):

- The entry becomes a direct child of the destination folder
  (``dest_root / entry_path.name``): a library root, or a season folder
  inside a Later root (:func:`move_into_season`). A pre-existing
  destination aborts — moves never overwrite or merge folders.
- Season folders are removed only when empty (``os.rmdir``).
- Same-volume moves are a single ``os.rename``.
- Cross-volume moves copy the whole tree to a temporary sibling in
  the destination root, verify completeness (same relative file set
  and sizes), rename the verified copy into place, and only then
  remove the source. Any failure before the rename cleans up the
  partial copy and leaves the source untouched. If removing the
  source fails after a verified rename, both complete copies are
  kept and the error says so (deleting the verified destination
  could lose the only intact copy if the source was partly removed).

No handles are kept open on entry files by the app, so rename/copy
needs no special handling; OS failures (e.g. file locks on Windows)
surface as :class:`MoveError` carrying the OS message.
"""

from __future__ import annotations

import os
import shutil
import uuid
from pathlib import Path

from anime_tracker import state
from anime_tracker.library import is_season_folder
from anime_tracker.picker import normalize_path_str

__all__ = [
    "MoveError",
    "move_entry_files",
    "move_into_season",
    "remove_empty_season_folder",
    "migrate_entry_state",
]


class MoveError(Exception):
    """A move cannot proceed safely; message is user-facing."""


def _same_volume(a: Path, b: Path) -> bool:
    """True when *a* and *b* live on the same filesystem volume.

    Seam for tests: monkeypatch to ``False`` to exercise the
    cross-volume copy path on a single-volume machine. Unstatable
    paths are treated as cross-volume (the safe, copying branch).
    """
    try:
        return Path(a).stat().st_dev == Path(b).stat().st_dev
    except OSError:
        return False


def _file_map(root: Path) -> dict[str, int]:
    """Relative file path -> size for every file under *root*."""
    root = Path(root)
    result: dict[str, int] = {}
    for path in root.rglob("*"):
        if path.is_file():
            result[str(path.relative_to(root))] = path.stat().st_size
    return result


def _verify_copy(src: Path, dst: Path) -> None:
    """Raise ``MoveError`` unless *dst* mirrors *src*'s files+sizes."""
    src_map = _file_map(Path(src))
    dst_map = _file_map(Path(dst))
    if src_map == dst_map:
        return
    missing = sorted(set(src_map) - set(dst_map))
    extra = sorted(set(dst_map) - set(src_map))
    resized = sorted(
        name for name in set(src_map) & set(dst_map) if src_map[name] != dst_map[name]
    )
    problems = []
    if missing:
        problems.append(f"missing files: {', '.join(missing[:3])}")
    if extra:
        problems.append(f"unexpected files: {', '.join(extra[:3])}")
    if resized:
        problems.append(f"size mismatches: {', '.join(resized[:3])}")
    raise MoveError(
        "Copy verification failed ("
        + "; ".join(problems)
        + f") for {src} -> {dst}. The original folder was left untouched."
    )


def _remove_quietly(path: Path) -> None:
    """Best-effort removal of a partial temp copy (dir, file or link)."""
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)
        elif os.path.lexists(path):
            path.unlink()
    except OSError:
        pass


def _check_relative_links(entry_path: Path, dest: Path) -> None:
    """Raise ``MoveError`` if renaming *entry_path* to *dest* would break a link.

    Checks the entry and every link inside it. A relative link that works
    now must lead to the same file from its new place; *dest* does not exist
    yet, so targets inside it are looked up at their present location.
    """
    old_base = os.path.realpath(entry_path)
    new_base = os.path.join(os.path.realpath(dest.parent), dest.name)
    if os.path.islink(entry_path):
        links = [(str(entry_path), new_base)]  # what it points at stays put
    else:
        links = []
        for folder, dirs, files in os.walk(entry_path):  # does not follow links
            for name in dirs + files:
                path = os.path.join(folder, name)
                if os.path.islink(path):
                    links.append((path, os.path.join(new_base, os.path.relpath(path, entry_path))))
    for link, new_link in links:
        target = os.readlink(link)
        if os.path.isabs(target) or not os.path.exists(link):
            continue
        found = os.path.normpath(os.path.join(os.path.dirname(new_link), target))
        if found == new_base or found.startswith(new_base + os.sep):
            found = old_base + found[len(new_base):]
        if not (os.path.exists(found) and os.path.samefile(found, link)):
            shown = entry_path.name if link == str(entry_path) else os.path.relpath(link, entry_path)
            raise MoveError(
                f"“{shown}” is a relative link that would stop working in the new "
                f"place, so “{entry_path.name}” was not moved."
            )


def move_entry_files(entry_path: Path, dest_root: Path) -> Path:
    """Move the entry folder *entry_path* into *dest_root*.

    The destination is ``dest_root / entry_path.name`` (the entry
    becomes a direct child of the root). Returns the destination
    path. Raises :class:`MoveError` — leaving everything untouched —
    when the source is missing/not a directory, the destination root
    is missing/not a directory, the destination already exists, the
    entry is already a direct child of the destination root, or the
    destination root is the entry itself or inside it, or a same-volume
    move would break a relative link.
    """
    entry_path = Path(entry_path)
    dest_root = Path(dest_root)

    if not entry_path.exists() or not entry_path.is_dir():
        raise MoveError(f"Entry folder does not exist or is not a folder: {entry_path}")
    if not dest_root.exists() or not dest_root.is_dir():
        raise MoveError(
            f"Destination library folder does not exist or is not a folder: {dest_root}"
        )
    if not entry_path.name:
        raise MoveError(f"Entry folder has no name to move under: {entry_path}")

    dest = dest_root / entry_path.name

    # Normalize for comparison (case-folded on Windows via normcase).
    norm_entry = normalize_path_str(str(entry_path))
    norm_root = normalize_path_str(str(dest_root))
    norm_dest = normalize_path_str(str(dest))
    if norm_entry == norm_dest:
        # Entry already sits directly in the destination root (dest is
        # itself): moving would be a no-op. Comparison is normalized,
        # so case-only differences on Windows are caught too.
        raise MoveError(
            f"“{entry_path.name}” is already in that library folder — nothing to move."
        )
    if norm_entry == norm_root or norm_root.startswith(norm_entry + os.sep):
        raise MoveError(
            "The destination library folder is the entry itself or inside it — "
            f"cannot move “{entry_path.name}” into {dest_root}."
        )
    if os.path.lexists(dest):
        raise MoveError(
            f"A folder named “{entry_path.name}” already exists in {dest_root} — "
            "move aborted; nothing was overwritten or merged."
        )

    if _same_volume(entry_path, dest_root):
        _check_relative_links(entry_path, dest)
        try:
            os.rename(entry_path, dest)
        except OSError as exc:
            raise MoveError(
                f"Could not move “{entry_path.name}” to {dest_root}: {exc}"
            ) from exc
        return dest

    # Cross-volume: copy to a temp sibling, verify, rename into place,
    # then remove the source. Until the rename lands, the source is
    # untouched and any failure just discards the temp copy.
    tmp_dest = dest_root / f".{entry_path.name}.moving-{uuid.uuid4().hex}.tmp"
    try:
        shutil.copytree(entry_path, tmp_dest)
        _verify_copy(entry_path, tmp_dest)
        os.rename(tmp_dest, dest)
    except MoveError:
        _remove_quietly(tmp_dest)
        raise
    except BaseException as exc:
        _remove_quietly(tmp_dest)
        if not isinstance(exc, Exception):
            raise  # KeyboardInterrupt/SystemExit: cleaned up, not wrapped
        raise MoveError(
            f"Could not copy “{entry_path.name}” to {dest_root}: {exc} "
            "The original folder was left untouched."
        ) from exc

    try:
        shutil.rmtree(entry_path)
    except OSError as exc:
        raise MoveError(
            f"“{entry_path.name}” was copied to {dest} and verified, but the "
            f"original folder could not be removed ({exc}). Both copies "
            "remain — delete the original manually when ready."
        ) from exc
    return dest


def move_into_season(entry_path: Path, root: Path, season: str | None) -> Path:
    """Move *entry_path* into the *season* folder of the Later root *root*.

    An existing folder of that name in any letter case is reused. With no
    season the entry goes directly into *root*. Raises :class:`MoveError`
    as :func:`move_entry_files` does, and for a seasonless entry named like
    a season folder; a season folder made for a failed move is removed again.
    """
    root = Path(root)
    if season is None:
        name = Path(entry_path).name
        if is_season_folder(name):
            raise MoveError(
                f"“{name}” is named like a season folder, so the app would stop listing "
                "it as a show in Later. Rename the folder first, then move it."
            )
        return move_entry_files(entry_path, root)
    created = False
    try:
        folder = next(
            (c for c in root.iterdir() if c.name.lower() == season.lower() and c.is_dir()),
            None,
        )
        if folder is None:
            folder = root / season
            folder.mkdir()
            created = True
    except OSError as exc:
        raise MoveError(
            f"Could not create the season folder “{season}” in {root}: {exc}"
        ) from exc
    try:
        return move_entry_files(entry_path, folder)
    except BaseException:
        if created:
            _rmdir_if_empty(folder)
        raise


def remove_empty_season_folder(folder: Path, root: Path) -> None:
    """Remove *folder* if it is an empty season folder directly inside *root*."""
    folder = Path(folder)
    if folder.parent == Path(root) and is_season_folder(folder.name):
        _rmdir_if_empty(folder)


def _rmdir_if_empty(folder: Path) -> None:
    try:
        os.rmdir(folder)  # refuses a folder with anything in it
    except OSError:
        pass


def migrate_entry_state(
    *,
    meta_path: Path,
    favorites_path: Path,
    flags_path: Path,
    old_key: str,
    new_key: str,
) -> None:
    """Re-key cached metadata, favorites and flags after a folder move.

    Thin wrapper over :func:`state.migrate_entry_key` (the single
    implementation, keyed by the ``state.*_KEY`` names) so that
    ``state`` never imports this module. Missing files are fine, and
    a missing ``old_key`` leaves each file untouched.

    Overwrite semantics: in the meta dict the record stored under
    ``old_key`` replaces any existing record under ``new_key``;
    favorites are de-duplicated. This is safe in the normal flow —
    ``move_entry_files`` aborts on a destination collision, so a
    pre-existing ``new_key`` record can only be a stale orphan.

    The history and finished logs are not handled here: the move route
    re-keys them with :func:`tracking.rename_in_log`.
    """
    state.migrate_entry_key(
        {
            state.META_KEY: Path(meta_path),
            state.FAVORITES_KEY: Path(favorites_path),
            state.FLAGS_KEY: Path(flags_path),
        },
        old_key,
        new_key,
    )
