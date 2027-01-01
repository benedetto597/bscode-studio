"""Ask Claude one structured question with images and log what it cost."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from typing import Any

from bscode_studio.authoring.base import AuthorError
from bscode_studio.authoring.chain import ChainAuthor
from bscode_studio.visuals.meter import metered

log = logging.getLogger(__name__)


def ask_claude[T](
    svc: Any,
    what: str,
    ask: Callable[[str | None], str],
    schema: dict[str, Any],
    images: Sequence[bytes],
    parse: Callable[[Any], T],
) -> T:
    """Run one metered ``answer`` call through ``svc.author`` and log its duration and usage."""
    author = getattr(svc, "author", None)
    if not isinstance(author, ChainAuthor):
        raise AuthorError("Claude is not configured to answer this question")
    try:
        with metered() as cost:
            return author.answer(ask, schema, images, parse)
    finally:
        calls = "1 call" if cost.claude_calls == 1 else f"{cost.claude_calls} calls"
        log.info(
            "%s: %.0f s, %s, %d tokens in, %d out",
            what,
            cost.seconds,
            calls,
            cost.claude_in,
            cost.claude_out,
        )
