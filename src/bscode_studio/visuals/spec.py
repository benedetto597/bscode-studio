"""What every part of the visuals package shares."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

# Scene kinds with little text: the only ones that stay readable over a picture.
BACKDROP_KINDS = ("title_card", "keyword", "stat")


class Engine(StrEnum):
    gemini = "gemini"
    huggingface = "huggingface"


class VisualError(Exception):
    """A picture or clip could not be made. The message is Spanish and safe for the panel."""


class QuotaExhausted(VisualError):
    """The free quota of an engine is used up for now."""


@dataclass(frozen=True)
class VisualBrief:
    """What to draw behind one scene, in English: the subject and how it moves."""

    beat_id: str
    subject: str
    motion: str
