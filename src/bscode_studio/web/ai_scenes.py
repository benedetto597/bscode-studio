"""View model for the AI scenes card on the draft page."""

from __future__ import annotations

from dataclasses import dataclass

from bscode_studio.db.models import Draft
from bscode_studio.pipeline import worlds
from bscode_studio.pipeline.choice import Choice, choice_of
from bscode_studio.pipeline.cost import costs_of
from bscode_studio.pipeline.services import Services
from bscode_studio.pipeline.visual_edits import (
    CLIP_TYPES,
    IMAGE_TYPES,
    editable_beats,
    visual_blocker,
)
from bscode_studio.pipeline.visuals import visual_notes
from bscode_studio.storyboard.schema import Storyboard
from bscode_studio.visuals.direct import CATALOG, MIXED, THREE_D, TWO_D
from bscode_studio.visuals.plan import limits, load_plan
from bscode_studio.visuals.spec import BACKDROP_KINDS, Engine
from bscode_studio.visuals.store import Visual, image_path, load_visuals
from bscode_studio.visuals.styles import AUTO, name_of
from bscode_studio.web.ai_styles import choice_picker

ENGINE_LABELS = {
    "claude": "Claude",
    "gemini": "Gemini",
    "huggingface": "Hugging Face",
    "gemini+huggingface": "Gemini + Hugging Face",
    "upload": "Tu archivo",
}
LOOK_LABELS = {
    THREE_D: "3D",
    TWO_D: "2D",
    CATALOG: "Catálogo",
}
UPLOAD_ACCEPT = ",".join(sorted(IMAGE_TYPES | CLIP_TYPES))
_BOTH_ENGINES = frozenset({Engine.gemini, Engine.huggingface})


def ai_plan_ctx(svc: Services) -> dict:
    """Current Google AI plan and Gemini piece limit for the Estado card."""
    plan = load_plan(svc.settings.data_dir)
    _, gemini_limit = limits(plan, _BOTH_ENGINES)
    return {"ai_plan": plan.value, "ai_gemini_limit": gemini_limit}


@dataclass(frozen=True)
class LookOption:
    key: str
    label: str
    checked: bool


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
    looks: tuple[LookOption, ...] = ()


def _kind_label(visual: Visual | None) -> str:
    if visual is None:
        return ""
    if visual.engine == Engine.claude:
        return "ilustración 2D" if visual.style == TWO_D else "maqueta 3D"
    return "clip" if visual.frames > 0 else "imagen"


def _scene_look(visual: Visual | None) -> str:
    if visual is not None and visual.style == TWO_D:
        return TWO_D
    if visual is not None and visual.engine == Engine.claude:
        return THREE_D
    return CATALOG


def _style_part(choice: Choice, engine: Engine) -> str:
    key = choice.style(engine)
    if key == AUTO:
        return "Automático"
    name = name_of(key) or "Automático"
    return f"{name} (automático)" if choice.asked.get(engine, AUTO) == AUTO else name


def _style_line(choice: Choice, ai_world: bool) -> str:
    if ai_world:
        engines = [Engine.claude]
    elif Engine.gemini in choice.engines:
        engines = [Engine.gemini]
        if Engine.huggingface in choice.engines:
            engines.append(Engine.huggingface)
    else:
        engines = [Engine.huggingface]
    if all(choice.style(e) == AUTO for e in engines):
        return "Estilo: Automático"
    return "Estilo: " + " · ".join(_style_part(choice, e) for e in engines)


def _subtitle(ai_world: bool, claude_style: str) -> str:
    if not ai_world:
        return "fondos generados o subidos por ti"
    if claude_style == "maqueta_3d":
        return "una maqueta 3D hecha por Claude"
    return "escenas dibujadas por Claude"


def _join_es(parts: list[str]) -> str:
    if len(parts) <= 1:
        return parts[0] if parts else ""
    return ", ".join(parts[:-1]) + " y " + parts[-1]


def cost_line(costs: list[dict]) -> str:
    """Summarize all metered costs of a draft in one Spanish sentence."""
    if not costs:
        return ""
    parts: list[str] = []
    seconds = round(sum(float(c.get("seconds", 0)) for c in costs))
    if seconds > 0:
        mins, secs = divmod(seconds, 60)
        parts.append(f"{mins} min {secs} s" if mins else f"{secs} s")
    tokens = sum(int(c.get("claude_in", 0)) + int(c.get("claude_out", 0)) for c in costs)
    if 0 < tokens < 1000:
        parts.append("menos de mil tokens de Claude")
    elif tokens >= 1000:
        parts.append(f"{round(tokens / 1000)} mil tokens de Claude")
    gemini = sum(int(c.get("gemini_pictures", 0)) for c in costs)
    if gemini > 0:
        parts.append(f"{gemini} {'imagen' if gemini == 1 else 'imágenes'} de Gemini")
    hf_pics = sum(int(c.get("hf_pictures", 0)) for c in costs)
    if hf_pics > 0:
        parts.append(f"{hf_pics} {'imagen' if hf_pics == 1 else 'imágenes'} de Hugging Face")
    hf_clips = sum(int(c.get("hf_clips", 0)) for c in costs)
    if hf_clips > 0:
        parts.append(f"{hf_clips} {'clip' if hf_clips == 1 else 'clips'} de Hugging Face")
    if not parts:
        return ""
    changes = sum(1 for c in costs if c.get("what") != "draft")
    has_draft = any(c.get("what") == "draft" for c in costs)
    tail = (
        f", con {changes} {'cambio' if changes == 1 else 'cambios'}"
        if changes and has_draft
        else ""
    )
    return f"Costó {_join_es(parts)}{tail}."


def ai_scenes_ctx(svc: Services, draft: Draft, sb: Storyboard | None, busy: bool) -> dict:
    """Context for ``partials/visuals.html``; disabled for ordinary drafts or missing scripts."""
    choice = choice_of(svc, draft.id)
    if sb is None or not choice.engines:
        return {"ai_enabled": False}
    ai_world = worlds.is_world(svc, draft.id, choice.engines)
    claude_style = choice.style(Engine.claude)
    ai_mixed = ai_world and claude_style == MIXED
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
        current_look = _scene_look(visual)
        looks = (
            tuple(LookOption(k, LOOK_LABELS.get(k, k), k == current_look) for k in worlds.LOOKS)
            if ai_mixed
            else ()
        )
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
                looks=looks,
            )
        )
    return {
        "ai_enabled": True,
        "ai_world": ai_world,
        "ai_mixed": ai_mixed,
        "ai_subtitle": _subtitle(ai_world, claude_style),
        "ai_style_line": _style_line(choice, ai_world),
        "ai_style_picker": choice_picker(choice),
        "ai_scenes": scenes,
        "ai_blocker": visual_blocker(svc, draft.id),
        "ai_busy": busy,
        "ai_upload_accept": UPLOAD_ACCEPT,
        "ai_cost_line": cost_line(costs_of(svc, draft.id)),
    }
