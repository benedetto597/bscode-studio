"""Import external footage + script as a normal factory draft awaiting voice."""

from __future__ import annotations

import re
import shutil
import unicodedata
from pathlib import Path

from bscode_studio.db.models import Draft, PlatformText
from bscode_studio.db.session import record_event
from bscode_studio.domain.enums import DraftState, Platform
from bscode_studio.ideas.local import add_local_idea, set_local_status
from bscode_studio.metadata.build import build_caption, build_youtube, validate_field
from bscode_studio.metadata.limits import LIMITS
from bscode_studio.pipeline.batch import fail_draft, short_error
from bscode_studio.pipeline.services import (
    FOOTAGE,
    PREVIEW,
    STORYBOARD,
    Services,
    claim_draft,
    write_json,
)
from bscode_studio.render.footage import FootageError, normalize_footage, probe_video
from bscode_studio.storyboard.schema import (
    MAX_BEATS,
    MAX_ON_SCREEN_WORDS,
    MIN_BEATS,
    Beat,
    PlatformTextDraft,
    Storyboard,
    count_words,
    estimate_seconds,
)

_ELLIPSIS = "…"
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+")
_WORD_RE = re.compile(r"[0-9A-Za-zÀ-ÖØ-öø-ÿ]+")
_STOPWORDS = frozenset(
    {
        "de",
        "del",
        "el",
        "la",
        "las",
        "los",
        "un",
        "una",
        "unos",
        "unas",
        "en",
        "con",
        "por",
        "para",
        "que",
        "como",
        "sin",
        "sobre",
        "pero",
        "mas",
        "más",
        "esto",
        "esta",
        "este",
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "your",
        "into",
        "how",
    }
)
_DEFAULT_KEYWORDS = ("bscode", "demo", "software")
_DEFAULT_TAGS = ("bscode", "demo", "dev", "tech")


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: max(limit - 1, 0)] + _ELLIPSIS if limit > 0 else ""


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _merge_down(chunks: list[str], target: int) -> list[str]:
    """Greedily merge the shortest adjacent pair until ``len(chunks) <= target``."""
    items = list(chunks)
    while len(items) > target:
        idx = min(
            range(len(items) - 1),
            key=lambda i: count_words(items[i]) + count_words(items[i + 1]),
        )
        items[idx] = f"{items[idx]} {items[idx + 1]}"
        del items[idx + 1]
    return items


def split_script_into_beats(script_text: str) -> list[str]:
    """Split script text into 1-8 beats (targeting 4-8) by blank lines or sentences."""
    normalized = script_text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if count_words(normalized) == 0:
        raise FootageError("script file is empty")

    paragraphs = [_collapse(p) for p in re.split(r"\n\s*\n+", normalized) if count_words(p) > 0]
    if len(paragraphs) > MAX_BEATS:
        return _merge_down(paragraphs, MAX_BEATS)
    if len(paragraphs) >= MIN_BEATS:
        return paragraphs

    sentences: list[str] = []
    for para in paragraphs:
        for part in _SENTENCE_SPLIT_RE.split(para):
            cleaned = _collapse(part)
            if count_words(cleaned) > 0:
                sentences.append(cleaned)
    if len(sentences) > len(paragraphs):
        return _merge_down(sentences, MAX_BEATS) if len(sentences) > MAX_BEATS else sentences
    return paragraphs


def _on_screen_text(narration: str) -> str:
    """Extract up to ``MAX_ON_SCREEN_WORDS`` words for beat display."""
    picked: list[str] = []
    words = 0
    for tok in narration.split():
        has_alnum = any(ch.isalnum() for ch in tok)
        if has_alnum and words >= MAX_ON_SCREEN_WORDS:
            break
        picked.append(tok)
        if has_alnum:
            words += 1
    return " ".join(picked).rstrip(",;:")


def _extract_keywords(title: str, content_line: str, script_text: str) -> list[str]:
    seen: set[str] = set()
    keywords: list[str] = []

    def add(raw: str) -> None:
        term = raw.strip().lower()
        if len(term) < 2 or term in _STOPWORDS or term in seen:
            return
        seen.add(term)
        keywords.append(term)

    add(content_line)
    for source in (title, script_text):
        for match in _WORD_RE.findall(source):
            add(match)
            if len(keywords) >= 8:
                return keywords
    for fallback in _DEFAULT_KEYWORDS:
        if len(keywords) >= 3:
            break
        add(fallback)
    return keywords[:8]


def _to_hashtag(term: str) -> str:
    ascii_term = unicodedata.normalize("NFKD", term).encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^a-z0-9]+", "", ascii_term.lower())
    return f"#{cleaned}" if cleaned else ""


def _platform_hashtags(platform: Platform, content_line: str, keywords: list[str]) -> list[str]:
    tags: list[str] = []
    seen: set[str] = set()

    def add(raw: str) -> None:
        tag = _to_hashtag(raw)
        if tag and tag not in seen:
            seen.add(tag)
            tags.append(tag)

    if platform is Platform.youtube:
        add("shorts")
    add(content_line)
    for kw in keywords:
        add(kw)
    for fallback in _DEFAULT_TAGS:
        add(fallback)
    return tags[:4]


