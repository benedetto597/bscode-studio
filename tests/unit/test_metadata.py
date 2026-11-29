import pytest

from bscode_studio.domain.enums import Platform
from bscode_studio.metadata import LIMITS
from bscode_studio.metadata.build import (
    DISCLOSURE,
    build_caption,
    build_youtube,
    validate_field,
)
from bscode_studio.storyboard.schema import PlatformTextDraft

URL = "https://github.com/x/y"
H = "@bscode9711"
T = PlatformTextDraft(
    title_es="Qué es un índice",
    title_en="What is an index",
    body_es="Un índice acelera las búsquedas en tu base de datos.",
    body_en="An index speeds up lookups in your database.",
    hashtags=["#sql", "#python", "#datos", "#dev", "#tips"],
)


def test_caption_layout_and_order():
    c = build_caption(Platform.instagram, T, "https://github.com/x/y", "@bscode9711", False)
    es, en, link = (
        c.index(T.body_es[:20]),
        c.index(T.body_en[:20]),
        c.index("https://github.com/x/y"),
    )
    assert es < en < link and c.count("#") <= 5
    assert c.index(H) > link and c.endswith("#sql #python #datos #dev #tips")
    assert DISCLOSURE not in c


def test_caption_disclosure_when_synthetic():
    assert DISCLOSURE in build_caption(Platform.facebook, T, URL, H, True)


def test_hashtags_capped_at_platform_max():
    t = T.model_copy(update={"hashtags": [f"#t{i}" for i in range(5)]})
    assert build_caption(Platform.tiktok, t, URL, H, False).count("#") == 5
    assert LIMITS[Platform.instagram]["hashtags_max"] == 5


def test_long_es_body_is_truncated_never_en_or_link():
    t = T.model_copy(update={"body_es": "á" * 5000})
    c = build_caption(Platform.tiktok, t, URL, H, False)
    assert len(c) <= 2200 and T.body_en in c and URL in c and "…" in c


def test_fallback_truncates_en_when_even_empty_es_cannot_fit():
    t = T.model_copy(update={"body_en": "b" * 5000})
    c = build_caption(Platform.instagram, t, URL, H, True)
    assert len(c) <= 2200 and URL in c and DISCLOSURE in c and "…" in c


def test_emoji_counted_as_code_points():
    with pytest.raises(ValueError):
        validate_field(Platform.youtube, "title", "🚀" * 101)
    validate_field(Platform.youtube, "title", "🚀" * 100)


def test_validate_error_has_count_and_limit():
    with pytest.raises(ValueError, match=r"2201/2200"):
        validate_field(Platform.instagram, "caption", "a" * 2201)
    with pytest.raises(ValueError, match=r"6/5"):
        validate_field(Platform.tiktok, "hashtags", ["#a"] * 6)
    with pytest.raises(ValueError, match=r"2/3"):
        validate_field(Platform.tiktok, "hashtags", ["#a"] * 2)
    with pytest.raises(ValueError):
        validate_field(Platform.youtube, "caption", "x")


def test_youtube_meta():
    m = build_youtube(T, URL, H, synthetic=True)
    assert len(m.title_es) <= 100 and m.title_es.endswith("#Shorts")
    assert m.title_en.endswith("#Shorts")
    assert URL in m.description_es and URL in m.description_en and DISCLOSURE in m.description_es
    assert "Código" in m.description_es and "Code:" in m.description_en
    assert sum(len(x) for x in m.tags) <= 500 and m.category_id == "27"
    assert "sql" in m.tags and not any(x.startswith("#") for x in m.tags)


def test_shorts_tag_dropped_if_title_too_long():
    m = build_youtube(T.model_copy(update={"title_es": "x" * 99}), URL, H, False)
    assert len(m.title_es) <= 100 and not m.title_es.endswith("#Shorts")
    m2 = build_youtube(T.model_copy(update={"title_es": "x" * 150}), URL, H, False)
    assert len(m2.title_es) == 100


def test_tags_trimmed_from_end_to_500():
    kw = [f"keyword-number-{i:03d}" for i in range(60)]
    m = build_youtube(T, URL, H, False, keywords=kw)
    assert len(",".join(m.tags)) <= 500
    assert m.tags[:5] == ["sql", "python", "datos", "dev", "tips"]


def test_youtube_description_limit():
    m = build_youtube(T.model_copy(update={"body_es": "z" * 9000}), URL, H, False)
    assert len(m.description_es) <= 5000 and URL in m.description_es
