"""Batch pipeline: ideas -> storyboard -> example validation -> preview (spec 7.1-7.3)."""

from __future__ import annotations

import json
import logging
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from bscode_studio.art.build import clean_copies
from bscode_studio.db.models import Draft, Event, Example, PlatformText, Publication
from bscode_studio.db.session import record_event
from bscode_studio.domain.enums import DraftState, ExampleValidation, PubStatus
from bscode_studio.domain.states import InvalidTransition, can_regenerate
from bscode_studio.examples.validate import validate_example
from bscode_studio.ideas.local import fetch_local_new, set_local_status
from bscode_studio.ideas.models import Idea
from bscode_studio.learning.brief import ASKED
from bscode_studio.learning.plan import guide, pick_ideas
from bscode_studio.pipeline.choice import Choice, choice_in, save_choice
from bscode_studio.pipeline.cost import billed
from bscode_studio.pipeline.custom_scenes import _fallback_beat, resolve_custom_scenes
from bscode_studio.pipeline.services import (
    CUSTOM_CODE,
    KEEP_AFTER_CLEANUP,
    PREVIEW,
    STORYBOARD,
    Services,
    claim_draft,
    clear_dir,
    load_storyboard,
    write_json,
)
from bscode_studio.pipeline.visuals import add_visuals, author_note
from bscode_studio.render.footage import normalize_footage, resolve_footage_path
from bscode_studio.storyboard.schema import Storyboard

log = logging.getLogger(__name__)

RECENT_DAYS = 30
GB = 1024**3
ERR_LIMIT = 2000


class IdeaTaken(Exception):
    """The idea already has a draft, or is not in the queue any more."""


def short_error(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:ERR_LIMIT]


def set_idea_status(svc: Services, session: Session, draft: Draft, status: str) -> None:
    """Radar ideas go through RadarRepo, manual ones through the local table."""
    if draft.idea_source == "radar":
        svc.radar.set_status(draft.idea_id, status)
        return
    try:
        set_local_status(session, draft.idea_id, status)
    except KeyError:
        log.warning("local idea %s not found", draft.idea_id)


def fail_draft(svc: Services, draft_id: str, message: str) -> None:
    """Move a draft to ``failed`` (reachable from every other state)."""
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None or DraftState(draft.state) is DraftState.failed:
            return
        draft.state = DraftState.failed
        draft.error = message[:ERR_LIMIT]
        record_event(session, draft_id, "draft_failed", {"error": message[:500]})
        session.commit()


# --- batch -------------------------------------------------------------------


def recent_keywords(session: Session, now: datetime) -> list[set[str]]:
    since = now - timedelta(days=RECENT_DAYS)
    out: list[set[str]] = []
    for raw in session.scalars(select(Draft.storyboard_json).where(Draft.created_at >= since)):
        try:
            kws = json.loads(raw or "{}").get("keywords", [])
        except ValueError:
            continue
        out.append({str(k) for k in kws})
    return out


def candidate_ideas(svc: Services, session: Session) -> list[Idea]:
    """New ideas of the enabled lines, radar and manual, that never had a draft."""
    lines = svc.settings.enabled_lines
    candidates = svc.radar.fetch_new(lines) + fetch_local_new(session, lines)
    known = {(d.idea_id, d.idea_source) for d in session.scalars(select(Draft))}
    return [c for c in candidates if (c.id, c.source) not in known]


def run_batch(svc: Services, now: datetime) -> list[str]:
    """Create up to ``drafts_per_batch`` drafts; returns the new draft ids."""
    s = svc.settings
    with svc.session_factory() as session:
        candidates = candidate_ideas(svc, session)
        picked = pick_ideas(session, s, candidates, recent_keywords(session, now), now)
    ids: list[str] = []
    for pick in picked:
        try:
            ids.append(_create_draft(svc, pick.idea, pick.role))
        except Exception:  # one bad idea must not stop the batch
            log.exception("batch: draft for idea %s failed", pick.idea.id)
    try:
        cleanup_media(svc, now)
    except Exception:
        log.exception("batch: media cleanup failed")
    try:
        clean_copies(svc, now)
    except Exception:
        log.exception("batch: art cleanup failed")
    return ids


