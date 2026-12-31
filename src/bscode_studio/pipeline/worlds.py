"""The scenes of a draft that Claude draws: the whole video as one 3D world, or a mixed one."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from bscode_studio.pipeline.choice import choice_of, free_styles, settle
from bscode_studio.pipeline.services import Services
from bscode_studio.storyboard.schema import Beat, Storyboard
from bscode_studio.visuals.direct import CATALOG, MIXED, THREE_D, direct
from bscode_studio.visuals.spec import Engine, VisualError
from bscode_studio.visuals.store import Visual, ingest_image, load_visuals, save_visuals
from bscode_studio.visuals.styles import AUTO
from bscode_studio.world.make import Keep, world_beats
from bscode_studio.world.schema import World
from bscode_studio.world.stills import WorldStills
from bscode_studio.world.store import load_world, save_world

NOT_READY = "El motor de maquetas no está configurado."
LOOKS = (THREE_D, CATALOG)  # of a scene in a mixed video


def is_world(svc: Services, draft_id: str, engines: frozenset[Engine]) -> bool:
    """The video is Claude's. Not when Claude failed and another engine made the pictures."""
    others = {v.engine for v in load_visuals(svc.media_dir(draft_id)).values()}
    return Engine.claude in engines and others <= {Engine.claude.value, "upload"}


def _keeper(svc: Services, mdir: Path, covered: set[str] | None) -> Keep:
    """Store the world and one still per scene. ``covered``: None = every scene is the world."""

    def keep(world: World, stills: WorldStills) -> None:
        visuals = load_visuals(mdir)
        for beat_id, picture in stills.scenes.items():
            if covered is not None and beat_id not in covered:
                continue
            ingest_image(picture, mdir, beat_id, svc.brand.bg)
            names = ", ".join(next(s.look for s in world.shots if s.beat_id == beat_id))
            visuals[beat_id] = Visual(beat_id, Engine.claude.value, subject=names, style=THREE_D)
        save_world(mdir, world)
        save_visuals(mdir, visuals)

    return keep


def draw(svc: Services, draft_id: str, sb: Storyboard, mdir: Path) -> None:
    """Claude's scenes, in the style of the draft, inside ``mdir``. Raises :class:`VisualError`
    and leaves nothing there when they cannot be made."""
    beats = world_beats(sb)
    if not beats:
        raise VisualError("Este guion no tiene escenas para una maqueta.")
    asked = choice_of(svc, draft_id).style(Engine.claude)
    styles = free_styles(svc, draft_id, Engine.claude) if asked == AUTO else (asked,)
    style, looks = direct(svc.author, sb, beats, styles, LOOKS)
    if asked == AUTO:
        settle(svc, draft_id, Engine.claude, style)
    if style == MIXED:
        _draw_mixed(svc, sb, mdir, looks)
    else:
        make_world(svc, sb, mdir)


def _draw_mixed(svc: Services, sb: Storyboard, mdir: Path, looks: Mapping[str, str]) -> None:
    make_world(svc, sb, mdir, [b for b in world_beats(sb) if looks[b.id] == THREE_D])


def make_world(svc: Services, sb: Storyboard, mdir: Path, beats: list[Beat] | None = None) -> None:
    """``beats``: the scenes that are the world; None = all it can carry."""
    if svc.world_maker is None:
        raise VisualError(NOT_READY)
    svc.world_maker.make(svc.author, sb, _keeper(svc, mdir, None), beats)


def change_scene(
    svc: Services, draft_id: str, sb: Storyboard, beat_id: str, request: str = ""
) -> None:
    """Change one scene of the world, or make the whole world if the draft has none."""
    if svc.world_maker is None:
        raise VisualError(NOT_READY)
    mdir = svc.media_dir(draft_id)
    world = load_world(mdir)
    if world is None:
        draw(svc, draft_id, sb, mdir)
        return
    covered = {k for k, v in load_visuals(mdir).items() if v.engine == Engine.claude} | {beat_id}
    shown = covered | {s.beat_id for s in world.shots}
    beats = [b for b in world_beats(sb) if b.id in shown]
    svc.world_maker.change(
        svc.author, sb, world, beat_id, request, _keeper(svc, mdir, covered), beats
    )
