"""Deterministic author for tests and offline runs."""

from __future__ import annotations

import json
from importlib import resources

from bscode_studio.authoring.base import parse_storyboard
from bscode_studio.ideas.models import Idea
from bscode_studio.lyrics.code import CodeLine, LyricsCode
from bscode_studio.storyboard.schema import Beat, Storyboard
from bscode_studio.terminal_art.brief import ArtBrief, fallback_brief

MINIMAL_SCENE = (
    '<div class="card" style="padding: 24px; animation: rise 0.5s ease 0.1s both">'
    "<p>Escena</p></div>"
)


class FakeAuthor:
    name = "fake"

    def write_storyboard(
        self, idea: Idea, note: str | None = None, error: str | None = None
    ) -> Storyboard:
        text = (
            resources.files("bscode_studio.authoring")
            .joinpath("fake_storyboard.json")
            .read_text(encoding="utf-8")
        )
        return parse_storyboard(json.loads(text))

    def write_custom_scene(self, beat: Beat, error: str | None = None) -> str:
        return MINIMAL_SCENE

    def write_lyrics_code(
        self,
        artist: str,
        title: str,
        lines: list[str],
        languages: tuple[str, ...],
        error: str | None = None,
    ) -> LyricsCode:
        language = languages[0]
        comment = "--" if language == "sql" else ("#" if language == "python" else "//")
        ext = {"sql": "sql", "python": "py", "javascript": "js"}[language]
        return LyricsCode(
            language=language,
            filename=f"fake_song.{ext}",
            lines=[
                CodeLine(lyric=i, code=f"{comment} {text}"[:34]) for i, text in enumerate(lines)
            ],
        )

    def describe_reference(
        self, image: bytes, hint: str = "", error: str | None = None
    ) -> ArtBrief:
        return fallback_brief(hint)