def open_draft(svc: Services, idea: Idea, choice: Choice | None = None) -> str:
    """New ``authoring`` draft that takes ``idea``. With a ``choice`` it will carry AI pictures.
    Raises :class:`IdeaTaken` if another draft took the idea first."""
    with svc.session_factory() as session:
        draft = Draft(
            idea_id=idea.id,
            idea_source=idea.source,
            content_line=idea.content_line,
            state=DraftState.authoring,
        )
        session.add(draft)
        session.flush()  # holds SQLite's write lock: from here on nobody else can take the idea
        same = select(Draft.id).where(Draft.idea_id == idea.id, Draft.idea_source == idea.source)
        if len(list(session.scalars(same))) > 1:
            session.rollback()
            raise IdeaTaken(idea.id)
        record_event(
            session,
            draft.id,
            "idea",
            {"title_hint": idea.title_hint, "keywords": idea.keywords, "language": idea.language},
        )
        if choice is not None:
            save_choice(session, draft.id, choice)
        set_idea_status(svc, session, draft, "selected")
        session.commit()
        return draft.id


def _create_draft(svc: Services, idea: Idea, role: str) -> str:
    draft_id = open_draft(svc, idea)
    _author_draft(svc, draft_id, idea, note=None, role=role)
    return draft_id


def _idea_for(svc: Services, draft_id: str) -> Idea:
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        assert draft is not None
        ev = session.scalars(
            select(Event).where(Event.draft_id == draft_id, Event.type == "idea").order_by(Event.id)
        ).first()
        payload = ev.payload if ev else {}
        return Idea(
            id=draft.idea_id,
            created_at=draft.created_at.isoformat(),
            platform="youtube",
            content_line=draft.content_line,
            language=payload.get("language") or "es",
            title_hint=payload.get("title_hint"),
            keywords=[str(k) for k in payload.get("keywords", [])],
            evidence=[],
            score=0.0,
            status="selected",
            source="radar" if draft.idea_source == "radar" else "manual",
        )


def _store_authoring(svc: Services, draft_id: str, sb: Storyboard) -> None:
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        assert draft is not None
        draft.storyboard_json = sb.model_dump_json()
        draft.author_used = getattr(svc.author, "last_used", "") or svc.author.name
        draft.audio_rights = sb.audio_rights
        draft.error = None
        existing = {
            t.platform: t
            for t in session.scalars(select(PlatformText).where(PlatformText.draft_id == draft_id))
        }
        for platform, text in sb.platform_texts.items():
            row = existing.get(platform)
            if row is not None and row.edited_by_user:
                continue  # Edgar's edits are never overwritten
            if row is None:
                row = PlatformText(draft_id=draft_id, platform=platform)
                session.add(row)
            row.title_es, row.title_en = text.title_es, text.title_en
            row.body_es, row.body_en = text.body_es, text.body_en
            row.hashtags = list(text.hashtags)
        session.commit()
    write_json(svc.media_dir(draft_id) / STORYBOARD, sb.model_dump(mode="json"))


def _validate_example(svc: Services, draft_id: str, sb: Storyboard) -> None:
    validation, log_text = None, None
    if sb.example is not None:  # slow subprocess: run before any write transaction opens
        try:
            validation, log_text = validate_example(sb.example)
        except Exception as exc:
            validation = ExampleValidation.failed
            log_text = f"validator crashed: {short_error(exc)}"
    with svc.session_factory() as session:
        old = session.get(Example, draft_id)
        if old is not None:
            session.delete(old)
            session.flush()
        if sb.example is not None and validation is not None:
            session.add(
                Example(
                    draft_id=draft_id,
                    slug=sb.example.slug,
                    language=sb.example.language,
                    files_json=json.dumps([f.model_dump() for f in sb.example.files]),
                    validation=validation,
                    validation_log=log_text,
                )
            )
            record_event(session, draft_id, "example_validated", {"validation": validation.value})
        session.commit()