def build_footage_storyboard(
    title: str,
    script_text: str,
    *,
    content_line: str = "productos",
    language: str = "es",
    repo_url: str | None = None,
    default_repo_url: str = "https://github.com/benedetto597",
    handle: str = "@bscodedev",
    footage_filename: str = FOOTAGE,
) -> Storyboard:
    """Build a validated footage ``Storyboard`` and per-platform metadata from a script."""
    clean_title = _collapse(title)
    if not clean_title:
        raise FootageError("title cannot be empty")

    chunks = split_script_into_beats(script_text)
    beats = [
        Beat(
            id=f"b{idx}",
            kind="footage",
            params={"path": footage_filename},
            narration_es=chunk,
            narration_en=chunk,
            on_screen_text=_on_screen_text(chunk),
            est_seconds=round(estimate_seconds(chunk), 2),
        )
        for idx, chunk in enumerate(chunks, start=1)
    ]

    keywords = _extract_keywords(clean_title, content_line, script_text)
    effective_repo = repo_url or default_repo_url
    short_title = _truncate(clean_title, LIMITS[Platform.youtube]["title"])
    script_caption = "\n\n".join(chunks)
    other_body = _truncate(clean_title, 200)

    platform_tags = {p: _platform_hashtags(p, content_line, keywords) for p in Platform}
    caption_platforms = (Platform.instagram, Platform.facebook, Platform.tiktok)
    overhead = max(
        len(
            build_caption(
                p,
                PlatformTextDraft.model_construct(
                    title_es="",
                    title_en="",
                    body_es="",
                    body_en=other_body,
                    hashtags=platform_tags[p],
                ),
                effective_repo,
                handle,
                False,
            )
        )
        for p in caption_platforms
    )
    body_budget = max(0, min(LIMITS[p]["caption"] for p in caption_platforms) - overhead)
    main_body = _truncate(script_caption, body_budget)
    is_en = language.strip().lower().startswith("en")
    body_es, body_en = (other_body, main_body) if is_en else (main_body, other_body)

    platform_texts: dict[Platform, PlatformTextDraft] = {}
    for platform in Platform:
        draft_text = PlatformTextDraft(
            title_es=short_title,
            title_en=short_title,
            body_es=body_es,
            body_en=body_en,
            hashtags=platform_tags[platform],
        )
        validate_field(platform, "hashtags", draft_text.hashtags)
        if platform is Platform.youtube:
            yt = build_youtube(draft_text, effective_repo, handle, False, keywords)
            validate_field(platform, "title", yt.title_es)
            validate_field(platform, "title", yt.title_en)
            validate_field(platform, "description", yt.description_es)
            validate_field(platform, "description", yt.description_en)
        else:
            caption = build_caption(platform, draft_text, effective_repo, handle, False)
            validate_field(platform, "caption", caption)
        platform_texts[platform] = draft_text

    return Storyboard(
        title_es=clean_title,
        title_en=clean_title,
        hook_es=_truncate(chunks[0], 160),
        summary_en=_truncate(chunks[0], 200) if is_en else clean_title,
        keywords=keywords,
        audio_rights="none",
        repo_url=repo_url,
        footage_path=footage_filename,
        beats=beats,
        example=None,
        platform_texts=platform_texts,
    )


def import_footage_draft(
    svc: Services,
    video: Path,
    title: str,
    script: Path,
    *,
    content_line: str = "productos",
    language: str = "es",
    repo_url: str | None = None,
) -> str:
    """Validate and import external footage + script into a draft ready for voice recording."""
    video = Path(video)
    script = Path(script)
    info = probe_video(video)
    if not script.is_file():
        raise FootageError(f"script file not found: {script}")
    script_text = script.read_text(encoding="utf-8")

    sb = build_footage_storyboard(
        title,
        script_text,
        content_line=content_line,
        language=language,
        repo_url=repo_url,
        default_repo_url=svc.settings.default_repo_url,
        handle=svc.settings.handle,
        footage_filename=FOOTAGE,
    )

    with svc.session_factory() as session:
        idea = add_local_idea(
            session,
            sb.title_es,
            sb.keywords,
            content_line=content_line,
            language=language,
        )
        set_local_status(session, idea.id, "selected")
        draft = Draft(
            idea_id=idea.id,
            idea_source="manual",
            content_line=content_line,
            state=DraftState.authoring,
            storyboard_json=sb.model_dump_json(),
            author_used="footage",
            audio_rights=sb.audio_rights,
            repo_url=repo_url,
        )
        session.add(draft)
        session.flush()
        for platform, text in sb.platform_texts.items():
            session.add(
                PlatformText(
                    draft_id=draft.id,
                    platform=platform,
                    title_es=text.title_es,
                    title_en=text.title_en,
                    body_es=text.body_es,
                    body_en=text.body_en,
                    hashtags=list(text.hashtags),
                )
            )
        record_event(
            session,
            draft.id,
            "idea",
            {"title_hint": sb.title_es, "keywords": sb.keywords, "language": language},
        )
        session.commit()
        draft_id = draft.id

    mdir = svc.media_dir(draft_id)
    mdir.mkdir(parents=True, exist_ok=True)
    try:
        raw_ext = video.suffix.lower() or ".mp4"
        raw_copy = mdir / f"footage_raw{raw_ext}"
        shutil.copy2(video, raw_copy)
        normalized = normalize_footage(raw_copy, mdir / FOOTAGE, svc.brand)
        shutil.copy2(normalized, mdir / PREVIEW)
        write_json(mdir / STORYBOARD, sb.model_dump(mode="json"))
    except Exception as exc:
        fail_draft(svc, draft_id, f"footage import failed: {short_error(exc)}")
        raise

    with svc.session_factory() as session:
        if claim_draft(session, draft_id, [DraftState.authoring], DraftState.awaiting_voice):
            record_event(
                session,
                draft_id,
                "imported_footage",
                {
                    "source": video.name,
                    "duration": round(info.duration, 2),
                    "width": info.width,
                    "height": info.height,
                },
            )
            session.commit()

    return draft_id
