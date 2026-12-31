"""A draft with AI scenes, for the panel tests."""

from __future__ import annotations

from PIL import Image

from bscode_studio.db.session import record_event
from bscode_studio.pipeline.choice import AI_EVENT
from bscode_studio.pipeline.visuals import FAILED_EVENT
from bscode_studio.visuals.store import Visual, ingest_image, load_visuals, save_visuals


def mark_ai(svc, draft_id: str, *engines: str) -> None:
    """Turn a finished draft into one made with these engines."""
    with svc.session_factory() as s:
        record_event(s, draft_id, AI_EVENT, {"engines": list(engines)})
        s.commit()


def add_picture(svc, draft_id: str, beat_id: str = "b1", engine: str = "gemini", frames=0) -> None:
    mdir = svc.media_dir(draft_id)
    mdir.mkdir(parents=True, exist_ok=True)
    src = mdir / "raw.png"
    Image.new("RGB", (90, 160), "blue").save(src)
    ingest_image(src, mdir, beat_id, "#0d1117")
    src.unlink()
    visual = Visual(beat_id, engine, subject="a glowing cube", frames=frames)
    save_visuals(mdir, load_visuals(mdir) | {beat_id: visual})


def add_note(svc, draft_id: str, beat_id: str, note: str) -> None:
    with svc.session_factory() as s:
        record_event(s, draft_id, FAILED_EVENT, {"beat_id": beat_id, "note": note})
        s.commit()
