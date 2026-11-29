"""Platform limits, counted in code points (Python len, like the panel JS counter)."""

from __future__ import annotations

from bscode_studio.domain.enums import Platform

_CAPTION = {"caption": 2200, "hashtags_min": 3, "hashtags_max": 5, "hashtags_hard_max": 30}

LIMITS: dict[Platform, dict[str, int]] = {
    Platform.youtube: {
        "title": 100,
        "description": 5000,
        "tags": 500,
        "hashtags_min": 3,
        "hashtags_max": 5,
    },
    Platform.instagram: dict(_CAPTION),
    Platform.facebook: dict(_CAPTION),
    Platform.tiktok: dict(_CAPTION),
}
