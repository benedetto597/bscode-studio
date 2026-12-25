"""Per-platform draft text validation and editing routes."""

from __future__ import annotations

from fastapi import APIRouter, Form, HTTPException, Request

from bscode_studio.db.models import Draft, PlatformText
from bscode_studio.db.session import record_event
from bscode_studio.domain.enums import Platform
from bscode_studio.metadata.build import validate_field
from bscode_studio.pipeline.platforms import paused_platforms
from bscode_studio.storyboard.schema import PlatformTextDraft
from bscode_studio.web.common import fixed_lengths, normalize_hashtags, pubs_of, render, svc_of
from bscode_studio.web.draft_view import platform_view, text_locked

router = APIRouter()


def _validate_texts(
    svc, draft: Draft, platform: Platform, values: dict[str, str]
) -> tuple[list[str], set[str]]:
    tags = normalize_hashtags(values["hashtags"])
    texts = PlatformTextDraft.model_construct(
        title_es=values.get("title_es", ""),
        title_en=values.get("title_en", ""),
        body_es=values["body_es"],
        body_en=values["body_en"],
        hashtags=tags,
    )
    fixed = fixed_lengths(svc, draft, platform)
    checks: list[tuple[str, object, tuple[str, ...]]] = [("hashtags", tags, ("hashtags",))]
    if platform is Platform.youtube:
        joined = " ".join(tags)
        checks += [
            ("title", texts.title_es, ("title_es",)),
            ("title", texts.title_en, ("title_en",)),
            (
                "description",
                "x" * (len(texts.body_es) + len(joined) + fixed["desc_es"]),
                ("body_es",),
            ),
            (
                "description",
                "x" * (len(texts.body_en) + len(joined) + fixed["desc_en"]),
                ("body_en",),
            ),
        ]
    else:
        total = len(texts.body_es) + len(texts.body_en) + len(" ".join(tags)) + fixed["caption"]
        checks.append(("caption", "x" * total, ("body_es", "body_en")))
    errors: list[str] = []
    invalid: set[str] = set()
    for field_name, value, fields in checks:
        try:
            validate_field(platform, field_name, value)  # type: ignore[arg-type]
        except ValueError as exc:
            errors.append(str(exc))
            invalid.update(fields)
    return errors, invalid


@router.post("/drafts/{draft_id}/texts/{platform}")
def edit_texts(
    request: Request,
    draft_id: str,
    platform: Platform,
    title_es: str = Form(""),
    title_en: str = Form(""),
    body_es: str = Form(""),
    body_en: str = Form(""),
    hashtags: str = Form(""),
):
    svc = svc_of(request)
    values = {"body_es": body_es.strip(), "body_en": body_en.strip(), "hashtags": hashtags}
    if platform is Platform.youtube:
        values |= {"title_es": title_es.strip(), "title_en": title_en.strip()}
    with svc.session_factory() as session:
        draft = session.get(Draft, draft_id)
        if draft is None:
            raise HTTPException(404)
        row = session.get(PlatformText, (draft_id, platform))
        pubs = pubs_of(session, draft_id)
        pub = next((p for p in pubs if p.platform == platform), None)
        locked = text_locked(pub)
        errors, invalid_fields = _validate_texts(svc, draft, platform, values)
        if locked:
            errors.append("Ya se subió: edita el texto en la plataforma.")
            invalid_fields.update({"title_es", "title_en", "body_es", "body_en", "hashtags"})
        if errors or row is None:
            view = platform_view(
                svc, session, draft, platform, pubs, paused_platforms(svc), values=values
            )
            return render(
                request,
                "partials/platform.html",
                422,
                p=view,
                draft_id=draft_id,
                errors=errors or ["No hay textos para esta plataforma."],
                invalid_fields=invalid_fields or {"body_es", "body_en"},
            )
        row.body_es, row.body_en = values["body_es"], values["body_en"]
        if platform is Platform.youtube:
            row.title_es, row.title_en = values["title_es"], values["title_en"]
        row.hashtags = normalize_hashtags(hashtags)
        row.edited_by_user = True
        record_event(session, draft_id, "texts_edited", {"platform": platform.value})
        session.commit()
        view = platform_view(svc, session, draft, platform, pubs, paused_platforms(svc))
    return render(
        request,
        "partials/platform.html",
        p=view,
        draft_id=draft_id,
        saved=True,
        errors=[],
        invalid_fields=set(),
    )