def resolve_scenes(
    svc: Services, draft_id: str, sb: Storyboard
) -> tuple[Storyboard, dict[str, str]]:
    """Guard + test-render custom beats; accepted code is cached next to the storyboard."""
    mdir = svc.media_dir(draft_id)
    cache = mdir / CUSTOM_CODE
    if cache.is_file():
        return sb, json.loads(cache.read_text(encoding="utf-8"))

    sb2, codes = resolve_custom_scenes(sb, svc.author, svc.probe_custom)
    write_json(cache, codes)
    if sb2 != sb:
        _store_authoring(svc, draft_id, sb2)
        fallen = [b.id for b in sb.beats if b.kind == "custom" and b.id not in codes]
        if fallen:
            with svc.session_factory() as session:
                record_event(session, draft_id, "custom_fallback", {"beats": fallen})
                session.commit()
    return sb2, codes


def stored_scenes(
    svc: Services, draft_id: str, sb: Storyboard
) -> tuple[Storyboard, dict[str, str]]:
    """Read-only variant of :func:`resolve_scenes`: never calls the author or rewrites the
    storyboard. Custom beats without accepted (cached) code fall back to ``keyword``."""
    cache = svc.media_dir(draft_id) / CUSTOM_CODE
    codes: dict[str, str] = json.loads(cache.read_text(encoding="utf-8")) if cache.is_file() else {}
    beats = [_fallback_beat(b) if b.kind == "custom" and b.id not in codes else b for b in sb.beats]
    return sb.model_copy(update={"beats": beats}), codes


def _author_draft(
    svc: Services, draft_id: str, idea: Idea, note: str | None, role: str = ASKED
) -> None:
    with billed(svc, draft_id, "draft"):
        _write_draft(svc, draft_id, idea, note, role)


def _write_draft(svc: Services, draft_id: str, idea: Idea, note: str | None, role: str) -> None:
    idea = guide(svc.session_factory, svc.settings, draft_id, idea, svc.clock(), role)
    try:
        sb = svc.author.write_storyboard(idea, note=author_note(svc, draft_id, note))
    except Exception as exc:
        log.warning("authoring failed for draft %s: %s", draft_id, short_error(exc))
        fail_draft(svc, draft_id, f"authoring failed: {short_error(exc)}")
        try:  # all authors failed: do not burn the idea
            with svc.session_factory() as session:
                draft = session.get(Draft, draft_id)
                if draft is not None:
                    set_idea_status(svc, session, draft, "new")
        except Exception:
            log.warning("could not reset idea status for draft %s", draft_id)
        return
    try:
        _store_authoring(svc, draft_id, sb)
        _validate_example(svc, draft_id, sb)
    except Exception as exc:
        fail_draft(svc, draft_id, f"storing draft failed: {short_error(exc)}")
        return

    mdir = svc.media_dir(draft_id)
    mdir.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(mdir).free
    if free < svc.settings.min_free_disk_gb * GB:
        log.warning("low disk (%.1f GB free): preview skipped for %s", free / GB, draft_id)
        with svc.session_factory() as session:
            record_event(
                session, draft_id, "preview_skipped", {"reason": "low_disk", "free_gb": free / GB}
            )
            session.commit()
    else:
        try:
            sb, codes = resolve_scenes(svc, draft_id, sb)
            add_visuals(svc, draft_id, sb)
            svc.render(
                sb,
                [b.est_seconds for b in sb.beats],
                mdir / PREVIEW,
                svc.preview_preset,
                codes,
                svc.brand_dir,
            )
        except Exception as exc:
            log.warning("preview failed for draft %s: %s", draft_id, short_error(exc))
            fail_draft(svc, draft_id, f"preview render failed: {short_error(exc)}")
            return
    with svc.session_factory() as session:
        if claim_draft(session, draft_id, [DraftState.authoring], DraftState.awaiting_voice):
            record_event(session, draft_id, "authored", {"author": svc.author.name})
            session.commit()


# --- regenerate --------------------------------------------------------------


def _try_storyboard(raw: str | None) -> Storyboard | None:
    if not raw or raw == "{}":
        return None
    try:
        return load_storyboard(raw)
    except ValueError:
        return None


