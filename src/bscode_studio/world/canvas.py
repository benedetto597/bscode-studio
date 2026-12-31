"""The two ways Claude draws a whole video as data: the 3D world and the flat mural. Everything
that writes, checks, stores or shows one of them asks here what is different."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from bscode_studio.flat.kit import check_mural, tidy_mural
from bscode_studio.flat.schema import Mural, mural_json_schema
from bscode_studio.visuals.direct import THREE_D, TWO_D
from bscode_studio.world.kit import check_world, tidy
from bscode_studio.world.schema import Scenery, World, world_json_schema


@dataclass(frozen=True)
class Canvas:
    look: str  # of a scene drawn here, as in `visuals.direct`
    model: type[Scenery]
    file: str  # in the media folder of the draft
    template: str  # of the prompt that asks for it
    format: str  # heading of that template where the format starts; the review repeats it
    noun: str  # for the prompts
    name: str  # Spanish, for what Edgar reads
    schema: Callable[[], dict[str, Any]]
    check: Callable[[Any, Any], list[str]]
    tidy: Callable[[Any], Any]


SPACE = Canvas(
    look=THREE_D,
    model=World,
    file="world.json",
    template="world.md",
    format="## The table",
    noun="one miniature 3D world",
    name="La maqueta",
    schema=world_json_schema,
    check=check_world,
    tidy=tidy,
)
PAPER = Canvas(
    look=TWO_D,
    model=Mural,
    file="mural.json",
    template="mural.md",
    format="## The mural",
    noun="one flat illustration",
    name="La ilustración",
    schema=mural_json_schema,
    check=check_mural,
    tidy=tidy_mural,
)
CANVASES = {c.look: c for c in (SPACE, PAPER)}


def canvas_of(scenery: Scenery) -> Canvas:
    return PAPER if isinstance(scenery, Mural) else SPACE
