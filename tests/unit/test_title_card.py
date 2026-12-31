"""Unit tests for Inter Bold display sizing and title_card serif closing line."""

from __future__ import annotations

from html.parser import HTMLParser
from typing import Any

import pytest

from bscode_studio.brand import Brand
from bscode_studio.render.html.document import build_document
from bscode_studio.render.html.kinds_a import _display_size, plan_title_card
from bscode_studio.render.html.textwidth import display_width
from bscode_studio.storyboard.schema import Beat, Storyboard


def _title_beat(
    params: dict[str, Any],
    *,
    on_screen_text: str = "Texto en pantalla",
) -> Beat:
    return Beat.model_validate(
        {
            "id": "b1",
            "kind": "title_card",
            "params": params,
            "narration_es": "uno dos tres",
            "narration_en": "one two three",
            "on_screen_text": on_screen_text,
            "est_seconds": 3.0,
        }
    )


class _ClassTextCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._stack: list[set[str]] = []
        self.by_class: dict[str, list[str]] = {}
        self.seen_classes: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        cls_attr = dict(attrs).get("class") or ""
        classes = set(cls_attr.split())
        self._stack.append(classes)
        self.seen_classes |= classes

    def handle_endtag(self, tag: str) -> None:
        if self._stack:
            self._stack.pop()

    def handle_data(self, data: str) -> None:
        text = data.strip()
        if not text or not self._stack:
            return
        for cls in self._stack[-1]:
            self.by_class.setdefault(cls, []).append(text)


def _collect_classes(html: str) -> _ClassTextCollector:
    parser = _ClassTextCollector()
    parser.feed(html)
    return parser


def test_title_card_post_becomes_serif_line() -> None:
    beat = _title_beat(
        {
            "text": "¿Cómo ordena datos una computadora?",
            "emphasis": ["ordena"],
        },
        on_screen_text="¿Cómo ordena una computadora?",
    )
    ctx = plan_title_card(beat, start=0.0, duration=3.0, fps=30)
    assert ctx["pre"] == "¿Cómo"
    assert ctx["keyword"] == "ordena"
    assert ctx["post"] == "datos una computadora?"
    assert ctx["subline"] is None
    assert ctx["step_post"] is not None
    assert ctx["step_subline"] is None
    assert 36 <= ctx["post_size"] <= 48
    assert ctx["post_size"] * 0.48 * display_width(ctx["post"]) <= 468


@pytest.mark.parametrize(
    ("text", "emphasis", "keyword", "post"),
    [
        ("¿Cómo ordena una GPU?", "GPU", "GPU?", ""),
        ("¿Qué une listas, árboles y grafos?", "listas", "listas,", "árboles y grafos?"),
        ("¿Por qué Python... es lento?", "Python", "Python...", "es lento?"),
    ],
)
def test_title_card_post_never_starts_with_punctuation(
    text: str, emphasis: str, keyword: str, post: str
) -> None:
    """Punctuation right after the keyword stays with it: the orange line is never a bare
    '?' or a line that opens with a comma."""
    beat = _title_beat({"text": text, "emphasis": [emphasis]}, on_screen_text=text)
    ctx = plan_title_card(beat, start=0.0, duration=3.0, fps=30)
    assert ctx["keyword"] == keyword
    assert ctx["post"] == post
    assert (ctx["step_post"] is None) == (post == "")


@pytest.mark.parametrize(
    ("text", "emphasis", "pre", "keyword"),
    [
        ("¿IA gigante en tu escritorio?", "IA gigante", "", "¿IA gigante"),
        ("¡Python vuela!", "Python", "", "¡Python"),
        ("Un truco: ¿SQL o pandas?", "SQL", "Un truco:", "¿SQL"),
        ("Ordenar (rápido) en vivo", "rápido", "Ordenar", "(rápido)"),
        ("¿Cómo ordena una GPU?", "ordena", "¿Cómo", "ordena"),
    ],
)
def test_title_card_opening_mark_stays_with_the_keyword(
    text: str, emphasis: str, pre: str, keyword: str
) -> None:
    """The line above the keyword is never a bare '¿' nor ends in one."""
    beat = _title_beat({"text": text, "emphasis": [emphasis]}, on_screen_text=text)
    ctx = plan_title_card(beat, start=0.0, duration=3.0, fps=30)
    assert ctx["pre"] == pre
    assert ctx["keyword"] == keyword
    # The mark takes room too: the line still fits the zone.
    assert ctx["keyword_size"] * 0.62 * display_width(keyword) <= 468