def _footage_keep_names(mdir: Path, sb: Storyboard) -> set[str]:
    keep = {STORYBOARD}
    if sb.footage_path:
        keep.add(Path(sb.footage_path).name)
    if mdir.is_dir():
        for child in mdir.iterdir():
            if child.name.startswith("footage_raw"):
                keep.add(child.name)
    return keep


def _regenerate_footage(svc: Services, draft_id: str, sb: Storyboard) -> None:
    """Re-render preview for a footage draft without invoking any LLM author."""
    mdir = svc.media_dir(draft_id)
    mdir.mkdir(parents=True, exist_ok=True)
    clear_dir(mdir, keep=_footage_keep_names(mdir, sb))
    free = shutil.disk_usage(mdir).free
    if free < svc.settings.min_free_disk_gb * GB:
        log.warning("low disk (%.1f GB free): preview skipped for %s", free / GB, draft_id)
        with svc.session_factory() as session:
            record_event(
                session, draft_id, "preview_skipped", {"reason": "low_disk", "free_gb": free / GB}
            )
            session.commit()
    else:
        try:
            footage = resolve_footage_path(mdir, sb, must_exist=False)
            if not footage.is_file():
                raw = next(
                    (
                        p
                        for p in sorted(mdir.iterdir())
                        if p.name.startswith("footage_raw") and p.is_file()
                    ),
                    None,
                )
                if raw is None:
                    raise FileNotFoundError(f"footage missing for draft {draft_id}")
                normalize_footage(raw, footage, svc.brand)
            svc.render(
                sb,
                [b.est_seconds for b in sb.beats],
                mdir / PREVIEW,
                svc.preview_preset,
                {},
                svc.brand_dir,
            )
        except Exception as exc:
            log.warning("footage preview failed for draft %s: %s", draft_id, short_error(exc))
            fail_draft(svc, draft_id, f"preview render failed: {short_error(exc)}")
            return
    with svc.session_factory() as session:
        if claim_draft(session, draft_id, [DraftState.authoring], DraftState.awaiting_voice):
            record_event(session, draft_id, "regenerated_footage", {})
            session.commit()


def regenerate(svc: Services, draft_id: str, note: str) -> None:
    """Back to ``authoring`` with Edgar's note; only while nothing is scheduled or live."""
    footage_sb: Storyboard | None = None
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            raise KeyError(draft_id)
        sb = _try_storyboard(draft.storyboard_json)
        if sb is not None and sb.uses_footage:
            footage_sb = sb
        pubs = list(session.scalars(select(Publication).where(Publication.draft_id == draft_id)))
        if not can_regenerate(PubStatus(p.status) for p in pubs) or any(
            p.external_id for p in pubs
        ):
            raise InvalidTransition(
                "regenerate: a publication is scheduled, publishing, live or already uploaded"
            )
        if DraftState(draft.state) not in (
            DraftState.awaiting_voice,
            DraftState.ready_for_review,
            DraftState.failed,
        ):
            raise InvalidTransition(f"regenerate: draft is {DraftState(draft.state).value}")
        had_failed = DraftState(draft.state) is DraftState.failed
        # rejected/failed/manual packages describe the old video; a guarded DELETE never
        # removes one that was claimed (publishing) since we read it
        gone = session.execute(
            delete(Publication).where(
                Publication.draft_id == draft_id,
                Publication.external_id.is_(None),
                Publication.status.in_(
                    [PubStatus.pending, PubStatus.rejected, PubStatus.failed, PubStatus.manual]
                ),
            )
        )
        if gone.rowcount != len(pubs):
            session.rollback()
            raise InvalidTransition("regenerate: a publication is claimed or already uploaded")
        if not claim_draft(
            session,
            draft_id,
            [DraftState.awaiting_voice, DraftState.ready_for_review, DraftState.failed],
            DraftState.authoring,
        ):
            raise InvalidTransition(f"regenerate: draft is {DraftState(draft.state).value}")
        draft = session.get(Draft, draft_id)
        assert draft is not None
        draft.alignment_json = None
        record_event(session, draft_id, "regenerate", {"note": note[:500]})
        if had_failed:  # the failure sent the idea back to the queue
            set_idea_status(svc, session, draft, "selected")
        session.commit()
    if footage_sb is not None:
        _regenerate_footage(svc, draft_id, footage_sb)
        return
    clear_dir(svc.media_dir(draft_id))
    _author_draft(svc, draft_id, _idea_for(svc, draft_id), note=note)


