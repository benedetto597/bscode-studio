"""Try authors in order, feeding the previous error back before moving on."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from bscode_studio.authoring.base import (
    Author,
    AuthorError,
    StoryboardRejected,
    error_text,
    retry_text,
)
from bscode_studio.ideas.models import Idea
from bscode_studio.lyrics.code import LyricsCode
from bscode_studio.storyboard.schema import Beat, Storyboard
from bscode_studio.terminal_art.brief import ArtBrief
from bscode_studio.visuals.brief import VisualPlan

log = logging.getLogger(__name__)
REPAIR_EXTRA_ATTEMPTS = 1  # beat limits hide the storyboard-wide rules until beats are valid


class ChainAuthor:
    name = "chain"

    def __init__(self, authors: list[Author], attempts: int = 2) -> None:
        self.authors = authors
        self.attempts = attempts
        self.last_used: str = ""

    def _run(
        self, call: Callable[[Author, str | None], Any], need: str = "write_storyboard"
    ) -> Any:
        failures: list[str] = []
        for author in self.authors:
            if not callable(getattr(author, need, None)):
                continue
            error: str | None = None
            reason: str | None = None
            limit = self.attempts
            attempt = 0
            while attempt < limit:
                attempt += 1
                try:
                    result = call(author, error)
                except (AuthorError, ValidationError, ValueError, json.JSONDecodeError) as exc:
                    rejected = isinstance(exc, StoryboardRejected)
                    reason = str(exc) if rejected else error_text(exc)
                    error = retry_text(exc)
                    log.warning(
                        "%s attempt %d failed: %s",
                        author.name,
                        attempt,
                        " ".join(reason.split())[:500],
                    )
                    limit = self.attempts + (REPAIR_EXTRA_ATTEMPTS if rejected else 0)
                    continue
                self.last_used = author.name
                return result
            failures.append(f"{author.name}: {reason}")
        summary = "; ".join(f[:500] for f in failures) or "no authors configured"
        raise AuthorError(f"all authors failed: {summary}")

    def write_storyboard(
        self, idea: Idea, note: str | None = None, error: str | None = None
    ) -> Storyboard:
        def call(author: Author, err: str | None) -> Storyboard:
            return author.write_storyboard(idea, note=note, error=err or error)

        return self._run(call)

    def write_custom_scene(self, beat: Beat, error: str | None = None) -> str:
        def call(author: Author, err: str | None) -> str:
            code = author.write_custom_scene(beat, error=err or error)
            if not isinstance(code, str) or not code.strip():
                raise AuthorError(f"{author.name} returned empty scene code")
            return code

        return self._run(call)

    def write_lyrics_code(
        self,
        artist: str,
        title: str,
        lines: list[str],
        languages: tuple[str, ...],
        error: str | None = None,
        check: Callable[[LyricsCode], None] | None = None,
    ) -> LyricsCode:
        def call(author: Any, err: str | None) -> LyricsCode:
            code = author.write_lyrics_code(artist, title, lines, languages, error=err or error)
            if check is not None:
                check(code)  # ValueError -> fed back to the author on the next attempt
            return code

        return self._run(call, need="write_lyrics_code")

    def describe_reference(
        self, image: bytes, hint: str = "", error: str | None = None
    ) -> ArtBrief:
        def call(author: Any, err: str | None) -> ArtBrief:
            return author.describe_reference(image, hint, error=err or error)

        return self._run(call, need="describe_reference")

    def describe_visuals(
        self, sb: Storyboard, beats: list[Beat], error: str | None = None
    ) -> VisualPlan:
        def call(author: Any, err: str | None) -> VisualPlan:
            return author.describe_visuals(sb, beats, error=err or error)

        return self._run(call, need="describe_visuals")
