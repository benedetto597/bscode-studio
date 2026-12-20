"""Build one self-contained HTML document for a storyboard video."""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
from importlib import resources
from typing import Any

from jinja2 import Environment, PackageLoader, StrictUndefined
from markupsafe import Markup

from bscode_studio.brand import Brand
from bscode_studio.brand_tokens import DEEP, accent_hex, css_tokens, font_faces, tint
from bscode_studio.render.html import kinds as kinds_mod
from bscode_studio.render.html.sanitize import UnsafeFragment, sanitize_fragment
from bscode_studio.storyboard.fallback import keyword_fallback
from bscode_studio.storyboard.schema import Beat, Storyboard
from bscode_studio.voice.transcribe import Word

EXIT_SECONDS = 0.30
CUSTOM_TEMPLATE = "kinds/custom.html.j2"

# Deterministic '+' ambient sparkles (no Math.random, no wall clock).
_SPARKLES: tuple[dict[str, float | int], ...] = (
    {"x": 44, "y": 148, "size": 14, "delay": 0.0, "dur": 3.4},
    {"x": 456, "y": 132, "size": 12, "delay": 0.9, "dur": 4.1},
    {"x": 86, "y": 330, "size": 10, "delay": 1.7, "dur": 3.8},
    {"x": 442, "y": 364, "size": 14, "delay": 0.4, "dur": 4.5},
    {"x": 58, "y": 510, "size": 12, "delay": 2.1, "dur": 3.6},
    {"x": 468, "y": 538, "size": 11, "delay": 1.2, "dur": 4.0},
    {"x": 118, "y": 690, "size": 10, "delay": 0.6, "dur": 4.3},
    {"x": 412, "y": 732, "size": 13, "delay": 1.8, "dur": 3.5},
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


@lru_cache(maxsize=1)
def _kind_css() -> str:
    """``static/kinds/*.css`` in name order: one stylesheet per kinds group."""
    folder = resources.files("bscode_studio.render.html").joinpath("static", "kinds")
    files = sorted((f for f in folder.iterdir() if f.name.endswith(".css")), key=lambda f: f.name)
    return "\n".join(f.read_text(encoding="utf-8") for f in files)


def _hex_rgb(color: str) -> str:
    r = int(color[1:3], 16)
    g = int(color[3:5], 16)
    b = int(color[5:7], 16)
    return f"{r}, {g}, {b}"


def _first_section_label(beat: Beat) -> str:
    sec = getattr(beat, "section", None)
    if isinstance(sec, str) and sec.strip():
        return sec.strip()
    if beat.kind == "title_card":
        emphasis = getattr(beat.typed_params, "emphasis", None)
        if not emphasis:
            emphasis = beat.params.get("emphasis")
        if emphasis:
            first = str(emphasis[0]).strip()
            if first:
                return first
    return " ".join(beat.on_screen_text.split()[:2])


def _build_pills(beats: Sequence[Beat], starts: Sequence[float]) -> list[dict[str, str]]:
    if not beats:
        return []
    raw: list[dict[str, Any]] = [
        {"number": "01", "label": _first_section_label(beats[0]), "start": starts[0], "end": None}
    ]
    for beat, start in zip(beats[1:], starts[1:], strict=True):
        sec = getattr(beat, "section", None)
        if isinstance(sec, str) and sec.strip():
            raw[-1]["end"] = start
            raw.append(
                {
                    "number": f"{len(raw) + 1:02d}",
                    "label": sec.strip(),
                    "start": start,
                    "end": None,
                }
            )
    pills: list[dict[str, str]] = []
    for item in raw:
        anim = f"pop 0.45s var(--ease) {item['start']:.4f}s both"
        if item["end"] is not None:
            anim += f", out {EXIT_SECONDS:.2f}s ease-in {item['end']:.4f}s forwards"
        pills.append({"number": item["number"], "label": item["label"], "animation": anim})
    return pills


def _beat_animation(index: int, total: int, start: float, end: float) -> str:
    parts: list[str] = []
    if index > 0:
        parts.append(f"beatIn 0.001s steps(1, start) {start:.4f}s both")
    if index < total - 1:
        parts.append(f"out {EXIT_SECONDS:.2f}s ease-in {end:.4f}s forwards")
    return ", ".join(parts)


def _custom_fragment(code: str | None, start: float) -> Markup | None:
    """The sanitized fragment on the video clock, or None (unsafe, missing, or old Python
    code left in a draft's cache): the beat then renders as its keyword fallback."""
    if not code:
        return None
    try:
        # Safe to mark: re-serialized from allowlisted elements, attributes and styles.
        return Markup(sanitize_fragment(code, time_offset=start))
    except UnsafeFragment:
        return None


def build_document(
    sb: Storyboard,
    durations: list[float],
    brand: Brand,
    *,
    fps: int,
    words: Sequence[Word] | None = None,
    custom_html: dict[str, str] | None = None,
) -> str:
    """Render a full self-contained HTML document for ``sb``."""
    custom_html = custom_html or {}
    if len(durations) != len(sb.beats):
        raise ValueError(f"{len(durations)} durations for {len(sb.beats)} beats")

    starts: list[float] = []
    ends: list[float] = []
    cursor = 0.0
    for dur in durations:
        starts.append(cursor)
        cursor += float(dur)
        ends.append(cursor)

    total_duration = max(cursor, 0.1)
    accent = accent_hex(brand, getattr(sb, "accent", "blue"))
    accent_tint = tint(accent, brand.fg, 0.5)
    surface = tint(brand.bg, brand.fg, 0.06)
    accent_override = (
        ":root {\n"
        f"  --accent: {accent};\n"
        f"  --accent-tint: {accent_tint};\n"
        f"  --accent-rgb: {_hex_rgb(accent)};\n"
        f"  --accent-2-rgb: {_hex_rgb(brand.accent2)};\n"
        f"  --warn-rgb: {_hex_rgb(brand.warn)};\n"
        f"  --fg-rgb: {_hex_rgb(brand.fg)};\n"
        f"  --deep-rgb: {_hex_rgb(DEEP)};\n"
        f"  --surface-rgb: {_hex_rgb(surface)};\n"
        "}\n"
    )

    beat_views: list[dict[str, Any]] = []
    n_beats = len(sb.beats)
    for i, (beat, dur, start, end) in enumerate(
        zip(sb.beats, durations, starts, ends, strict=True)
    ):
        template, kind_class, ctx = None, "", {}
        if beat.kind == "custom":
            fragment = _custom_fragment(custom_html.get(beat.id), start)
            if fragment is not None:
                template, kind_class, ctx = CUSTOM_TEMPLATE, "kind-custom", {"html": fragment}
            else:
                beat = keyword_fallback(beat)
        if template is None:
            spec = kinds_mod.resolve(beat.kind)
            template = spec.template
            kind_class = "kind-fallback" if spec is kinds_mod.FALLBACK else f"kind-{beat.kind}"
            ctx = spec.plan(beat, start, float(dur), fps, words)
        beat_views.append(
            {
                "kind": beat.kind,
                "kind_class": kind_class,
                "start": start,
                "end": end,
                "on_screen_text": beat.on_screen_text,
                "animation": _beat_animation(i, n_beats, start, end),
                "template": template,
                "ctx": ctx,
            }
        )

    pills = _build_pills(sb.beats, starts)
    template = _jinja_env().get_template("document.html.j2")
    return template.render(
        font_faces_css=Markup(font_faces(brand, "fonts")),
        tokens_css=Markup(css_tokens(brand)),
        accent_override_css=Markup(accent_override),
        base_css=Markup(_static_text("base.css") + "\n" + _kind_css()),
        runtime_js=Markup(_static_text("runtime.js")),
        handle=brand.handle,
        total_duration=total_duration,
        sparkles=_SPARKLES,
        pills=pills,
        beats=beat_views,
    )
