"""``custom`` beats: LLM HTML fragments pass a strict allowlist or are refused."""

from __future__ import annotations

import pytest

from bscode_studio.render.html.sanitize import UnsafeFragment, sanitize_fragment

OK = (
    '<div class="card" style="padding: 12px; animation: rise 0.5s ease 0.2s both">'
    '<span class="tag">Índice</span>'
    '<svg viewBox="0 0 10 10" width="40" height="40">'
    '<path d="M0 0 L10 10" stroke="#2f81f7" stroke-width="2" fill="none"/>'
    '<circle cx="5" cy="5" r="2"/></svg></div>'
)


def test_keeps_allowed_svg():
    out = sanitize_fragment(OK)
    assert "<svg" in out and "<path" in out and "<circle" in out
    assert 'viewBox="0 0 10 10"' in out
    assert "Índice" in out


@pytest.mark.parametrize(
    "bad",
    [
        "<script>alert(1)</script>",
        "<div><script>alert(1)</script></div>",
        '<img src="x.png">',
        '<a href="https://example.com">x</a>',
        "<iframe></iframe>",
        "<style>div{color:red}</style>",
        "<foreignObject></foreignObject>",
    ],
)
def test_rejects_disallowed_elements(bad):
    with pytest.raises(UnsafeFragment):
        sanitize_fragment(bad)


def test_rejects_script():
    with pytest.raises(UnsafeFragment):
        sanitize_fragment('<div class="a">x</div><script>fetch("//x")</script>')


@pytest.mark.parametrize(
    "attr", ['onclick="x()"', 'onload="x()"', 'href="#"', 'id="a"', 'src="x"', 'xlink:href="#a"']
)
def test_rejects_event_handler_and_unknown_attributes(attr):
    with pytest.raises(UnsafeFragment):
        sanitize_fragment(f"<div {attr}>x</div>")


def test_rejects_event_handler():
    with pytest.raises(UnsafeFragment):
        sanitize_fragment('<svg viewBox="0 0 1 1" onload="alert(1)"></svg>')


@pytest.mark.parametrize(
    "style",
    [
        "background: url(https://example.com/x.png)",
        "background-image: none",  # property not allowlisted
        "color: red; behavior: url(x.htc)",
        "width: expression(alert(1))",
        "color: \\72 ed",
        "color: blue; position: fixed",
    ],
)
def test_rejects_url_in_style(style):
    with pytest.raises(UnsafeFragment):
        sanitize_fragment(f'<div style="{style}">x</div>')


def test_rejects_import():
    with pytest.raises(UnsafeFragment):
        sanitize_fragment('<div style="@import url(x.css); color: blue">x</div>')


def test_rejects_comments_and_doctype():
    with pytest.raises(UnsafeFragment):
        sanitize_fragment("<!-- x --><div>x</div>")
    with pytest.raises(UnsafeFragment):
        sanitize_fragment("<!DOCTYPE html><div>x</div>")


def test_rejects_plain_text_and_python():
    with pytest.raises(UnsafeFragment):
        sanitize_fragment("from manim import *\n\ndef build(scene, duration): ...")
    with pytest.raises(UnsafeFragment):
        sanitize_fragment("   ")


def test_rejects_unbalanced_tags():
    with pytest.raises(UnsafeFragment):
        sanitize_fragment("<div><span>x</div>")


def test_rejects_oversized_fragment():
    with pytest.raises(UnsafeFragment):
        sanitize_fragment("<div>" + "x" * 20_000 + "</div>")


def test_text_and_attributes_are_reescaped():
    out = sanitize_fragment('<p class="a">1 &lt; 2 &amp; &quot;ok&quot;</p>')
    assert "1 &lt; 2 &amp;" in out
    assert "<script" not in sanitize_fragment("<p>&lt;script&gt;</p>")


def test_style_is_normalized():
    out = sanitize_fragment('<div style="COLOR: #fff ;  padding:4px;">x</div>')
    assert 'style="color: #fff; padding: 4px"' in out


def test_time_offset_shifts_animation_delays():
    html = (
        '<div style="animation: rise 0.5s ease 0.2s both, pop 1s both">a</div>'
        '<span style="animation-delay: 1.5s">b</span>'
    )
    out = sanitize_fragment(html, time_offset=10.0)
    assert "animation: rise 0.5s ease 10.2s both, pop 1s 10s both" in out
    assert "animation-delay: 11.5s" in out


def test_class_tokens_are_restricted():
    with pytest.raises(UnsafeFragment):
        sanitize_fragment('<div class="a&quot;b">x</div>')
    with pytest.raises(UnsafeFragment):
        sanitize_fragment('<div class="pill">x</div>')  # reserved for section pills


@pytest.mark.parametrize(
    ("style", "expected"),
    [
        (
            "animation: rise 0.5s cubic-bezier(.2,.8,.2,1) 1s both",
            "animation: rise 0.5s cubic-bezier(.2,.8,.2,1) 4s both",
        ),
        (
            "animation: rise 0.5s cubic-bezier(.2, .8, .2, 1) both, blink 1s steps(4, end) 2s",
            "animation: rise 0.5s 3s cubic-bezier(.2, .8, .2, 1) both, blink 1s steps(4, end) 5s",
        ),
    ],
)
def test_time_offset_keeps_timing_functions_with_commas(style, expected):
    out = sanitize_fragment(f'<div style="{style}">a</div>', time_offset=3.0)
    assert expected in out


@pytest.mark.parametrize(
    "style",
    [
        'background: image-set("file:///C:/Users/x.jpg" 1x)',
        "background: -webkit-image-set('https://example.com/x.png' 1x)",
        "background: cross-fade(50% , red, blue)",
        "background: element(#x)",
        "background: paint(worklet)",
        "background: src('x.png')",
        "filter: image(red)",
    ],
)
def test_rejects_css_functions_that_can_load_resources(style):
    with pytest.raises(UnsafeFragment, match="function"):
        sanitize_fragment(f'<div style="{style}">x</div>')


def test_keeps_drawing_css_functions():
    style = (
        "color: rgb(47, 129, 247); background: linear-gradient(90deg, #2f81f7, var(--accent2)); "
        "transform: translate(-50%, 0) rotate(3deg) scale(1.1); width: calc(100% - 12px); "
        "filter: drop-shadow(0 0 4px rgba(0, 0, 0, .4)) blur(1px)"
    )
    out = sanitize_fragment(f'<div style="{style}">x</div>')
    assert "linear-gradient(" in out and "drop-shadow(" in out and "calc(" in out
