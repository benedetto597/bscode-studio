"""Idea value object shared by the radar and manual sources."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal

from bscode_studio.storyboard.patterns import pattern_key


@dataclass(frozen=True)
class Idea:
    id: str
    created_at: str
    platform: str
    content_line: str
    language: str | None
    title_hint: str | None
    keywords: list[str]
    evidence: list[Any]
    score: float
    status: str
    source: Literal["radar", "manual"]
    guidance: str = ""  # hints for the script author, learned from published Shorts
    seen_art: tuple[str, ...] = ()  # drawings used a lot in the last videos
    seen_patterns: tuple[str, ...] = ()  # ways of telling the last ones, newest first

    @property
    def pattern(self) -> str | None:
        """The way of telling it that Edgar asked for."""
        asked = (
            e.get("value")
            for e in self.evidence
            if isinstance(e, dict) and e.get("type") == "pattern"
        )
        return pattern_key(next(asked, None))


def parse_json_list(raw: str | None) -> list[Any]:
    """Parse a JSON array column; anything malformed or non-array becomes `[]`."""
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []
