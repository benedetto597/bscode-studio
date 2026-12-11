from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx

from bscode_studio.ideas.models import Idea
from bscode_studio.lyrics import suggest

NOW = datetime(2026, 12, 11, tzinfo=UTC)
SYNCED = "[00:01.00] hola"


def _idea(id_, title, kws, score=50.0, line="lyrics", language="es") -> Idea:
    return Idea(
        id=id_,
        created_at="2026-12-10T00:00:00Z",
        platform="youtube",
        content_line=line,
        language=language,
        title_hint=title,
        keywords=kws,
        evidence=[],
        score=score,
        status="new",
        source="radar",
    )


def _hit(artist, track, synced=SYNCED):
    return {"artistName": artist, "trackName": track, "syncedLyrics": synced}


class FakeSearch:
    def __init__(self, table: dict[str, list[dict]]):
        self.table, self.calls = table, []

    def __call__(self, q: str) -> list[dict]:
        self.calls.append(q)
        return self.table.get(q, [])


def test_queries_drop_noise_and_template_suffix():
    idea = _idea(
        "a",
        "47 x kevin · la letra escrita como código",
        ["47", "x", "dame hombro letra", "bulin 47 dame hombro"],
    )
    assert suggest.queries(idea) == ["bulin 47 dame hombro", "dame hombro", "47 kevin"]
    code = _idea("b", "jungkook codekunst lyrics, but the lyrics are code", [])
    assert suggest.queries(code) == ["jungkook codekunst"]


def test_only_songs_with_synced_lyrics_are_suggested(tmp_path):
    search = FakeSearch(
        {
            "bulin 47 dame hombro": [_hit("Bulin 47", "Dame Hombro ", synced=None)],
            "dame hombro": [_hit("Bulin 47", "Dame Hombro")],
            "nadie": [_hit("X", "Y", synced="")],
        }
    )
    ideas = [
        _idea("a", "", ["bulin 47 dame hombro", "dame hombro"], score=90),
        _idea("b", "nadie", [], score=80),
        _idea("c", "otra cosa", [], score=70, line="educacion"),
    ]
    cache = suggest.SuggestionCache(tmp_path / "s.json")
    out = suggest.suggest(ideas, cache, search, NOW, set())
    assert [(s.idea_id, s.artist, s.title) for s in out] == [("a", "Bulin 47", "Dame Hombro")]
    # Hits and misses are cached: a second call does no lookup.
    search.calls.clear()
    again = suggest.suggest(ideas, suggest.SuggestionCache(tmp_path / "s.json"), search, NOW, set())
    assert again == out and search.calls == []
    # Expired entries are looked up again.
    later = NOW + suggest.CACHE_TTL + timedelta(minutes=1)
    suggest.suggest(ideas, suggest.SuggestionCache(tmp_path / "s.json"), search, later, set())
    assert search.calls


def test_dedupe_taken_language_and_errors_not_cached(tmp_path):
    def boom(q):
        raise httpx.ConnectError("down")

    ideas = [
        _idea("a", "tema uno", [], score=90, language="en"),
        _idea("b", "tema uno otra vez", [], score=80),
        _idea("c", "tema viejo", [], score=70),
    ]
    search = FakeSearch(
        {
            "tema uno": [_hit("Art", "One")],
            "tema uno otra vez": [_hit("art", "one")],
            "tema viejo": [_hit("Old", "Taken")],
        }
    )
    cache = suggest.SuggestionCache(tmp_path / "s.json")
    out = suggest.suggest(ideas, cache, search, NOW, {("old", "taken")})
    assert [(s.idea_id, s.language) for s in out] == [("a", "en")]

    fresh = suggest.SuggestionCache(tmp_path / "t.json")
    assert suggest.suggest(ideas[:1], fresh, boom, NOW, set()) == []
    assert fresh.get("a", NOW) is None
