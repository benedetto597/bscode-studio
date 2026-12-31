"""What the studio learned about the styles, for whoever chooses one."""

from __future__ import annotations

from collections.abc import Sequence

from bscode_studio.learning.plan import style_hints
from bscode_studio.pipeline.services import Services


def hints_for(svc: Services, styles: Sequence[str]) -> str:
    """What was learned about ``styles``; nothing when there is nothing to choose."""
    if len(styles) < 2:
        return ""
    return style_hints(svc.session_factory, svc.settings, svc.clock(), styles)
