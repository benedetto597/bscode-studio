"""Beat kinds group B: code_reveal, terminal, array_steps.

Each kind is a template under ``templates/kinds/`` plus a ``plan`` function; styles go in
``static/kinds/kinds_b.css``. Register every kind in ``KINDS``.
"""

from __future__ import annotations

from bscode_studio.render.html.kind_spec import KindSpec

KINDS: dict[str, KindSpec] = {}
