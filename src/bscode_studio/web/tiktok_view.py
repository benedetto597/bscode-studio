"""TikTok Direct Post panel helpers: creator info (short cache) and the approve-form parsing.

TikTok's UX guidelines for Direct Post (needed for the API audit): show the creator who will
post, let them pick the privacy among the options TikTok returns (no default), choose
comments/duet/stitch (greyed out when the account disables them), disclose commercial content,
and read the consent sentence before posting.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

from bscode_studio.domain.enums import Platform
from bscode_studio.pipeline.services import Services
from bscode_studio.publish.base import PublishError
from bscode_studio.publish.tiktok import PRIVACY_LABELS, CreatorInfo, PostSettings

log = logging.getLogger(__name__)

CACHE_SECONDS = 30.0
_cache: dict[str, tuple[float, CreatorInfo]] = {}
_lock = threading.Lock()


@dataclass
class TikTokForm:
    creator: CreatorInfo | None
    error: str
    privacy: list[tuple[str, str]]  # (value, label) in TikTok's order
    too_long: bool


def direct_publisher(svc: Services):
    pub = svc.publishers.get(Platform.tiktok)
    return pub if getattr(pub, "direct", False) and hasattr(pub, "creator_info") else None


def creator_info(svc: Services, *, fresh: bool = False) -> CreatorInfo:
    pub = direct_publisher(svc)
    if pub is None:
        raise PublishError("TikTok Direct Post no está activo", retryable=False)
    now = time.monotonic()
    with _lock:
        hit = _cache.get("info")
        if hit and not fresh and now - hit[0] < CACHE_SECONDS:
            return hit[1]
    info = pub.creator_info()
    with _lock:
        _cache["info"] = (now, info)
    return info


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def form_for(svc: Services, video_seconds: float | None) -> TikTokForm:
    try:
        info = creator_info(svc)
    except PublishError as exc:
        return TikTokForm(None, str(exc), [], False)
    except Exception as exc:  # network: keep the page usable
        log.warning("tiktok creator_info failed: %s", type(exc).__name__)
        return TikTokForm(None, "No se pudo consultar tu cuenta de TikTok; recarga.", [], False)
    privacy = [(o, PRIVACY_LABELS.get(o, o)) for o in info.privacy_options]
    too_long = bool(
        video_seconds and info.max_duration_sec and video_seconds > info.max_duration_sec
    )
    error = ""
    if not privacy:
        error = "TikTok no permite publicar con esta cuenta ahora mismo; inténtalo más tarde."
    elif too_long:
        error = f"El video dura más de lo que TikTok permite ({info.max_duration_sec} s)."
    return TikTokForm(info, error, privacy, too_long)


def parse_settings(form: dict[str, str]) -> tuple[PostSettings, list[str]]:
    on = {k for k, v in form.items() if v in ("on", "true", "1")}
    disclose = "tt_disclose" in on
    settings = PostSettings(
        privacy_level=form.get("tt_privacy", "").strip(),
        allow_comment="tt_comment" in on,
        allow_duet="tt_duet" in on,
        allow_stitch="tt_stitch" in on,
        brand_organic=disclose and "tt_brand_organic" in on,
        brand_content=disclose and "tt_brand_content" in on,
    )
    errors: list[str] = []
    if disclose and not (settings.brand_organic or settings.brand_content):
        errors.append("Indica si es tu marca, contenido de marca o ambos.")
    return settings, errors


def check_against_creator(settings: PostSettings, info: CreatorInfo) -> tuple[PostSettings, list]:
    """Validate the choice and force off what the account disables."""
    errors = settings.validate(info)
    settings = PostSettings(
        privacy_level=settings.privacy_level,
        allow_comment=settings.allow_comment and not info.comment_disabled,
        allow_duet=settings.allow_duet and not info.duet_disabled,
        allow_stitch=settings.allow_stitch and not info.stitch_disabled,
        brand_organic=settings.brand_organic,
        brand_content=settings.brand_content,
    )
    return settings, errors
