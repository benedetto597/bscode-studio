"""Ask Claude which strokes move in an edited reel's photos and run the second-look check."""

from __future__ import annotations

import io
import logging
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps
from sqlalchemy import update

from bscode_studio.art.ask import ask_claude
from bscode_studio.art.cuts import Cut
from bscode_studio.art.framing import Area
from bscode_studio.art.intake import ArtError, open_photo, original_path
from bscode_studio.art.life import (
    check_prompt,
    check_schema,
    life_prompt,
    life_schema,
    parse_check,
    parse_life,
    to_dict,
)
from bscode_studio.art.look import crop_area, work_ruler
from bscode_studio.art.motion import Life, Motion
from bscode_studio.authoring.base import AuthorError
from bscode_studio.db.models import ArtAsset, ArtPost, ArtPostItem
from bscode_studio.domain.enums import ArtState
from bscode_studio.pipeline.services import Services

log = logging.getLogger(__name__)

_MAX_PHOTOS = 3
_AREA_PAD = 0.03
_FULL_AREA = Area(0.0, 0.0, 1.0, 1.0)
_MOTION_SIDE = 1600
_CHECK_SIDE = 1100
_CHECK_BAND_H = 36
_CHECK_QUALITY = 90
_CHECK_MOMENTS = (("FRAME A", 2.0), ("FRAME B", 2.8), ("FRAME C", 3.6))
_BG_RGB = (18, 18, 22)
_TEXT_RGB = (240, 240, 245)


def _seen_area(asset_id: str, cuts: Sequence[Cut]) -> Area:
    """Return the padded work area from the photo's first cut with a scene, or the whole photo."""
    for cut in cuts:
        if cut.asset_id == asset_id and cut.framing is not None and cut.framing.scene is not None:
            work = cut.framing.scene.work
            return Area(
                max(0.0, work.left - _AREA_PAD),
                max(0.0, work.top - _AREA_PAD),
                min(1.0, work.right + _AREA_PAD),
                min(1.0, work.bottom + _AREA_PAD),
            )
    return _FULL_AREA


def _labeled_frame(image: Image.Image, label: str, font: Any) -> bytes:
    """Resize ``image`` to 1100 px long side with a top label band, encoded as JPEG quality 90."""
    fitted = ImageOps.contain(image, (_CHECK_SIDE, _CHECK_SIDE), method=Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (fitted.width, fitted.height + _CHECK_BAND_H), _BG_RGB)
    canvas.paste(fitted, (0, _CHECK_BAND_H))
    ImageDraw.Draw(canvas).text(
        (fitted.width / 2, _CHECK_BAND_H / 2),
        label,
        fill=_TEXT_RGB,
        font=font,
        anchor="mm",
    )
    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=_CHECK_QUALITY)
    return buf.getvalue()


def _check_images(photo: Image.Image, motion: Motion, area: Area) -> list[bytes]:
    """Render ORIGINAL plus FRAME A, B, C of ``area`` for Claude's second look."""
    assert motion.box is not None
    font = ImageFont.load_default(size=22)
    images = [_labeled_frame(crop_area(photo, area), "ORIGINAL", font)]
    bx0, by0 = motion.box[0], motion.box[1]
    for label, second in _CHECK_MOMENTS:
        moved = photo.copy()
        moved.paste(motion.patch(second), (bx0, by0))
        images.append(_labeled_frame(crop_area(moved, area), label, font))
    return images


