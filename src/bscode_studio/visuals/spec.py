"""What every part of the visuals package shares."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

# Behind the whole scene: only the opening card, which has little text.
FULL_BACKDROP_KINDS = ("title_card",)
# Every scene kind that can carry a picture. In the others it is one more piece of the scene.
BACKDROP_KINDS = (*FULL_BACKDROP_KINDS, "keyword", "stat", "scene")


# Scenes a 3D world can carry alone, with their headline over it. The others (code, terminal,
# charts...) say something the world cannot, so they stay as they are.
WORLD_KINDS = (
    *BACKDROP_KINDS,
    "concept_flow",
    "compare",
    "list",
    "timeline",
    "versus",
    "anatomy",
    "cycle",
    "layers",
    "zoom",
)


class Engine(StrEnum):
    gemini = "gemini"
    huggingface = "huggingface"
    claude = "claude"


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
    style: str = "objeto_3d"  # keys of `recipes.PICTURES` and `recipes.CLIPS`
    move: str = "accion"
