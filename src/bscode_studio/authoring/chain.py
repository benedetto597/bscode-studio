"""Try authors in order, feeding the previous error back before moving on."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Sequence
from typing import Any

from pydantic import ValidationError

from bscode_studio.authoring.base import (
    AnswerRejected,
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
from bscode_studio.visuals.brief import PictureReview, VisualPlan
from bscode_studio.visuals.direct import Direction
from bscode_studio.world.canvas import SPACE, Canvas
from bscode_studio.world.schema import Scenery

log = logging.getLogger(__name__)
REPAIR_EXTRA_ATTEMPTS = 1  # beat limits hide the storyboard-wide rules until beats are valid


class ChainAuthor:
    name = "chain"

    def __init__(
        self,
        authors: list[Author],
        attempts: int = 2,
        taste: Callable[[Storyboard], list[str]] | None = None,
    ) -> None:
        """``taste`` lists what is dull in a valid storyboard: it goes back once to be improved,
        and it is used as it was if nothing better comes."""
        self.authors = authors
        self.attempts = attempts
        self.taste = taste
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
                    rejected = isinstance(exc, AnswerRejected)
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
        spare: tuple[str, Storyboard] | None = None  # valid but dull, and who wrote it

        def call(author: Author, err: str | None) -> Storyboard:
            nonlocal spare
            if spare and author.name != spare[0]:
                return spare[1]  # another author is for failures, not for taste
            sb = author.write_storyboard(idea, note=note, error=err or error)
            dull = self.taste(sb) if self.taste and spare is None else []
            if dull:
                spare = (author.name, sb)
                raise StoryboardRejected("; ".join(dull), sb.model_dump(mode="json"))
            return sb

        try:
            result = self._run(call)
        except AuthorError:
            if spare is None:
                raise
            result = spare[1]
        if spare and result is spare[1]:
            self.last_used = spare[0]
        return result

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
        self,
        sb: Storyboard,
        beats: list[Beat],
        error: str | None = None,
        styles: Sequence[str] = ("objeto_3d",),
        moves: Sequence[str] = ("accion",),
        hints: str = "",
    ) -> VisualPlan:
        def call(author: Any, err: str | None) -> VisualPlan:
            return author.describe_visuals(
                sb, beats, error=err or error, styles=styles, moves=moves, hints=hints
            )

        return self._run(call, need="describe_visuals")

    def choose_look(
        self,
        sb: Storyboard,
        beats: list[Beat],
        styles: Sequence[str],
        looks: Sequence[str],
        hints: str = "",
    ) -> Direction:
        def call(author: Any, err: str | None) -> Direction:
            return author.choose_look(sb, beats, styles, looks, error=err, hints=hints)

        return self._run(call, need="choose_look")

    def review_picture(
        self,
        image: bytes,
        subject: str,
        motion: str,
        narration: str,
        clip: bool,
        look: str = "objeto_3d",
        move: str = "accion",
    ) -> PictureReview:
        def call(author: Any, _: str | None) -> PictureReview:
            return author.review_picture(image, subject, motion, narration, clip, look, move)

        return self._run(call, need="review_picture")

    def write_world(
        self,
        sb: Storyboard,
        beats: list[Beat],
        check: Callable[[Scenery], list[str]],
        error: str | None = None,
        canvas: Canvas = SPACE,
    ) -> Scenery:
        def call(author: Any, err: str | None) -> Scenery:
            return author.write_world(sb, beats, check, error=err or error, canvas=canvas)

        return self._run(call, need="write_world")

    def review_world(
        self,
        sb: Storyboard,
        beats: list[Beat],
        world: Scenery,
        sheet: bytes,
        check: Callable[[Scenery], list[str]],
        problems: list[str],
        request: str | None = None,
    ) -> Scenery | None:
        def call(author: Any, err: str | None) -> Scenery | None:
            return author.review_world(
                sb, beats, world, sheet, check, problems, request=request, error=err
            )

        return self._run(call, need="review_world")

    def answer[T](
        self,
        ask: Callable[[str | None], str],
        schema: dict[str, Any],
        images: Sequence[bytes],
        parse: Callable[[Any], T],
    ) -> T:
        """Ask an author with ``answer`` support, feeding parse errors back on retry."""

        def call(author: Any, err: str | None) -> T:
            return parse(author.answer(ask(err), schema, images))

        return self._run(call, need="answer")