def _ask_photo(svc: Services, path: Path, area: Area) -> tuple[dict[str, Any] | None, bool]:
    """Ask Claude for marks and a second look on one photo; returns ``(data, marks_failed)``."""
    try:
        ruler = work_ruler(path, area)
    except (ArtError, OSError) as exc:
        log.warning("skipping unreadable photo %s: %s", path.name, exc)
        return None, False

    try:
        life = ask_claude(
            svc,
            "life marks",
            life_prompt,
            life_schema(),
            [ruler],
            lambda raw: parse_life(raw, area),
        )
    except AuthorError as exc:
        log.warning("life marks failed for %s: %s", path.name, exc)
        return None, True

    if not life.strokes:
        return to_dict(Life(())), False

    try:
        photo = open_photo(path)
    except (ArtError, OSError) as exc:
        log.warning("skipping unreadable photo %s: %s", path.name, exc)
        return None, False

    photo.thumbnail((_MOTION_SIDE, _MOTION_SIDE), Image.Resampling.LANCZOS)
    motion = Motion(photo, life)
    if not motion.moving:
        return to_dict(Life(())), False

    frames = _check_images(photo, motion, area)
    try:
        checked = ask_claude(
            svc,
            "life check",
            lambda error: check_prompt(life, motion.moving, error),
            check_schema(motion.moving),
            frames,
            lambda raw: parse_check(raw, life, motion.moving),
        )
    except AuthorError as exc:
        log.warning("life check failed for %s: %s", path.name, exc)
        checked = Life(tuple(life.strokes[idx] for idx in motion.moving), life.still)
    return to_dict(checked), False


def ensure_life(
    svc: Services,
    post_id: str,
    pieces: Sequence[tuple[ArtPostItem, ArtAsset]],
    cuts: Sequence[Cut],
) -> bool:
    """Ask Claude for missing stroke marks of an edited reel while it stays ``preparing``."""
    with svc.session_factory() as session:
        post = session.get(ArtPost, post_id)
        if post is None or post.state is not ArtState.preparing:
            return False
        raw_life = (post.edit or {}).get("life")

    if not isinstance(raw_life, dict) or not raw_life.get("on"):
        return True

    photo_assets = {asset.id: asset for _, asset in pieces if asset.kind == "photo"}
    seconds_by_photo: dict[str, float] = {}
    for cut in cuts:
        if cut.asset_id in photo_assets:
            seconds_by_photo[cut.asset_id] = seconds_by_photo.get(cut.asset_id, 0.0) + float(
                cut.seconds
            )
    top_photos = sorted(seconds_by_photo, key=seconds_by_photo.__getitem__, reverse=True)[
        :_MAX_PHOTOS
    ]
    existing = raw_life.get("photos") if isinstance(raw_life.get("photos"), dict) else {}
    to_ask = [aid for aid in top_photos if aid not in existing]
    if not to_ask:
        return True

    tasks = [(original_path(svc, photo_assets[aid]), _seen_area(aid, cuts)) for aid in to_ask]
    if len(tasks) == 1:
        results = [_ask_photo(svc, tasks[0][0], tasks[0][1])]
    else:
        with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
            results = list(pool.map(lambda item: _ask_photo(svc, item[0], item[1]), tasks))

    any_failed = any(failed for _, failed in results)
    with svc.session_factory() as session:
        post = session.get(ArtPost, post_id)
        if post is None or post.state is not ArtState.preparing:
            return False
        fresh_edit = dict(post.edit or {})
        fresh_life = dict(fresh_edit.get("life") or {})
        merged_photos = dict(fresh_life.get("photos") or {})
        for aid, (data, _failed) in zip(to_ask, results, strict=True):
            if data is not None:
                merged_photos[aid] = data

        has_strokes = any(
            isinstance(entry, dict) and bool(entry.get("strokes"))
            for entry in merged_photos.values()
        )
        if not has_strokes:
            new_life = {
                **fresh_life,
                "on": False,
                "unanswered": any_failed,
                "nothing": not any_failed,
                "photos": {},
            }
        else:
            new_life = {
                **fresh_life,
                "on": True,
                "unanswered": False,
                "nothing": False,
                "photos": merged_photos,
            }

        res = session.execute(
            update(ArtPost)
            .where(ArtPost.id == post_id, ArtPost.state == ArtState.preparing)
            .values(edit={**fresh_edit, "life": new_life}, updated_at=svc.clock())
        )
        if res.rowcount != 1:
            session.rollback()
            return False
        session.commit()
    return True
