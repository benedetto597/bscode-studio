"""Lyrics suggestions from the radar: `content_line='lyrics'` ideas -> clean artist + song.

Radar ideas are keyword bags ("bulin 47 dame hombro", "jungkook codekunst lyrics, but the lyrics
are code"). Each one is searched on LRCLIB; the first hit WITH synced lyrics gives the clean
artist/title. Ideas without synced lyrics are dropped, so a suggestion never creates a draft that
fails. Lookups are cached on disk (hits and misses) to keep the panel fast and LRCLIB polite.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import httpx

from bscode_studio.ideas.models import Idea
from bscode_studio.lyrics.source import LRCLIB, USER_AGENT, clean_text

log = logging.getLogger(__name__)

LINE = "lyrics"
CACHE_TTL = timedelta(days=7)
MAX_SUGGESTIONS = 6
MAX_LOOKUPS = 5  # new LRCLIB lookups per panel request
_SUFFIX = re.compile(
    r"\s*(,\s*but the lyrics are code|[·•\-–]\s*la letra escrita como c[oó]digo)\s*$", re.I
)
_NOISE = frozenset(
    {
        "lyrics", "lyric", "letra", "letras", "song", "songs", "music", "musica", "música",
        "cancion", "canción", "canciones", "kpop", "ytshorts", "shorts", "official", "video",
        "audio", "x", "ft", "feat", "2024", "2025", "2026", "code", "codigo", "código",
    }
)  # fmt: skip

Search = Callable[[str], list[dict]]


@dataclass(frozen=True)
class Suggestion:
    idea_id: str
    artist: str
    title: str
    language: str
    score: float


def _lang(language: str | None) -> str:
    return "en" if (language or "").lower().startswith("en") else "es"


def _clean_words(text: str) -> str:
    words = [w for w in re.split(r"\s+", text.strip()) if w and w.lower() not in _NOISE]
    return " ".join(words)


def queries(idea: Idea) -> list[str]:
    """Most specific first: multi-word keywords (longest), then the stripped title hint."""
    out: list[str] = []
    phrases = sorted((k for k in idea.keywords if " " in k.strip()), key=len, reverse=True)
    title = _SUFFIX.sub("", idea.title_hint or "")
    for raw in [*phrases, title]:
        q = _clean_words(raw)
        if len(q) >= 3 and q.lower() not in (o.lower() for o in out):
            out.append(q)
    return out[:3]


def lrclib_search(client: httpx.Client) -> Search:
    def search(q: str) -> list[dict]:
        resp = client.get(f"{LRCLIB}/search", params={"q": q})
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, list) else []

    return search


def resolve(idea: Idea, search: Search) -> tuple[str, str] | None:
    """(artist, title) of the first LRCLIB hit with synced lyrics, or None."""
    for q in queries(idea):
        for item in search(q):
            if item.get("instrumental") or not item.get("syncedLyrics"):
                continue
            artist = clean_text(str(item.get("artistName") or ""))
            title = clean_text(str(item.get("trackName") or ""))
            if artist and title:
                return artist, title
    return None


class SuggestionCache:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.data: dict[str, dict] = {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.data = raw if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            self.data = {}

    def get(self, idea_id: str, now: datetime) -> dict | None:
        hit = self.data.get(idea_id)
        if not isinstance(hit, dict):
            return None
        try:
            at = datetime.fromisoformat(str(hit.get("at")))
        except ValueError:
            return None
        return hit if now - at < CACHE_TTL else None

    def put(self, idea_id: str, found: tuple[str, str] | None, now: datetime) -> None:
        artist, title = found or ("", "")
        self.data[idea_id] = {"artist": artist, "title": title, "at": now.isoformat()}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)


def suggest(
    ideas: list[Idea],
    cache: SuggestionCache,
    search: Search,
    now: datetime,
    taken: set[tuple[str, str]],
) -> list[Suggestion]:
    """Ranked by radar score; songs in ``taken`` (lower-cased artist, title) are skipped."""
    out: list[Suggestion] = []
    seen = set(taken)
    lookups = 0
    for idea in sorted(ideas, key=lambda i: i.score, reverse=True):
        if idea.content_line != LINE:
            continue
        hit = cache.get(idea.id, now)
        if hit is None:
            if lookups >= MAX_LOOKUPS:
                continue
            lookups += 1
            try:
                found = resolve(idea, search)
            except (httpx.HTTPError, ValueError) as exc:
                log.warning("lrclib suggestion lookup failed: %s", type(exc).__name__)
                continue  # not cached: retried next time
            cache.put(idea.id, found, now)
            hit = cache.get(idea.id, now)
        if not hit or not hit.get("artist"):
            continue  # no synced lyrics on LRCLIB: never suggested
        key = (hit["artist"].lower(), hit["title"].lower())
        if key in seen:
            continue
        seen.add(key)
        out.append(
            Suggestion(idea.id, hit["artist"], hit["title"], _lang(idea.language), idea.score)
        )
        if len(out) >= MAX_SUGGESTIONS:
            break
    if lookups:
        cache.save()
    return out


def default_client() -> httpx.Client:
    return httpx.Client(timeout=6, headers={"User-Agent": USER_AGENT})
