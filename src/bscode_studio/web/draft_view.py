"""View models and template context for the draft page."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException, Request
from sqlalchemy import select

from bscode_studio.db.models import Draft, Example, Job, PlatformText, Publication
from bscode_studio.domain.enums import DraftState, ExampleValidation, JobStatus, Platform, PubStatus
from bscode_studio.learning import explain
from bscode_studio.learning.store import scripted_storyboard
from bscode_studio.lyrics.fragment import clock
from bscode_studio.metadata.limits import LIMITS
from bscode_studio.pipeline import approval, discard, lyrics, terminal
from bscode_studio.pipeline.board import place
from bscode_studio.pipeline.platforms import active_platforms, paused_platforms
from bscode_studio.pipeline.services import CAPTIONS, FINAL, PREVIEW, THUMB
from bscode_studio.storyboard.schema import PlatformTextDraft
from bscode_studio.web import tiktok_view
from bscode_studio.web.ai_scenes import ai_scenes_ctx
from bscode_studio.web.common import (
    DRAFT_STATE_GLYPHS,
    DRAFT_STATE_LABELS,
    PLATFORM_LABELS,
    FinalText,
    PubView,
    card_status,
    default_slot,
    draft_error_text,
    draft_is_processing,
    draft_title,
    duration_of,
    final_text,
    fixed_lengths,
    input_local,
    media_names,
    normalize_hashtags,
    pub_view,
    pubs_of,
    regenerate_blocked,
    storyboard_of,
    svc_of,
    texts_of,
    tz_of,
    video_frozen,
)
from bscode_studio.web.draft_beats import beats_ctx, why
from bscode_studio.web.learned import read_learned


@dataclass(frozen=True)
class DraftStep:
    key: str
    label: str
    available: bool
    current: bool
    done: bool


def _resolve_steps(
    state: DraftState,
    pubs: list[Publication],
    *,
    scripted: bool,
    has_final: bool,
    requested: str | None = None,
) -> tuple[str, int, str, list[DraftStep], bool]:
    """Return ``(current_key, step_num, current_label, steps, can_publish)``."""
    first_key = "grabar" if scripted else "crear"
    first_label = "Grabar" if scripted else ("Creado" if has_final else "Crear")
    can_review = has_final
    can_publish = has_final and state in approval.APPROVABLE_STATES
    has_live_pub = any(PubStatus(p.status) is not PubStatus.rejected for p in pubs)
    all_published = (
        state is DraftState.approved
        and has_live_pub
        and all(
            PubStatus(p.status) is PubStatus.published
            for p in pubs
            if PubStatus(p.status) is not PubStatus.rejected
        )
    )

    if can_publish and (
        state is DraftState.approved or (state is DraftState.ready_for_review and has_live_pub)
    ):
        default_key = "publicar"
    elif can_review and state in (DraftState.ready_for_review, DraftState.rejected):
        default_key = "revisar"
    else:
        default_key = first_key

    req = (requested or "").strip().lower()
    if req in ("grabar", "crear"):
        req = first_key
    available = {first_key: True, "revisar": can_review, "publicar": can_publish}
    current_key = req if available.get(req) else default_key

    steps = [
        DraftStep(
            key=first_key,
            label=first_label,
            available=True,
            current=current_key == first_key,
            done=has_final,
        ),
        DraftStep(
            key="revisar",
            label="Revisar",
            available=can_review,
            current=current_key == "revisar",
            done=can_review
            and (current_key == "publicar" or has_live_pub or state is DraftState.approved),
        ),
        DraftStep(
            key="publicar",
            label="Publicar",
            available=can_publish,
            current=current_key == "publicar",
            done=all_published,
        ),
    ]
    idx = next(i for i, s in enumerate(steps) if s.current)
    return current_key, idx + 1, steps[idx].label, steps, can_publish


@dataclass
class PlatformView:
    platform: Platform
    label: str
    enabled: bool
    paused: bool
    adapter: str
    how: str
    values: dict[str, str]
    edited: bool
    limits: dict[str, int]
    fixed: dict[str, int]
    final: FinalText
    pub: PubView | None
    slot: str
    can_approve: bool
    can_reject: bool
    ticked: bool
    ruled_out: bool
    text_locked: bool = False
    tiktok: tiktok_view.TikTokForm | None = None


def text_locked(pub: Publication | None) -> bool:
    return pub is not None and bool(
        pub.external_id or PubStatus(pub.status) in (PubStatus.publishing, PubStatus.published)
    )


def _how_sentence(platform: Platform, publisher) -> str:
    if getattr(publisher, "mode", "") != "api":
        return "Te queda un paquete listo para publicarlo a mano."
    if getattr(publisher, "native_schedule", False):
        return "Se sube ahora y se hace público a esa hora."
    if platform is Platform.tiktok:
        if getattr(publisher, "direct", False):
            return "El panel lo publica en tu perfil a esa hora."
        return "Llega a tu bandeja de TikTok a esa hora; terminas de publicarlo en la app."
    return "El panel lo publica a esa hora."


def load(request: Request, draft_id: str) -> Draft:
    with svc_of(request).session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            raise HTTPException(404, "draft not found")
        session.expunge(draft)
        return draft


def platform_view(
    svc,
    session,
    draft: Draft,
    platform: Platform,
    pubs,
    paused: frozenset[Platform] = frozenset(),
    values=None,
    edited=None,
) -> PlatformView:
    row = session.get(PlatformText, (draft.id, platform))
    texts = texts_of(row)
    if values is None:
        values = {
            "title_es": texts.title_es,
            "title_en": texts.title_en,
            "body_es": texts.body_es,
            "body_en": texts.body_en,
            "hashtags": " ".join(texts.hashtags),
        }
    else:
        texts = PlatformTextDraft.model_construct(
            title_es=values.get("title_es", texts.title_es),
            title_en=values.get("title_en", texts.title_en),
            body_es=values["body_es"],
            body_en=values["body_en"],
            hashtags=normalize_hashtags(values["hashtags"]),
        )
    pub = next((p for p in pubs if p.platform == platform), None)
    approvable = DraftState(draft.state) in approval.APPROVABLE_STATES
    status = PubStatus(pub.status) if pub else None
    enabled = platform in svc.publishers
    is_paused = enabled and platform in paused
    publisher = approval.publisher_for(svc, draft, platform) if enabled else None
    ruled_out = status is PubStatus.rejected
    can_approve = (
        enabled
        and not is_paused
        and approvable
        and (status is None or (ruled_out and not pub.external_id))
    )
    ticked = can_approve and status is None
    tiktok = None
    if (
        platform is Platform.tiktok
        and can_approve
        and tiktok_view.direct_publisher(svc) is not None
        and publisher is not None
        and publisher.mode == "api"
    ):
        tiktok = tiktok_view.form_for(svc, duration_of(draft, storyboard_of(draft)))
    return PlatformView(
        platform=platform,
        label=PLATFORM_LABELS[platform],
        enabled=enabled,
        paused=is_paused,
        adapter=publisher.mode if publisher is not None else "",
        how=_how_sentence(platform, publisher) if publisher is not None else "",
        values=values,
        edited=bool(row and row.edited_by_user) if edited is None else edited,
        limits=LIMITS[platform],
        fixed=fixed_lengths(svc, draft, platform),
        final=final_text(svc, draft, platform, texts),
        pub=pub_view(svc, session, pub, draft) if pub else None,
        slot=input_local(
            pub.scheduled_at
            if pub and pub.scheduled_at
            else default_slot(svc, platform, svc.clock()),
            tz_of(svc),
        ),
        can_approve=can_approve,
        can_reject=approvable
        and (status is None or (status is PubStatus.pending and not pub.external_id)),
        ticked=ticked,
        ruled_out=ruled_out,
        text_locked=text_locked(pub),
        tiktok=tiktok,
    )


def _publish_button_state(
    platforms: list[PlatformView], *, publishing_active: bool = False
) -> tuple[bool, str, bool, bool]:
    """Return ``(has_form, label, disabled, show_done_link)``."""
    approvable = [p for p in platforms if p.can_approve]
    if not approvable:
        return False, "", True, True
    if publishing_active:
        return True, "Programando…", True, False
    ticked = [p for p in approvable if p.ticked]
    has_undecided = any(not p.ruled_out for p in approvable)
    if not ticked:
        return True, "Elige una red", True, not has_undecided
    label = (
        f"Programar en {ticked[0].label}"
        if len(ticked) == 1
        else f"Programar en {len(ticked)} redes"
    )
    locked = any(p.tiktok and p.tiktok.error for p in ticked)
    return True, label, locked, False


def _terminal_opts(svc, draft_id: str) -> terminal.TerminalRequest:
    try:
        return terminal.load_request(svc, draft_id)
    except FileNotFoundError:  # cleaned up when only the video was kept
        return terminal.TerminalRequest()


def draft_ctx(request: Request, draft_id: str, paso: str | None = None) -> dict:
    svc = svc_of(request)
    paused = paused_platforms(svc)
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            raise HTTPException(404, "draft not found")
        sb = storyboard_of(draft)
        pubs = pubs_of(session, draft_id)
        state = DraftState(draft.state)
        media = media_names(svc, draft_id)
        jobs = list(
            session.scalars(
                select(Job)
                .where(
                    Job.draft_id == draft_id,
                    Job.status.in_([JobStatus.queued, JobStatus.running]),
                )
                .order_by(Job.created_at)
            )
        )
        latest = session.scalars(
            select(Job).where(Job.draft_id == draft_id).order_by(Job.created_at.desc()).limit(1)
        ).first()
        if latest is not None and JobStatus(latest.status) is JobStatus.failed:
            jobs.append(latest)  # stays visible until a newer job exists
        example = session.get(Example, draft_id)
        is_lyrics = draft.content_line == lyrics.LINE
        is_terminal = draft.content_line == terminal.LINE
        scripted = not (is_lyrics or is_terminal)  # has a narration to write and record
        sound = sb.sound if sb else None
        vtt_name = CAPTIONS["es"][1]
        vtt_url = (
            f"/drafts/{draft_id}/media/{vtt_name}"
            if media[FINAL] and (svc.media_dir(draft_id) / vtt_name).is_file()
            else None
        )
        step, step_num, step_label, steps, can_publish = _resolve_steps(
            state, pubs, scripted=scripted, has_final=media[FINAL], requested=paso
        )
        poll = draft_is_processing(session, draft)
        active = active_platforms(svc)
        placement = place(
            state,
            {Platform(p.platform): PubStatus(p.status) for p in pubs},
            active,
            paused,
        )
        if placement is not None:
            state_label, state_glyph, state_tone = card_status(draft, pubs, placement)
            state_chip_class = f"chip-{state_tone}"
        else:
            state_label = DRAFT_STATE_LABELS[state]
            state_glyph = DRAFT_STATE_GLYPHS[state]
            state_chip_class = f"state-{state.value}"
        platforms = [platform_view(svc, session, draft, p, pubs, paused) for p in Platform]
        publishing_active = any(
            j.kind == "publish" and JobStatus(j.status) in (JobStatus.queued, JobStatus.running)
            for j in jobs
        )
        has_publish_form, publish_btn_label, publish_btn_disabled, publish_show_done_link = (
            _publish_button_state(platforms, publishing_active=publishing_active)
        )
        learned = read_learned(svc, session) if scripted_storyboard(draft) is not None else None
        default_tab = next(
            (p.platform.value for p in platforms if not p.text_locked),
            platforms[0].platform.value,
        )
        has_undecided = any(p.can_approve and not p.ruled_out for p in platforms)
        all_published_texts = steps[2].done and not has_undecided
        return {
            "is_lyrics": is_lyrics,
            "is_terminal": is_terminal,
            "tiktok_paused": Platform.tiktok in paused,
            "terminal_opts": _terminal_opts(svc, draft_id) if is_terminal else None,
            "can_redo_terminal": is_terminal
            and state in (DraftState.ready_for_review, DraftState.failed)
            and not regenerate_blocked(pubs),
            "sound": sound,
            "sound_from": clock(sound.start_seconds) if sound else "",
            "sound_to": clock(sound.end_seconds) if sound else "",
            "can_rebuild": is_lyrics
            and state in (DraftState.ready_for_review, DraftState.failed)
            and not regenerate_blocked(pubs),
            "nav": "today",
            "draft": draft,
            "title": draft_title(session, draft, sb),
            "state": state,
            "state_label": state_label,
            "state_glyph": state_glyph,
            "state_chip_class": state_chip_class,
            "draft_error_friendly": draft_error_text(draft.error) if draft.error else "",
            "step": step,
            "step_num": step_num,
            "step_label": step_label,
            "steps": steps,
            "can_review": media[FINAL],
            "can_publish": can_publish,
            "poll": poll,
            "sb": sb,
            "teleprompter": " ".join(b.narration_es for b in sb.beats) if sb else "",
            "video": FINAL if media[FINAL] else (PREVIEW if media[PREVIEW] else None),
            "is_final": media[FINAL],
            "preview_only": not media[FINAL] and media[PREVIEW],
            "vtt_url": vtt_url,
            "thumb": media[THUMB],
            "can_record": scripted
            and state in (DraftState.awaiting_voice, DraftState.ready_for_review)
            and not video_frozen(pubs),
            "jobs": [j.id for j in jobs],
            "create_jobs": [j.id for j in jobs if j.kind != "publish"],
            "review_jobs": [
                j.id for j in jobs if j.kind in ("rerender", "terminal", "lyrics", "visual")
            ],
            "publish_jobs": [j.id for j in jobs if j.kind == "publish"],
            "publishing_active": publishing_active,
            "platforms": platforms,
            "default_tab": default_tab,
            "all_published_texts": all_published_texts,
            "has_publish_form": has_publish_form,
            "publish_btn_label": publish_btn_label,
            "publish_btn_disabled": publish_btn_disabled,
            "publish_show_done_link": publish_show_done_link,
            "example": example,
            "example_skippable": example is not None
            and not example.commit_sha
            and ExampleValidation(example.validation) is not ExampleValidation.skipped,
            "can_regenerate": scripted
            and state in (DraftState.awaiting_voice, DraftState.ready_for_review, DraftState.failed)
            and not regenerate_blocked(pubs),
            "why": why(session, draft, learned),
            "hour_hint": explain.hour_hint(learned.model) if learned else "",
            "can_reject_draft": discard.discard_blocker(state, pubs) is None,
            "can_delete_draft": discard.delete_blocker(state, pubs, example) is None,
            **beats_ctx(svc, session, draft),
            **ai_scenes_ctx(svc, draft, sb, poll),
        }
