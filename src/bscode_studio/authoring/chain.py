"""Try authors in order, feeding the previous error back before moving on."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from bscode_studio.authoring.base import Author, AuthorError, error_text
from bscode_studio.ideas.models import Idea
from bscode_studio.storyboard.schema import Beat, Storyboard


class ChainAuthor:
    name = "chain"

    def __init__(self, authors: list[Author], attempts: int = 2) -> None:
        self.authors = authors
        self.attempts = attempts
        self.last_used: str = ""

    def _run(self, call: Callable[[Author, str | None], Any]) -> Any:
        failures: list[str] = []
        for author in self.authors:
            error: str | None = None
            for _ in range(self.attempts):
                try:
                    result = call(author, error)
                except (AuthorError, ValidationError, json.JSONDecodeError) as exc:
                    error = error_text(exc)
                    continue
                self.last_used = author.name
                return result
            failures.append(f"{author.name}: {error}")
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
