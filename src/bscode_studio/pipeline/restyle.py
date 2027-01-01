"""Make the scenes of a finished draft again in another style: same script, same voice."""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Mapping
from pathlib import Path

from bscode_studio.db.models import Draft
from bscode_studio.pipeline.choice import Choice, choice_of, record_look, save_choice
from bscode_studio.pipeline.cost import billed
from bscode_studio.pipeline.rerender import rerender_draft
from bscode_studio.pipeline.services import Services, load_storyboard
from bscode_studio.pipeline.visual_edits import visual_blocker
from bscode_studio.pipeline.visuals import add_visuals, record_visual, visual_notes
from bscode_studio.visuals.spec import Engine, VisualError
from bscode_studio.visuals.store import VISUALS_DIR, VISUALS_JSON, load_visuals
from bscode_studio.visuals.styles import parse_styles
from bscode_studio.world.canvas import CANVASES

FILES = (VISUALS_JSON, VISUALS_DIR, *(c.file for c in CANVASES.values()))


def restyle(
    svc: Services, draft_id: str, engines: frozenset[Engine], styles: Mapping[str, str]
) -> None:
    """Raises :class:`VisualError`, with the video as it was, when the new scenes fail."""
    if blocker := visual_blocker(svc, draft_id):
        raise VisualError(blocker)
    if not engines:
        raise VisualError("Elige al menos un motor de IA.")
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        assert draft is not None
        sb = load_storyboard(draft.storyboard_json)
    before, notes = choice_of(svc, draft_id), visual_notes(svc, draft_id)
    mdir = svc.media_dir(draft_id)
    mdir.mkdir(parents=True, exist_ok=True)
    _choose(svc, draft_id, Choice(engines, parse_styles(engines, styles)))
    with (
        billed(svc, draft_id, "style"),
        tempfile.TemporaryDirectory(dir=mdir, prefix=".style-", ignore_cleanup_errors=True) as tmp,
    ):
        made = Path(tmp)
        add_visuals(svc, draft_id, sb, into=made, fallback=False)
        if not load_visuals(made):
            reasons = visual_notes(svc, draft_id)
            why = next((n for b, n in reasons.items() if notes.get(b) != n), "")
            _choose(svc, draft_id, before)
            for beat_id in reasons.keys() | notes.keys():  # they were about scenes nobody kept
                record_visual(svc, draft_id, beat_id, notes.get(beat_id))
            raise VisualError(f"El estilo no se pudo cambiar: {why or 'no salió ninguna escena.'}")
        for beat_id in notes.keys() & load_visuals(made).keys():
            record_visual(svc, draft_id, beat_id, None)
        _swap(made, mdir)
        record_look(svc, draft_id)
        rerender_draft(svc, draft_id)


def _choose(svc: Services, draft_id: str, choice: Choice) -> None:
    with svc.session_factory() as session:
        save_choice(session, draft_id, choice)
        session.commit()


def _swap(made: Path, mdir: Path) -> None:
    for name in FILES:
        old = mdir / name
        if old.is_dir():
            shutil.rmtree(old)
        else:
            old.unlink(missing_ok=True)
        if (made / name).exists():
            shutil.move(made / name, old)
