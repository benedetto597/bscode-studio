"""Build one self-contained HTML document for a lyrics-as-code video."""

from __future__ import annotations

from functools import lru_cache
from importlib import resources
from typing import Any

from jinja2 import Environment, PackageLoader, StrictUndefined
from markupsafe import Markup

from bscode_studio.brand import Brand
from bscode_studio.brand_tokens import DEEP, css_tokens, font_faces, tint
from bscode_studio.lyrics.code import LyricsCode, Style
from bscode_studio.lyrics.fragment import Fragment
from bscode_studio.render.html.syntax import LANG_LABELS, tokenize_lines
from bscode_studio.render.html.textwidth import display_width
from bscode_studio.render.lyrics import HOOK, type_schedule

STATUS_CHIPS: dict[str, str] = {
    "sql": "✓ query OK",
    "python": "✓ ok",
    "javascript": "✓ 0 errors",
}

# Deterministic '+' ambient sparkles (no randomness, no wall clock).
_SPARKLES: tuple[dict[str, float | int], ...] = (
    {"x": 42, "y": 118, "size": 14, "delay": 0.0, "dur": 3.4},
    {"x": 462, "y": 134, "size": 12, "delay": 0.9, "dur": 4.1},
    {"x": 76, "y": 312, "size": 10, "delay": 1.7, "dur": 3.8},
    {"x": 452, "y": 388, "size": 13, "delay": 0.4, "dur": 4.5},
    {"x": 54, "y": 592, "size": 12, "delay": 2.1, "dur": 3.6},
    {"x": 464, "y": 644, "size": 11, "delay": 1.2, "dur": 4.0},
    {"x": 108, "y": 816, "size": 10, "delay": 0.6, "dur": 4.3},
    {"x": 416, "y": 844, "size": 13, "delay": 1.8, "dur": 3.5},
)


@lru_cache(maxsize=1)
def _jinja_env() -> Environment:
    return Environment(
        loader=PackageLoader("bscode_studio.render.html", "templates"),
        autoescape=True,
        undefined=StrictUndefined,
    )


@lru_cache(maxsize=4)
def _static_text(name: str) -> str:
    return (
        resources.files("bscode_studio.render.html")
        .joinpath("static", name)
        .read_text(encoding="utf-8")
    )


def _hex_rgb(color: str) -> str:
    r = int(color[1:3], 16)
    g = int(color[3:5], 16)
    b = int(color[5:7], 16)
    return f"{r}, {g}, {b}"


def _token_cls(cls: str) -> str:
    if cls.startswith("b-"):
        return "ly-" + cls[2:]
    return "ly-tok"


def _type_anim(start: float, end: float, chars: int) -> str:
    dur = end - start
    if chars <= 0 or dur <= 0.001:
        return f"type 0.001s steps(1, start) {start:.4f}s both"
    return f"type {dur:.4f}s steps({chars}, end) {start:.4f}s both"


def build_lyrics_document(
    code: LyricsCode,
    fragment: Fragment,
    style: Style,
    *,
    artist: str,
    title: str,
    language: str,
    handle: str,
    brand: Brand,
    fps: int,
) -> str:
    """Render a self-contained HTML document for a lyrics-as-code video."""
    sched = type_schedule(code, fragment)
    source = "\n".join(line.code for line in code.lines)
    token_rows = tokenize_lines(source, code.language)
    while len(token_rows) < len(code.lines):
        token_rows.append([])

    frames = max(int(round(fragment.duration * fps)), fps)
    total_duration = max(frames / fps, 0.1)

    n_lines = len(code.lines)
    if n_lines >= 14:
        density = "ly-dense"
    elif n_lines >= 11:
        density = "ly-med"
    else:
        density = ""

    lines: list[dict[str, Any]] = []
    for idx, (code_line, tokens, (s, e)) in enumerate(
        zip(code.lines, token_rows, sched, strict=True)
    ):
        raw = code_line.code
        chars = display_width(raw)
        is_last = idx == n_lines - 1
        next_s = sched[idx + 1][0] if not is_last else None

        row_anim = f"fadeIn 0.001s steps(1, start) {s:.4f}s both"
        if next_s is not None:
            row_anim += f", ly-dim 0.24s ease-out {next_s:.4f}s forwards"

        glow_anim = f"ly-glow-in 0.22s var(--ease) {s:.4f}s both"
        if next_s is not None:
            glow_anim += f", ly-glow-out 0.22s ease-out {next_s:.4f}s forwards"

        gutter_anim = f"ly-gutter-on 0.001s steps(1, start) {s:.4f}s both"
        if next_s is not None:
            gutter_anim += f", ly-gutter-off 0.24s ease-out {next_s:.4f}s forwards"

        if next_s is not None:
            caret_anim = (
                f"ly-caret-on 0.001s steps(1, start) {s:.4f}s both, "
                f"ly-caret-off 0.001s steps(1, start) {next_s:.4f}s forwards"
            )
        else:
            caret_anim = (
                f"ly-caret-on 0.001s steps(1, start) {s:.4f}s both, "
                f"blink 0.65s steps(1) {e:.4f}s 3 forwards"
            )

        mapped_tokens = [{"text": tok.text, "cls": _token_cls(tok.cls)} for tok in tokens]
        lines.append(
            {
                "number": idx + 1,
                "start": f"{s:.3f}",
                "end": f"{e:.3f}",
                "chars": chars,
                "tokens": mapped_tokens,
                "row_anim": row_anim,
                "glow_anim": glow_anim,
                "gutter_anim": gutter_anim,
                "type_anim": _type_anim(s, e, chars),
                "caret_anim": caret_anim,
            }
        )

    max_end = max((e for _, e in sched), default=0.0)
    # Safety net: the chip is always on screen for its last half second at least.
    chip_start = max(0.0, min(max_end + 0.25, total_duration - 0.6))
    chip_anim = f"pop 0.28s var(--spring) {chip_start:.4f}s both"
    chip_text = STATUS_CHIPS[code.language]

    lang = "en" if language.lower().startswith("en") else "es"
    hook = HOOK[lang][code.language]
    normalized_handle = handle if handle.startswith("@") else f"@{handle}"

    surface = tint(brand.bg, brand.fg, 0.06)
    rgb_tokens_css = (
        ":root {\n"
        f"  --accent-rgb: {_hex_rgb(brand.accent)};\n"
        f"  --accent-2-rgb: {_hex_rgb(brand.accent2)};\n"
        f"  --warn-rgb: {_hex_rgb(brand.warn)};\n"
        f"  --fg-rgb: {_hex_rgb(brand.fg)};\n"
        f"  --deep-rgb: {_hex_rgb(DEEP)};\n"
        f"  --surface-rgb: {_hex_rgb(surface)};\n"
        "}\n"
    )

    template = _jinja_env().get_template("lyrics.html.j2")
    return template.render(
        doc_lang=lang,
        font_faces_css=Markup(font_faces(brand, "fonts")),
        tokens_css=Markup(css_tokens(brand)),
        rgb_tokens_css=Markup(rgb_tokens_css),
        base_css=Markup(_static_text("base.css")),
        lyrics_css=Markup(_static_text("lyrics.css")),
        runtime_js=Markup(_static_text("runtime.js")),
        total_duration=total_duration,
        sparkles=_SPARKLES,
        style=style,
        density=density,
        artist=artist,
        title=title,
        hook=hook,
        filename=code.filename,
        lang_label=LANG_LABELS[code.language],
        console_label="query console" if code.language == "sql" else f"{code.language} console",
        lines=lines,
        chip_text=chip_text,
        chip_anim=chip_anim,
        handle=normalized_handle,
    )
