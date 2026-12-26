"""Change one AI picture of a finished draft: another one, Edgar's own, or none.

Each change re-renders the video from its saved inputs: the preview while the draft waits for
the voice, the final (same voice, same timings) afterwards."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from bscode_studio.db.models import Draft
from bscode_studio.pipeline.rerender import OPEN_STATES, rerender_draft, video_taken
from bscode_studio.pipeline.services import Services, load_storyboard
from bscode_studio.pipeline.visuals import engines_of, record_visual
from bscode_studio.storyboard.schema import Beat, Storyboard
from bscode_studio.visuals.brief import briefs_for, pick_beats
from bscode_studio.visuals.plan import limits, load_plan
from bscode_studio.visuals.spec import Engine, VisualError
from bscode_studio.visuals.store import (
    Visual,
    drop_files,
    frames_dir,
    ingest_clip,
    ingest_image,
    load_visuals,
    save_visuals,
)

IMAGE_TYPES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
CLIP_TYPES = frozenset({".mp4", ".mov", ".webm"})


def visual_blocker(svc: Services, draft_id: str) -> str | None:
    """Why the pictures of this draft cannot change now (Spanish), or None."""
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        state = draft.state if draft is not None else None
    if state is None or not engines_of(svc, draft_id):
        return "Este borrador no usa escenas con IA."
    if video_taken(svc, draft_id):
        return "El video ya se programó o se publicó: sus escenas no cambian."
    if state not in OPEN_STATES:
        return "El borrador no admite cambios en este momento."
    return None


def _open_scene(svc: Services, draft_id: str, beat_id: str) -> tuple[Storyboard, Beat]:
    blocker = visual_blocker(svc, draft_id)
    if blocker:
        raise VisualError(blocker)
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        assert draft is not None
        sb = load_storyboard(draft.storyboard_json)
    for beat in pick_beats(sb, len(sb.beats)):
        if beat.id == beat_id:
            return sb, beat
    raise VisualError("Esa escena no admite imagen.")


def _save(svc: Services, draft_id: str, beat_id: str, visual: Visual | None) -> None:
    mdir = svc.media_dir(draft_id)
    visuals = load_visuals(mdir)
    visuals.pop(beat_id, None)
    if visual is not None:
        visuals[beat_id] = visual
    save_visuals(mdir, visuals)
    if visual is None:
        drop_files(mdir, beat_id)
    record_visual(svc, draft_id, beat_id, None)
    rerender_draft(svc, draft_id)


def redo_visual(svc: Services, draft_id: str, beat_id: str) -> None:
    """Another picture for one scene, from a new description. On failure the old one stays."""
    sb, beat = _open_scene(svc, draft_id, beat_id)
    if svc.visual_maker is None:
        raise VisualError("Los motores de IA no están configurados.")
    mdir, engines = svc.media_dir(draft_id), engines_of(svc, draft_id)
    visuals = load_visuals(mdir)
    old = visuals.pop(beat_id, None)
    made = [v for v in visuals.values() if v.engine != "upload"]
    pieces, from_gemini = limits(load_plan(svc.settings.data_dir), engines)
    if len(made) >= pieces:
        raise VisualError(f"Tu plan permite {pieces} por borrador: quita una o sube la tuya.")
    drawn = sum(v.engine.startswith(Engine.gemini) for v in made)
    rejected = f"Edgar rejected this picture: '{old.subject}'. Propose a different metaphor."
    error = rejected if old is not None and old.subject else None
    (brief,) = briefs_for(svc.author, sb, [beat], error)
    visual = svc.visual_maker.make(brief, engines, mdir, allow_gemini=drawn < from_gemini)
    _save(svc, draft_id, beat_id, visual)


def replace_visual(svc: Services, draft_id: str, beat_id: str, upload: Path) -> None:
    """Edgar's own picture or clip, for example one made by hand in Flow."""
    _open_scene(svc, draft_id, beat_id)
    mdir, bg, suffix = svc.media_dir(draft_id), svc.brand.bg, Path(upload).suffix.lower()
    visual = Visual(beat_id, "upload")
    if suffix in CLIP_TYPES:
        visual = replace(visual, frames=ingest_clip(upload, mdir, beat_id, bg))
        ingest_image(frames_dir(mdir, beat_id) / "0001.jpg", mdir, beat_id, bg)
    elif suffix in IMAGE_TYPES:
        ingest_image(upload, mdir, beat_id, bg)
    else:
        raise VisualError("Sube una imagen PNG, JPG o WebP, o un video MP4, MOV o WebM.")
    _save(svc, draft_id, beat_id, visual)


def remove_visual(svc: Services, draft_id: str, beat_id: str) -> None:
    """Back to the usual animated scene."""
    _open_scene(svc, draft_id, beat_id)
    _save(svc, draft_id, beat_id, None)
