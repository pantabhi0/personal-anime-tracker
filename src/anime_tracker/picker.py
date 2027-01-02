"""Root picker backend: validation, overlap rule, directory listing.

Registered library roots must not overlap — a candidate is rejected when
its normalized path equals, is inside, or contains an existing root
(Windows-normalized for case/drives). Users with a nested layout must
register sibling folders instead.

Windows-only behavior (drive enumeration) sits behind the
``sys.platform == "win32"`` seam in :func:`list_drives` so it is
unit-testable on Linux and gate-tested on Windows (Task 8).
"""

from __future__ import annotations

import os
import posixpath
import sys
from pathlib import Path
from typing import Callable

from anime_tracker.settings import Root

VALID_KINDS = frozenset({"completed", "ongoing", "later"})


def _is_windows() -> bool:
    return sys.platform == "win32"


def _resolved_absolute_str(raw: str) -> str:
    """Absolute, resolved (where the path exists), case preserved."""
    expanded = os.path.expanduser(str(raw))
    candidate = Path(expanded)
    if candidate.exists():
        return str(candidate.resolve())
    return os.path.normpath(os.path.abspath(expanded))


def normalize_path_str(raw: str) -> str:
    """Absolute, resolved, separator-normalized path string.

    Case-folded via ``os.path.normcase`` (identity on POSIX, lowercasing
    on Windows) so the result is suitable for comparison.
    """
    return os.path.normcase(_resolved_absolute_str(raw))


def _segments(path: str, normcase: Callable[[str], str]) -> tuple[str, ...]:
    # Treat both separators as delimiters so Windows-style paths compare
    # correctly even when this runs on Linux (injected-normcase tests).
    unified = str(path).replace("\\", "/")
    normalized = posixpath.normpath(unified)
    # os.path.normcase on Windows also converts "/" to "\\" — re-unify so
    # the split below works on every host (CI Windows job caught this:
    # without it each path collapsed to one segment and nothing overlapped).
    folded = normcase(normalized).replace("\\", "/")
    return tuple(part for part in folded.split("/") if part not in ("", "."))


def paths_overlap(
    a: str,
    b: str,
    *,
    normcase: Callable[[str], str] = os.path.normcase,
) -> bool:
    """True when either path equals or is a descendant of the other.

    Path-segment aware (never string-prefix): ``/lib/Anime`` does not
    overlap ``/lib/Anime2``.
    """
    segs_a = _segments(a, normcase)
    segs_b = _segments(b, normcase)
    shorter, longer = (segs_a, segs_b) if len(segs_a) <= len(segs_b) else (segs_b, segs_a)
    return longer[: len(shorter)] == shorter


def validate_new_root(raw_path: str, kind: str, existing: list[Root]) -> Root:
    """Validate a candidate library root and return it as a ``Root``.

    Raises ``ValueError`` with a user-facing message when the kind is
    unknown, the path is empty, does not exist, is not a directory, or
    overlaps an existing root. The returned ``Root`` path is
    normalized-absolute (the invariant later tasks rely on); original
    case is preserved for display/storage — case folding is applied
    only to the overlap comparison.
    """
    if kind not in VALID_KINDS:
        raise ValueError(
            f"Unknown root kind {kind!r}: choose 'completed', 'ongoing' or 'later'."
        )
    if raw_path is None or not str(raw_path).strip():
        raise ValueError("Choose a folder for the library root.")
    normalized = _resolved_absolute_str(str(raw_path).strip())
    candidate = Path(normalized)
    if not candidate.exists():
        raise ValueError(f"Folder does not exist: {normalized}")
    if not candidate.is_dir():
        raise ValueError(f"Path is not a folder: {normalized}")
    for root in existing:
        if paths_overlap(normalized, root.path):
            raise ValueError(
                f"Folder overlaps an existing library root: {root.path}. "
                "Library roots cannot be nested inside, equal to, or contain "
                "one another — choose a separate sibling folder."
            )
    return Root(path=normalized, kind=kind)  # type: ignore[arg-type]


def list_drives() -> list[Path]:
    """Drive roots for the picker start screen.

    Windows: existing drive roots (``C:\\`` …). Other OSes: home and ``/``.
    """
    if _is_windows():
        drives: list[Path] = []
        for code in range(ord("A"), ord("Z") + 1):
            root = Path(f"{chr(code)}:\\")
            try:
                if root.exists():
                    drives.append(root)
            except OSError:
                continue
        return drives
    return [Path.home(), Path("/")]


def list_child_dirs(path: Path) -> list[Path]:
    """Immediate subdirectories of *path*, dot-dirs skipped, sorted by name.

    Raises ``ValueError`` (user-facing) when *path* is missing or not a
    directory, so the route layer can render it as an error field.
    """
    base = Path(path)
    if not base.exists():
        raise ValueError(f"Folder does not exist: {base}")
    if not base.is_dir():
        raise ValueError(f"Path is not a folder: {base}")
    try:
        children = list(base.iterdir())
    except OSError as exc:
        raise ValueError(f"Could not list folder: {base}") from exc
    dirs = [
        child
        for child in children
        if not child.name.startswith(".") and child.is_dir()
    ]
    return sorted(dirs, key=lambda p: (p.name.casefold(), p.name))


def default_start() -> Path:
    """Picker start directory: the home dir (on Windows the picker
    endpoint returns drives instead — route behavior in Task 8)."""
    return Path.home()
