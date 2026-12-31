"""The scenes of a draft that Claude draws: a 3D world, a flat mural, or a mixed video."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from bscode_studio.pipeline.choice import choice_of, free_styles, settle
from bscode_studio.pipeline.services import Services
from bscode_studio.pipeline.style_hints import hints_for
from bscode_studio.storyboard.schema import Beat, Storyboard
from bscode_studio.visuals.direct import CATALOG, MIXED, THREE_D, TWO_D, direct
from bscode_studio.visuals.spec import Engine, VisualError
from bscode_studio.visuals.store import Visual, ingest_image, load_visuals, save_visuals
from bscode_studio.visuals.styles import AUTO
from bscode_studio.world.canvas import CANVASES, PAPER, SPACE, Canvas, canvas_of
from bscode_studio.world.make import Keep, world_beats
from bscode_studio.world.schema import Scenery
from bscode_studio.world.stills import WorldStills
from bscode_studio.world.store import load_world, save_world

NOT_READY = "El motor de maquetas no está configurado."
LOOKS = (THREE_D, TWO_D, CATALOG)  # of a scene in a mixed video
FLAT_STYLE = "ilustracion_2d"


def is_world(svc: Services, draft_id: str, engines: frozenset[Engine]) -> bool:
    """The video is Claude's. Not when Claude failed and another engine made the pictures."""
    others = {v.engine for v in load_visuals(svc.media_dir(draft_id)).values()}
    return Engine.claude in engines and others <= {Engine.claude.value, "upload"}


def _canvas_for_style(style: str) -> Canvas:
    return PAPER if style == FLAT_STYLE else SPACE


def _target_canvas(look: str, current: Visual | None, style: str) -> Canvas:
    if look in CANVASES:
        return CANVASES[look]
    if current is not None and current.style in CANVASES:
        return CANVASES[current.style]
    return _canvas_for_style(style)


def _uses(visual: Visual, canvas: Canvas) -> bool:
    return visual.engine == Engine.claude and CANVASES.get(visual.style, SPACE) is canvas


def _keeper(svc: Services, mdir: Path, covered: set[str] | None) -> Keep:
    """Store the scenery and one still per scene. ``covered``: None = every scene it drew."""

    def keep(world: Scenery, stills: WorldStills) -> None:
        look = canvas_of(world).look
        visuals = load_visuals(mdir)
        for beat_id, picture in stills.scenes.items():
            if covered is not None and beat_id not in covered:
                continue
            ingest_image(picture, mdir, beat_id, svc.brand.bg)
            names = ", ".join(next(s.look for s in world.shots if s.beat_id == beat_id))
            visuals[beat_id] = Visual(beat_id, Engine.claude.value, subject=names, style=look)
        save_world(mdir, world)
        save_visuals(mdir, visuals)

    return keep


def draw(svc: Services, draft_id: str, sb: Storyboard, mdir: Path) -> dict[str, str]:
    """Claude's scenes, in the style of the draft, inside ``mdir``. Returns failure reasons by
    beat id for any canvas that failed in a mixed video; raises :class:`VisualError` and leaves
    nothing there when nothing can be made."""
    beats = world_beats(sb)
    asked = choice_of(svc, draft_id).style(Engine.claude)
    if not beats:
        noun = _canvas_for_style(asked).name.removeprefix("La ")
        raise VisualError(f"Este guion no tiene escenas para una {noun}.")
    styles = free_styles(svc, draft_id, Engine.claude) if asked == AUTO else (asked,)
    style, looks = direct(svc.author, sb, beats, styles, LOOKS, hints_for(svc, styles))
    if asked == AUTO:
        settle(svc, draft_id, Engine.claude, style)
    if style == MIXED:
        return _draw_mixed(svc, sb, mdir, looks)
    make_world(svc, sb, mdir, canvas=_canvas_for_style(style))
    return {}


def _draw_mixed(
    svc: Services, sb: Storyboard, mdir: Path, looks: Mapping[str, str]
) -> dict[str, str]:
    all_beats = world_beats(sb)
    failed: dict[str, str] = {}
    first_error: VisualError | None = None
    made = 0
    for canvas in (SPACE, PAPER):
        part = [b for b in all_beats if looks[b.id] == canvas.look]
        if not part:
            continue
        try:
            make_world(svc, sb, mdir, part, canvas)
        except VisualError as exc:
            if first_error is None:
                first_error = exc
            for beat in part:
                failed[beat.id] = str(exc)
        else:
            made += 1
    if not made and first_error is not None:
        raise first_error
    return failed


def make_world(
    svc: Services,
    sb: Storyboard,
    mdir: Path,
    beats: list[Beat] | None = None,
    canvas: Canvas = SPACE,
) -> None:
    """``beats``: the scenes drawn on ``canvas``; None = all it can carry."""
    if svc.world_maker is None:
        raise VisualError(NOT_READY)
    svc.world_maker.make(svc.author, sb, _keeper(svc, mdir, None), beats, canvas)


def change_scene(
    svc: Services, draft_id: str, sb: Storyboard, beat_id: str, request: str = "", look: str = ""
) -> None:
    """Change one scene of its canvas, or make that canvas if the draft has none."""
    if svc.world_maker is None:
        raise VisualError(NOT_READY)
    mdir = svc.media_dir(draft_id)
    visuals = load_visuals(mdir)
    style = choice_of(svc, draft_id).style(Engine.claude)
    canvas = _target_canvas(look, visuals.get(beat_id), style)
    world = load_world(mdir, canvas)
    if world is None:
        if style == MIXED:
            make_world(svc, sb, mdir, [b for b in world_beats(sb) if b.id == beat_id], canvas)
        else:
            draw(svc, draft_id, sb, mdir)
        return
    covered = {k for k, v in visuals.items() if _uses(v, canvas)} | {beat_id}
    shown = covered | {s.beat_id for s in world.shots}
    beats = [b for b in world_beats(sb) if b.id in shown]
    svc.world_maker.change(
        svc.author, sb, world, beat_id, request, _keeper(svc, mdir, covered), beats
    )