def test_title_card_subline_only_without_post() -> None:
    beat = _title_beat(
        {
            "text": "Aprende SQL",
            "emphasis": ["SQL"],
        },
        on_screen_text="Consultas en 30 s",
    )
    ctx = plan_title_card(beat, start=0.0, duration=3.0, fps=30)
    assert ctx["post"] == ""
    assert ctx["subline"] == "Consultas en 30 s"
    assert ctx["step_post"] is None
    assert ctx["step_subline"] is not None


def test_title_card_post_size_shrinks_for_long_closing_line() -> None:
    short = _title_beat(
        {"text": "¿Cómo funciona bitcoin sin un banco?", "emphasis": ["bitcoin"]},
        on_screen_text="Texto",
    )
    assert plan_title_card(short, start=0.0, duration=3.0, fps=30)["post_size"] >= 44

    long_post = "datos una computadora en menos de un seg"
    assert len(long_post) == 40
    beat = _title_beat(
        {"text": f"¿Cómo ordena {long_post}", "emphasis": ["ordena"]},
        on_screen_text="Texto",
    )
    ctx = plan_title_card(beat, start=0.0, duration=3.0, fps=30)
    assert ctx["post"] == long_post
    assert ctx["post_size"] == 34


@pytest.mark.parametrize("word", ["bitcoin", "ordena", "PostgreSQL", "Kubernetes", "API"])
def test_display_size_fits_inter_bold(word: str) -> None:
    size = _display_size(word)
    assert size * 0.62 * display_width(word) <= 468
    assert size >= 44


def test_title_card_rendered_html_puts_post_in_tc_post() -> None:
    beat = _title_beat(
        {
            "text": "¿Cómo ordena datos una computadora?",
            "emphasis": ["ordena"],
        },
        on_screen_text="¿Cómo ordena una computadora?",
    )
    sb = Storyboard.model_construct(beats=[beat], accent="blue")
    html = build_document(sb, [3.0], Brand(), fps=30)
    collected = _collect_classes(html)
    assert "datos una computadora?" in collected.by_class.get("tc-post", [])
    assert "datos una computadora?" not in collected.by_class.get("tc-affix", [])
    assert "¿Cómo" in collected.by_class.get("tc-affix", [])
    assert "tc-serif" not in collected.seen_classes


def test_title_card_rendered_html_omits_empty_post_and_affix() -> None:
    beat_end = _title_beat(
        {"text": "Aprende SQL", "emphasis": ["SQL"]},
        on_screen_text="Consultas en 30 s",
    )
    html_end = build_document(
        Storyboard.model_construct(beats=[beat_end], accent="blue"), [3.0], Brand(), fps=30
    )
    c_end = _collect_classes(html_end)
    assert "tc-post" not in c_end.seen_classes
    assert "Consultas en 30 s" in c_end.by_class.get("tc-serif", [])

    beat_plain = _title_beat({"text": "Async"}, on_screen_text="Async")
    html_plain = build_document(
        Storyboard.model_construct(beats=[beat_plain], accent="blue"), [3.0], Brand(), fps=30
    )
    c_plain = _collect_classes(html_plain)
    assert "tc-post" not in c_plain.seen_classes
    assert "tc-affix" not in c_plain.seen_classes


def test_a_whole_sentence_as_title_takes_more_lines_instead_of_leaving_the_frame() -> None:
    text = "¿Cómo vuelve un archivo que ya borraste?"  # its emphasis was not in the sentence
    beat = _title_beat({"text": text, "emphasis": ["Archivo borrado"]}, on_screen_text="Texto")
    ctx = plan_title_card(beat, start=0.0, duration=3.0, fps=30)
    assert ctx["keyword"] == text and ctx["wraps"]
    assert ctx["keyword_size"] * 0.62 * display_width("archivo") <= 468
    short = _title_beat({"text": "Índices en SQL", "emphasis": []}, on_screen_text="Texto")
    assert not plan_title_card(short, start=0.0, duration=3.0, fps=30)["wraps"]
