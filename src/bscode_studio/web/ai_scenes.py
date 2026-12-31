"""View model for the AI scenes card on the draft page."""

from __future__ import annotations

from dataclasses import dataclass

from bscode_studio.db.models import Draft
from bscode_studio.pipeline.services import Services
from bscode_studio.pipeline.visual_edits import (
    CLIP_TYPES,
    IMAGE_TYPES,
    editable_beats,
    visual_blocker,
)
from bscode_studio.pipeline.visuals import engines_of, visual_notes
from bscode_studio.pipeline.worlds import is_world
from bscode_studio.storyboard.schema import Storyboard
from bscode_studio.visuals.plan import limits, load_plan
from bscode_studio.visuals.spec import BACKDROP_KINDS, Engine
from bscode_studio.visuals.store import Visual, image_path, load_visuals

ENGINE_LABELS = {
    "claude": "Claude",
    "gemini": "Gemini",
    "huggingface": "Hugging Face",
    "gemini+huggingface": "Gemini + Hugging Face",
    "upload": "Tu archivo",
}
UPLOAD_ACCEPT = ",".join(sorted(IMAGE_TYPES | CLIP_TYPES))
_BOTH_ENGINES = frozenset({Engine.gemini, Engine.huggingface})


def ai_plan_ctx(svc: Services) -> dict:
    """Current Google AI plan and Gemini piece limit for the Estado card."""
    plan = load_plan(svc.settings.data_dir)
    _, gemini_limit = limits(plan, _BOTH_ENGINES)
    return {"ai_plan": plan.value, "ai_gemini_limit": gemini_limit}


@dataclass(frozen=True)
class AiScene:
    beat_id: str
    label: str
    has_image: bool
    img_url: str
    engine_label: str
    kind_label: str
    note: str
    can_upload: bool = True


def _kind_label(visual: Visual | None) -> str:
    if visual is None:
        return ""
    if visual.engine == Engine.claude:
        return "maqueta 3D"
    return "clip" if visual.frames > 0 else "imagen"


def ai_scenes_ctx(svc: Services, draft: Draft, sb: Storyboard | None, busy: bool) -> dict:
    """Context for ``partials/visuals.html``; disabled for ordinary drafts or missing scripts."""
    engines = engines_of(svc, draft.id)
    if sb is None or not engines:
        return {"ai_enabled": False}
    mdir = svc.media_dir(draft.id)
    visuals = load_visuals(mdir)
    notes = visual_notes(svc, draft.id)
    scenes: list[AiScene] = []
    for beat in editable_beats(svc, draft.id, sb):
        visual = visuals.get(beat.id)
        img_url = ""
        if visual is not None:
            path = image_path(mdir, beat.id)
            if path.is_file():
                img_url = f"/drafts/{draft.id}/visuals/{beat.id}?v={path.stat().st_mtime_ns}"
        has_image = bool(img_url)
        note = notes.get(beat.id) or (visual.note if visual is not None else "")
        scenes.append(
            AiScene(
                beat_id=beat.id,
                label=beat.on_screen_text or beat.kind,
                has_image=has_image,
                img_url=img_url,
                engine_label=ENGINE_LABELS.get(visual.engine, visual.engine) if visual else "",
                kind_label=_kind_label(visual),
                note=note,
                can_upload=beat.kind in BACKDROP_KINDS,
            )
        )
    return {
        "ai_enabled": True,
        "ai_world": is_world(svc, draft.id, engines),
        "ai_scenes": scenes,
        "ai_blocker": visual_blocker(svc, draft.id),
        "ai_busy": busy,
        "ai_upload_accept": UPLOAD_ACCEPT,
    }
