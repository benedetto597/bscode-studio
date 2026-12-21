"""Cover HTML: brand tokens, glowing emphasis keyword, section pill, escaping."""

from __future__ import annotations

from pathlib import Path

from bscode_studio.brand import DEFAULT_BRAND_DIR, load_brand
from bscode_studio.thumbnail.render import build_cover_html, split_emphasis

BRAND = load_brand(DEFAULT_BRAND_DIR / "brand.toml")
FRAME = Path("frame.png")


def _html(title, **kw):
    return build_cover_html(title, FRAME, BRAND, DEFAULT_BRAND_DIR, **kw)


def test_split_emphasis_is_case_and_accent_insensitive():
    assert split_emphasis("Qué es un ÍNDICE en SQL", "indice") == (
        "Qué es un ",
        "ÍNDICE",
        " en SQL",
    )
    assert split_emphasis("Two Pointers", "pointers") == ("Two ", "Pointers", "")


def test_split_emphasis_whole_words_only():
    assert split_emphasis("Indexing in SQL", "index") is None
    assert split_emphasis("Async", None) is None
    assert split_emphasis("Async", "  ") is None


def test_cover_uses_brand_tokens_and_fonts():
    html = _html("Joins en SQL")
    assert "--accent: #2f81f7" in html
    assert "Inter-Bold.ttf" in html
    assert "logo.png" in html
    assert BRAND.handle in html


def test_cover_marks_emphasis_keyword():
    html = _html("Qué es un índice en SQL", emphasis="índice")
    assert '<span class="kw">índice</span>' in html


def test_cover_closing_phrase_is_serif():
    html = _html("¿Cómo ordena datos?", emphasis="ordena")
    assert '<span class="kw">ordena</span>' in html
    assert '<div class="post">datos?</div>' in html
    assert "Anton" not in html
    # When emphasis is at the end (no closing phrase), no empty .post element is rendered.
    end_html = _html("Two Pointers", emphasis="pointers")
    assert 'class="post"' not in end_html


def test_cover_closing_line_never_starts_with_punctuation():
    gpu = _html("¿Cómo ordena una GPU?", emphasis="GPU")
    assert '<span class="kw">GPU?</span>' in gpu
    assert 'class="post"' not in gpu
    lists = _html("¿Qué une listas, árboles y grafos?", emphasis="listas")
    assert '<span class="kw">listas,</span>' in lists
    assert '<div class="post">árboles y grafos?</div>' in lists


def test_cover_without_emphasis_has_no_keyword_span():
    html = _html("Qué es un índice en SQL", emphasis="tabla")
    assert 'class="kw"' not in html
    assert "Qué es un índice en SQL" in html


def test_cover_section_pill_is_optional_and_escaped():
    assert 'class="pill"' not in _html("Async")
    html = _html("Async", section="<b>Bases</b>")
    assert 'class="pill"' in html
    assert "&lt;b&gt;Bases&lt;/b&gt;" in html
    assert "<b>Bases" not in html


def test_cover_escapes_title():
    html = _html("Qué es un <índice>", emphasis="<índice>")
    assert "<índice>" not in html
    assert "&lt;índice&gt;" in html


def test_cover_hints_pick_emphasis_found_in_title_and_first_section():
    import json
    from importlib import resources

    from bscode_studio.pipeline.services import load_storyboard
    from bscode_studio.pipeline.voice_job import _cover_hints

    raw = json.loads(
        resources.files("bscode_studio.authoring")
        .joinpath("fake_storyboard.json")
        .read_text("utf-8")
    )
    raw["title_es"] = "Qué es un índice en SQL"
    raw["beats"][0]["kind"] = "title_card"
    raw["beats"][0]["params"] = {"text": "Índices", "emphasis": ["tabla", "índice"]}
    for b in raw["beats"]:
        b.pop("section", None)
    raw["beats"][1]["section"] = "Bases"
    assert _cover_hints(load_storyboard(json.dumps(raw))) == ("índice", "Bases")
