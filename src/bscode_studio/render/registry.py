"""Built-in scene kinds by name (``custom`` is handled by the render engine)."""

from __future__ import annotations

from collections.abc import Callable

from manim import Scene

from bscode_studio.brand import Brand
from bscode_studio.render.kinds import array_steps, code_reveal, concept_flow, cta, title_card
from bscode_studio.render.kinds._common import Params

# A builder animates one beat and consumes exactly ``duration`` seconds of frames,
# leaving its final frame on screen. Params may be the typed model or a plain dict.
KindBuilder = Callable[[Scene, Params, float, Brand], None]

KINDS: dict[str, KindBuilder] = {
    "title_card": title_card.build,
    "concept_flow": concept_flow.build,
    "code_reveal": code_reveal.build,
    "array_steps": array_steps.build,
    "cta": cta.build,
}
