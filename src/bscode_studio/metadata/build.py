"""Build per-platform titles, descriptions and captions from a PlatformTextDraft."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from bscode_studio.domain.enums import Platform
from bscode_studio.metadata.limits import LIMITS
from bscode_studio.storyboard.schema import PlatformTextDraft

DISCLOSURE = "Voz sintética (IA) · AI-generated voice"
SHORTS = " #Shorts"
ELLIPSIS = "…"


@dataclass
class YouTubeMeta:
    title_es: str
    description_es: str
    title_en: str
    description_en: str
    tags: list[str] = field(default_factory=list)
    category_id: str = "27"


def validate_field(platform: Platform, field_name: str, value: str | Sequence[str]) -> None:
    """Raise ValueError (with ``count/limit``) if ``value`` breaks the platform limit."""
    limits = LIMITS[platform]
    if field_name == "hashtags":
        count = len(value)
        lo, hi = limits["hashtags_min"], limits["hashtags_max"]
        if count > hi:
            raise ValueError(f"{platform.value} hashtags: {count}/{hi}")
        if count < lo:
            raise ValueError(f"{platform.value} hashtags: {count}/{lo} (minimum)")
        return
    if field_name not in limits or field_name in ("tags",) or field_name.startswith("hashtags"):
        raise ValueError(f"{platform.value} has no field {field_name!r}")
    count = len(value)
    if count > limits[field_name]:
        raise ValueError(f"{platform.value} {field_name}: {count}/{limits[field_name]}")


def _truncate(s: str, limit: int) -> str:
    if len(s) <= limit:
        return s
    return s[: max(limit - 1, 0)] + ELLIPSIS if limit > 0 else ""


def _footer(link_label: str, repo_url: str, handle: str, synthetic: bool) -> str:
    lines = [f"💻 {link_label}: {repo_url}", handle]
    if synthetic:
        lines.append(DISCLOSURE)
    return "\n".join(lines)


def build_caption(
    platform: Platform, t: PlatformTextDraft, repo_url: str, handle: str, synthetic: bool
) -> str:
    """Bilingual caption: ES, EN, repo link, handle, (disclosure), hashtags. Only ES is truncated.

    Fallback: if the fixed parts plus an empty ES body still exceed the limit, the EN body is
    truncated as a last resort (the link, handle, disclosure and hashtags are never touched).
    """
    limit = LIMITS[platform]["caption"]
    tags = " ".join(t.hashtags[: LIMITS[platform]["hashtags_max"]])
    tail = "\n\n" + _footer("Código / Code", repo_url, handle, synthetic) + "\n\n" + tags
    body_es, body_en = t.body_es, t.body_en
    if len(body_es) + len(body_en) + 2 + len(tail) > limit:
        budget_es = limit - len(body_en) - 2 - len(tail)
        if budget_es >= 0:
            body_es = _truncate(body_es, budget_es)
        else:  # documented fallback: even an empty ES body does not fit
            body_es = ""
            body_en = _truncate(body_en, limit - 2 - len(tail))
    return body_es + "\n\n" + body_en + tail


def _title(title: str) -> str:
    limit = LIMITS[Platform.youtube]["title"]
    with_tag = title + SHORTS
    return with_tag if len(with_tag) <= limit else _truncate(title, limit)


def _description(
    body: str, label: str, repo_url: str, handle: str, synthetic: bool, tags: str
) -> str:
    tail = "\n\n" + _footer(label, repo_url, handle, synthetic) + "\n\n" + tags
    budget = LIMITS[Platform.youtube]["description"] - len(tail)
    return _truncate(body, budget) + tail


def build_youtube(
    t: PlatformTextDraft,
    repo_url: str,
    handle: str,
    synthetic: bool,
    keywords: Sequence[str] = (),
) -> YouTubeMeta:
    hashtags = t.hashtags[: LIMITS[Platform.youtube]["hashtags_max"]]
    tag_line = " ".join(hashtags)
    candidates = [h.lstrip("#") for h in hashtags] + [k.strip().lstrip("#") for k in keywords]
    tags: list[str] = []
    seen: set[str] = set()
    for c in candidates:
        if c and c.lower() not in seen:
            seen.add(c.lower())
            tags.append(c)
    max_tags = LIMITS[Platform.youtube]["tags"]
    while tags and len(",".join(tags)) > max_tags:  # comma-joined is the stricter YouTube count
        tags.pop()
    return YouTubeMeta(
        title_es=_title(t.title_es),
        description_es=_description(t.body_es, "Código", repo_url, handle, synthetic, tag_line),
        title_en=_title(t.title_en),
        description_en=_description(t.body_en, "Code", repo_url, handle, synthetic, tag_line),
        tags=tags,
    )
