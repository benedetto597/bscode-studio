"""The 3D world of a draft: Claude makes it for the whole video, or changes one of its scenes."""

from __future__ import annotations

from bscode_studio.pipeline.services import Services
from bscode_studio.storyboard.schema import Storyboard
from bscode_studio.visuals.spec import Engine, VisualError
from bscode_studio.visuals.store import Visual, ingest_image, load_visuals, save_visuals
from bscode_studio.world.make import Keep
from bscode_studio.world.schema import World
from bscode_studio.world.stills import WorldStills
from bscode_studio.world.store import load_world, save_world

NOT_READY = "El motor de maquetas no está configurado."


def is_world(svc: Services, draft_id: str, engines: frozenset[Engine]) -> bool:
    """The video is Claude's. Not when Claude failed and another engine made the pictures."""
    others = {v.engine for v in load_visuals(svc.media_dir(draft_id)).values()}
    return Engine.claude in engines and others <= {Engine.claude.value, "upload"}


def _keeper(svc: Services, draft_id: str, covered: set[str] | None) -> Keep:
    """Store the world and one still per scene. ``covered``: None = every scene is the world."""
    mdir = svc.media_dir(draft_id)

    def keep(world: World, stills: WorldStills) -> None:
        visuals = load_visuals(mdir)
        for beat_id, picture in stills.scenes.items():
            if covered is not None and beat_id not in covered:
                continue
            ingest_image(picture, mdir, beat_id, svc.brand.bg)
            names = ", ".join(next(s.look for s in world.shots if s.beat_id == beat_id))
            visuals[beat_id] = Visual(beat_id, Engine.claude.value, subject=names)
        save_world(mdir, world)
        save_visuals(mdir, visuals)

    return keep


def make_world(svc: Services, draft_id: str, sb: Storyboard) -> None:
    """Raises :class:`VisualError` and leaves the draft as it was when it cannot be made."""
    if svc.world_maker is None:
        raise VisualError(NOT_READY)
    svc.world_maker.make(svc.author, sb, _keeper(svc, draft_id, None))


def change_scene(
    svc: Services, draft_id: str, sb: Storyboard, beat_id: str, request: str = ""
) -> None:
    """Change one scene of the world, or make the whole world if the draft has none."""
    if svc.world_maker is None:
        raise VisualError(NOT_READY)
    mdir = svc.media_dir(draft_id)
    world = load_world(mdir)
    if world is None:
        make_world(svc, draft_id, sb)
        return
    covered = {k for k, v in load_visuals(mdir).items() if v.engine == Engine.claude}
    keep = _keeper(svc, draft_id, covered | {beat_id})
    svc.world_maker.change(svc.author, sb, world, beat_id, request, keep)