# --- cleanup -----------------------------------------------------------------


def cleanup_media(svc: Services, now: datetime, keep_days: int = 14) -> int:
    """Drop intermediates of finished drafts older than ``keep_days``; returns drafts cleaned."""
    cutoff = now - timedelta(days=keep_days)
    done = {PubStatus.published, PubStatus.rejected}
    cleaned = 0
    with svc.session_factory() as session:
        for draft in session.scalars(select(Draft).where(Draft.updated_at <= cutoff)):
            if DraftState(draft.state) not in (DraftState.approved, DraftState.rejected):
                continue
            statuses = session.scalars(
                select(Publication.status).where(Publication.draft_id == draft.id)
            )
            if any(PubStatus(p) not in done for p in statuses):
                continue
            cleaned += int(clear_dir(svc.media_dir(draft.id), keep=KEEP_AFTER_CLEANUP))
    return cleaned


__all__ = ["cleanup_media", "load_storyboard", "regenerate", "run_batch"]


# --- duplicate (panel) -------------------------------------------------------


def duplicate_draft(svc: Services, draft_id: str) -> str:
    """New ``authoring`` draft for the same idea (the original stays as it is)."""
    footage_sb: Storyboard | None = None
    with svc.session_factory() as session:
        src = session.get(Draft, draft_id)
        if src is None:
            raise KeyError(draft_id)
        sb = _try_storyboard(src.storyboard_json)
        if sb is not None and sb.uses_footage:
            footage_sb = sb
        ev = session.scalars(
            select(Event).where(Event.draft_id == draft_id, Event.type == "idea").order_by(Event.id)
        ).first()
        new = Draft(
            idea_id=src.idea_id,
            idea_source=src.idea_source,
            content_line=src.content_line,
            state=DraftState.authoring,
            storyboard_json=src.storyboard_json if footage_sb is not None else "{}",
            author_used=src.author_used if footage_sb is not None else None,
            audio_rights=src.audio_rights if footage_sb is not None else None,
            repo_url=src.repo_url if footage_sb is not None else None,
        )
        session.add(new)
        session.flush()
        if footage_sb is not None:
            for row in session.scalars(select(PlatformText).where(PlatformText.draft_id == src.id)):
                session.add(
                    PlatformText(
                        draft_id=new.id,
                        platform=row.platform,
                        title_es=row.title_es,
                        title_en=row.title_en,
                        body_es=row.body_es,
                        body_en=row.body_en,
                        hashtags=list(row.hashtags or []),
                    )
                )
        record_event(session, new.id, "idea", dict(ev.payload) if ev else {})
        record_event(session, new.id, "duplicated_from", {"draft_id": draft_id})
        choice = choice_in(session, draft_id)
        if choice.engines:
            save_choice(session, new.id, choice)
        session.commit()
        new_id = new.id
    if footage_sb is not None:
        src_dir = svc.media_dir(draft_id)
        dst_dir = svc.media_dir(new_id)
        dst_dir.mkdir(parents=True, exist_ok=True)
        for name in _footage_keep_names(src_dir, footage_sb):
            src_file = src_dir / name
            if src_file.is_file():
                shutil.copy2(src_file, dst_dir / name)
    return new_id


def author_existing(svc: Services, draft_id: str, note: str | None) -> None:
    """Author (storyboard + example + preview) a draft that is already in ``authoring``."""
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        sb = _try_storyboard(draft.storyboard_json) if draft is not None else None
    if sb is not None and sb.uses_footage:
        _regenerate_footage(svc, draft_id, sb)
        return
    _author_draft(svc, draft_id, _idea_for(svc, draft_id), note=note or None)
