"""Beat kinds group A: title_card, keyword, concept_flow, cta.

Each kind is a template under ``templates/kinds/`` plus a ``plan`` function; styles go in
``static/kinds/kinds_a.css``. Register every kind in ``KINDS``.
"""

from __future__ import annotations

from bscode_studio.render.html.kind_spec import KindSpec

KINDS: dict[str, KindSpec] = {}
