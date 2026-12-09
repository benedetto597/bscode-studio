"""Synced lyrics from LRCLIB (free, no key) or a local .lrc file."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import httpx

LRCLIB = "https://lrclib.net/api"
USER_AGENT = "bscode-studio (https://github.com/benedetto597)"
_TAG_RE = re.compile(r"\[(\d{1,2}):(\d{2})(?:[.:](\d{1,3}))?\]")


def clean_text(text: str) -> str:
    """Drop invisible format characters (LRCLIB names sometimes carry U+200F) and trim."""
    return " ".join("".join(ch for ch in text if unicodedata.category(ch) != "Cf").split())


class LyricsError(Exception):
    """Lyrics could not be found or parsed."""


@dataclass(frozen=True)
class LyricLine:
    t: float  # seconds from the start of the song
    text: str


@dataclass
class Track:
    artist: str
    title: str
    lines: list[LyricLine] = field(default_factory=list)
    duration: float | None = None


def parse_lrc(text: str) -> list[LyricLine]:
    """Parse ``[mm:ss.xx] line`` LRC text; a line with several tags repeats; blanks skipped."""
    out: list[LyricLine] = []
    for raw in text.splitlines():
        tags = list(_TAG_RE.finditer(raw))
        if not tags:
            continue
        lyric = clean_text(raw[tags[-1].end() :])
        if not lyric:
            continue
        for m in tags:
            frac = m.group(3) or "0"
            seconds = int(m.group(1)) * 60 + int(m.group(2)) + int(frac) / (10 ** len(frac))
            out.append(LyricLine(round(seconds, 3), lyric))
    out.sort(key=lambda line: line.t)
    if not out:
        raise LyricsError("no timed lines in the lyrics")
    return out


def _track(item: dict) -> Track | None:
    synced = item.get("syncedLyrics")
    if not synced:
        return None
    return Track(
        artist=clean_text(str(item.get("artistName") or "")),
        title=clean_text(str(item.get("trackName") or "")),
        lines=parse_lrc(synced),
        duration=item.get("duration"),
    )


def fetch_synced(artist: str, title: str, client: httpx.Client | None = None) -> Track:
    """Exact match first, then the first search hit that has synced lyrics."""
    own = client is None
    client = client or httpx.Client(timeout=20, headers={"User-Agent": USER_AGENT})
    try:
        resp = client.get(f"{LRCLIB}/get", params={"artist_name": artist, "track_name": title})
        if resp.status_code == 200:
            track = _track(resp.json())
            if track:
                return track
        resp = client.get(f"{LRCLIB}/search", params={"q": f"{artist} {title}".strip()})
        resp.raise_for_status()
        for item in resp.json():
            track = _track(item)
            if track:
                return track
    except httpx.HTTPError as exc:
        raise LyricsError(f"lrclib request failed: {exc}") from exc
    finally:
        if own:
            client.close()
    raise LyricsError(f"no synced lyrics found for {artist} - {title}")


def load_lrc_file(path: Path, artist: str, title: str) -> Track:
    return Track(artist=artist, title=title, lines=parse_lrc(path.read_text(encoding="utf-8")))
