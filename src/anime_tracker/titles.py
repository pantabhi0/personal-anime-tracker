"""Folder-name title cleaning, season parsing, and title candidates.

Fresh implementation. Behaviour guided by real-world release folder
names: release-group brackets, ``(2024)`` years, dotted release names
(``Show.1080p.WEB-DL.x264``), quality/codec tag tokens, and season
markers (``S02``, ``Season 2``, ``2nd Season``, trailing cour numbers).
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from anime_tracker.library import Entry

# Tokens that describe a release, never the show title. Compared
# case-insensitively, per word-part split on ``-_. ``.
_TAG_TOKENS: frozenset[str] = frozenset({
    # resolutions / quality
    "1080p", "720p", "480p", "2160p", "1440p", "4k", "8k", "uhd", "fhd", "hd", "sd",
    "10bit", "8bit", "hi10", "hdr", "dv", "sdr",
    # source
    "bluray", "blu-ray", "bd", "bdrip", "brrip", "webrip", "web-dl", "webdl", "web",
    "hdtv", "dvdrip", "dvd", "remux", "mux",
    # codecs
    "x264", "x265", "h264", "h265", "hevc", "avc", "av1", "xvid", "divx", "vp9",
    # audio / subs / language editions
    "aac", "ac3", "eac3", "dts", "flac", "opus", "mp3", "truehd", "atmos",
    "dual", "multi", "multi-audio", "audio", "subs", "sub", "subbed", "dub",
    "dubbed", "eng", "jpn", "english", "japanese", "spa", "fre", "ger", "ita",
    # misc release flags
    "proper", "repack", "batch", "complete", "crf", "bps", "chapters", "internal",
    "limited", "retail", "y9",
})

_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8}
_ROMAN_BY_NUMBER = {n: r.upper() for r, n in _ROMAN.items()}

_SEASON_PATTERNS = [
    # S02, S02E05, S01-S02
    re.compile(r"\bS(\d{1,2})(?:\s*-\s*S?\d{1,2})?(?:E\d{1,4})?\b", re.I),
    re.compile(r"\bSeason[ _-]?(\d{1,2})\b", re.I),
    re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:season|cour|part)\b", re.I),
    re.compile(r"\b(iii|ii|iv|vi{0,3}|v)\s+(?:season|cour|part)\b", re.I),
    re.compile(r"\bPart\s+(\d{1,2})\b", re.I),
]

# Phrases removed from the cleaned title once the season is extracted.
_SEASON_PHRASE_RES = [
    re.compile(r"\bS\d{1,2}(?:\s*-\s*S?\d{1,2})?(?:E\d{1,4})?\b", re.I),
    re.compile(r"\bSeason[ _-]?\d{1,2}\b", re.I),
    re.compile(r"\b\d{1,2}(?:st|nd|rd|th)?\s+(?:season|cour|part)\b", re.I),
    re.compile(r"\b(?:iii|ii|iv|vi{0,3}|v)\s+(?:season|cour|part)\b", re.I),
    re.compile(r"\bPart\s+\d{1,2}\b", re.I),
]

_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
_VERSION_RE = re.compile(r"v\d+", re.I)
_TRAILING_DIGIT_RE = re.compile(r"\b(\d)\s*$")
_TRAILING_ROMAN_RE = re.compile(r"\s(II|III|IV|V|VI|VII|VIII)\s*$", re.I)


def _extract_season(text: str) -> tuple[int | None, bool]:
    """(season, came_from_trailing_marker) for *text*.

    Trailing roman numerals (``Mushoku Tensei II``) and trailing digits
    > 1 imply a season but stay in the cleaned title (see clean_title):
    the marker is only popped for trailing digits.
    """
    for pattern in _SEASON_PATTERNS[:3]:
        m = pattern.search(text)
        if m:
            return int(m.group(1)), False
    m = _SEASON_PATTERNS[3].search(text)
    if m:
        season = _ROMAN.get(m.group(1).lower())
        if season:
            return season, False
    m = _SEASON_PATTERNS[4].search(text)
    if m:
        return int(m.group(1)), False
    m = _TRAILING_ROMAN_RE.search(text)
    if m:
        season = _ROMAN.get(m.group(1).lower())
        if season is not None and season > 1:
            return season, False
    m = _TRAILING_DIGIT_RE.search(text)
    if m and int(m.group(1)) > 1:
        return int(m.group(1)), True
    return None, False


_VIDEO_EXTS = {"mkv", "mp4", "avi", "mov", "mpg", "mpeg", "webm", "ts", "flv", "wmv"}


def _is_tag_token(word: str) -> bool:
    lowered = word.lower()
    if lowered in _VIDEO_EXTS:
        return True
    if _VERSION_RE.fullmatch(lowered):
        return True
    parts = [p for p in re.split(r"[-]", lowered) if p]
    return any(p in _TAG_TOKENS for p in parts) or lowered in _TAG_TOKENS


def clean_title(folder_name: str) -> tuple[str, int | None]:
    """Strip release tags/years/season markers; return (title, season).

    >>> clean_title("[SubsPlease] Spy x Family Season 2 (2023) 1080p x265")
    ('Spy x Family', 2)
    >>> clean_title("Given.1080p.WEB-DL.x264.AAC")
    ('Given', None)
    """
    raw = str(folder_name)
    season, from_trailing = _extract_season(raw)

    base = re.sub(r"\[.*?\]", " ", raw)
    base = re.sub(r"\(.*?\)", " ", base)
    for pattern in _SEASON_PHRASE_RES:
        base = pattern.sub(" ", base)
    base = _YEAR_RE.sub(" ", base)
    # Dotted/underscored release names become spaced words.
    base = re.sub(r"[._]+", " ", base)

    words = [w for w in base.split() if not _is_tag_token(w)]
    if from_trailing and words and words[-1].isdigit() and int(words[-1]) == season:
        words.pop()
    cleaned = re.sub(r"\s+", " ", " ".join(words)).strip(" -–—")
    return cleaned, season


def season_of_title(title: str | None) -> int | None:
    """Season implied by a (candidate) title string, or ``None``.

    Handles ``Season 2``, ``S02``, ``2nd Season``, trailing ``II`` /
    trailing digit > 1 (e.g. ``"Mushoku Tensei II"`` → 2).
    """
    if not title:
        return None
    text = str(title)
    for pattern in _SEASON_PATTERNS[:3]:
        m = pattern.search(text)
        if m:
            return int(m.group(1))
    m = _SEASON_PATTERNS[3].search(text)
    if m:
        return _ROMAN.get(m.group(1).lower())
    m = re.search(r"\s(II|III|IV|V|VI|VII|VIII)\s*$", text, re.I)
    if m:
        return _ROMAN.get(m.group(1).lower())
    m = _TRAILING_DIGIT_RE.search(text)
    if m and int(m.group(1)) > 1:
        return int(m.group(1))
    return None


def normalize_title(s: str) -> str:
    """Lowercase, strip diacritics and punctuation (for fuzzy scoring)."""
    decomposed = unicodedata.normalize("NFKD", str(s or ""))
    without_marks = "".join(c for c in decomposed if not unicodedata.combining(c))
    lowered = without_marks.casefold()
    spaced = "".join(c if c.isalnum() else " " for c in lowered)
    return re.sub(r"\s+", " ", spaced).strip()


def title_candidates(entry: "Entry") -> list[str]:
    """Search strings for *entry*: cleaned folder name, cleaned parent
    folder name, plus season-suffixed variants, de-duplicated."""
    names = [getattr(entry, "name", None) or Path(entry.path).name]
    try:
        parent_name = Path(entry.path).parent.name
    except Exception:
        parent_name = ""
    if parent_name:
        names.append(parent_name)

    out: list[str] = []
    seen: set[str] = set()
    for name in names:
        cleaned, season = clean_title(name)
        variants = []
        if cleaned:
            variants.append(cleaned)
            if season and season > 1:
                variants.append(f"{cleaned} {season}")
                variants.append(f"{cleaned} Season {season}")
                roman = _ROMAN_BY_NUMBER.get(season)
                if roman:
                    variants.append(f"{cleaned} {roman}")
        for variant in variants:
            key = normalize_title(variant)
            if key and key not in seen:
                seen.add(key)
                out.append(variant)
    return out
