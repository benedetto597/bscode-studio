"""Per-platform metadata builders."""

from bscode_studio.metadata.build import (
    DISCLOSURE,
    YouTubeMeta,
    build_caption,
    build_youtube,
    validate_field,
)
from bscode_studio.metadata.limits import LIMITS

__all__ = [
    "DISCLOSURE",
    "LIMITS",
    "YouTubeMeta",
    "build_caption",
    "build_youtube",
    "validate_field",
]
