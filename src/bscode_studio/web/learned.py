"""What was learned from published Shorts, for the panel pages. Never breaks a page."""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from bscode_studio.learning.store import Learned, load_learned
from bscode_studio.pipeline.services import Services
from bscode_studio.web.common import tz_of

log = logging.getLogger(__name__)


def read_learned(svc: Services, session: Session) -> Learned | None:
    """None when it cannot be read: the page is shown without it."""
    try:
        return load_learned(session, tz_of(svc), svc.clock())
    except Exception:
        log.exception("could not read what was learned")
        return None
