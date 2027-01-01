"""Build one self-contained HTML document for a storyboard video."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence, Set
from functools import lru_cache
from importlib import resources
from itertools import accumulate
from typing import Any

from jinja2 import Environment, PackageLoader, StrictUndefined
from markupsafe import Markup
from PIL import Image

from bscode_studio.brand import Brand
from bscode_studio.brand_tokens import DEEP, css_tokens, font_faces, tint
from bscode_studio.render.html import kinds as kinds_mod
from bscode_studio.render.html.capture import Backdrop, staged_backdrop, staged_logo
from bscode_studio.render.html.sanitize import UnsafeFragment, sanitize_fragment
from bscode_studio.render.html.world_view import (
    WORLD_TEMPLATE,
    FlatView,
    WorldView,
    plan_headline,
)
from bscode_studio.storyboard.fallback import keyword_fallback
from bscode_studio.storyboard.schema import Beat, Storyboard
from bscode_studio.visuals.compose import piece_zoom
from bscode_studio.visuals.spec import BACKDROP_KINDS, FULL_BACKDROP_KINDS
from bscode_studio.voice.transcribe import Word
from bscode_studio.world.schema import Scenery
from bscode_studio.world.timeline import plan_world

EXIT_SECONDS = 0.30
BACKDROP_FADE = 0.40
SWAY_SECONDS = 2.4
CUSTOM_TEMPLATE = "kinds/custom.html.j2"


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


def _build_pills(
    beats: Sequence[Beat], starts: Sequence[float], pictured: Set[str] = frozenset()
) -> list[dict[str, str]]:
    """The number and name of each section while it lasts, except over the scenes that are
    ``pictured`` whole: there it would cover what the picture shows."""
    raw: list[dict[str, Any]] = []
    number, label, showing = 0, "", False
    for beat, start in zip(beats, starts, strict=True):
        sec = getattr(beat, "section", None)
        new = isinstance(sec, str) and sec.strip()
        if new or not number:
            number += 1
            label = sec.strip() if new and number > 1 else _first_section_label(beat)
        hidden = beat.id in pictured
        if showing and (new or hidden):
            raw[-1]["end"] = start
            showing = False
        if not showing and not hidden:
            raw.append({"number": f"{number:02d}", "label": label, "start": start, "end": None})
            showing = True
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


def _backdrop_view(
    beat: Beat, backdrop: Backdrop | None, index: int, start: float, duration: float
) -> dict[str, Any] | None:
    """What the template needs to draw ``backdrop`` in ``beat``, or None: behind the whole
    scene, or as a piece of it. The opening scene shows it from the first frame."""
    if backdrop is None or beat.kind not in BACKDROP_KINDS:
        return None
    if backdrop.travel:
        move = f"bdTravel {duration:.4f}s ease-in-out {start:.4f}s both"
    elif backdrop.sway:
        move = f"bdSway {SWAY_SECONDS:.4f}s ease-in-out {start:.4f}s infinite alternate both"
    else:
        move = f"bdPush {duration:.4f}s linear {start:.4f}s both"
    return {
        "full": beat.kind in FULL_BACKDROP_KINDS,
        "url": staged_backdrop(beat.id, backdrop),
        "frames": backdrop.frames,
        "fps": backdrop.fps,
        "enter": f"bdIn {BACKDROP_FADE:.2f}s ease-out {start:.4f}s both" if index else "",
        "push": move,
        "width": f"{100 * _piece_zoom(backdrop):.1f}%" if beat.kind == "scene" else "",
    }


def _piece_zoom(backdrop: Backdrop) -> float:
    source = backdrop.source / "0001.jpg" if backdrop.frames else backdrop.source
    try:
        with Image.open(source) as img:
            return piece_zoom(img)
    except OSError:  # a missing file leaves the scene without its picture, never without a video
        return 1.0


def _world_view(
    world: WorldView,
    sb: Storyboard,
    durations: Sequence[float],
    brand: Brand,
    fps: int,
    words: Sequence[Word] | None,
    free: Mapping[str, list[int]],
) -> dict[str, Any]:
    data = _scenery(world.world, sb, durations, brand, fps, words, free)
    cursor, dims = 0.0, []
    for beat, dur in zip(sb.beats, durations, strict=True):
        if beat.id not in world.beats:
            dims.append([round(cursor + BACKDROP_FADE, 4), round(cursor + float(dur), 4)])
        cursor += float(dur)
    data["dims"] = dims
    return {"json": _data(data), "samples": world.samples, "scale": world.scale}


def _flat_view(
    flat: FlatView,
    sb: Storyboard,
    durations: Sequence[float],
    brand: Brand,
    fps: int,
    words: Sequence[Word] | None,
    free: Mapping[str, list[int]],
    alone: bool,
) -> dict[str, Any]:
    """``alone``: there is no 3D world, so the mural is also behind the other scenes."""
    data = _scenery(flat.mural, sb, durations, brand, fps, words, free)
    if not alone:
        ends = list(accumulate(float(d) for d in durations))
        data["spans"] = [
            [round(end - float(dur), 4), round(end, 4)]
            for beat, dur, end in zip(sb.beats, durations, ends, strict=True)
            if beat.id in flat.beats
        ]
    return {"json": _data(data), "scale": flat.scale}


def _scenery(
    scenery: Scenery,
    sb: Storyboard,
    durations: Sequence[float],
    brand: Brand,
    fps: int,
    words: Sequence[Word] | None,
    free: Mapping[str, list[int]],
) -> dict[str, Any]:
    data = plan_world(scenery, sb, durations, brand, fps=fps, words=words)
    for shot in data["shots"]:
        if shot["beat_id"] in free:
            shot["safe"] = free[shot["beat_id"]]
    return data


def _data(data: dict[str, Any]) -> Markup:
    """A "<" in the data cannot close the script element that carries it."""
    return Markup(json.dumps(data, ensure_ascii=False).replace("<", "\\u003c"))


def custom_fragment(code: str | None, start: float) -> Markup | None:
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
    backdrops: Mapping[str, Backdrop] | None = None,
    world: WorldView | None = None,
    flat: FlatView | None = None,
) -> str:
    """Render a full self-contained HTML document for ``sb``. ``backdrops`` go by beat id; the
    caller stages their files and those of ``world`` (see ``capture``)."""
    drawn = (world.beats if world else frozenset()) | (flat.beats if flat else frozenset())
    scenery = world is not None or flat is not None
    custom_html = custom_html or {}
    backdrops = backdrops or {}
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
    # Always the brand blue, whatever `sb.accent` says: orange and green carry a meaning.
    accent = brand.accent
    accent_tint = tint(accent, brand.fg, 0.5)
    surface = tint(brand.bg, brand.fg, 0.06)
    accent_override = (
        ":root {\n"
        f"  --accent: {accent};\n"
        f"  --accent-tint: {accent_tint};\n"
        f"  --accent-rgb: {_hex_rgb(accent)};\n"
        f"  --blue: {brand.accent};\n"
        f"  --blue-tint: {tint(brand.accent, brand.fg, 0.5)};\n"
        f"  --blue-rgb: {_hex_rgb(brand.accent)};\n"
        f"  --accent-2-rgb: {_hex_rgb(brand.accent2)};\n"
        f"  --warn-rgb: {_hex_rgb(brand.warn)};\n"
        f"  --fg-rgb: {_hex_rgb(brand.fg)};\n"
        f"  --deep-rgb: {_hex_rgb(DEEP)};\n"
        f"  --surface-rgb: {_hex_rgb(surface)};\n"
        "}\n"
    )

    beat_views: list[dict[str, Any]] = []
    n_beats = len(sb.beats)
    free: dict[str, list[int]] = {}
    for i, (beat, dur, start, end) in enumerate(
        zip(sb.beats, durations, starts, ends, strict=True)
    ):
        template, kind_class, ctx = None, "", {}
        in_world = beat.id in drawn
        if in_world:
            template, kind_class = WORLD_TEMPLATE, "kind-world"
            ctx = plan_headline(beat, start, float(dur), fps, words)
            free[beat.id] = ctx["free"]
        elif beat.kind == "custom":
            fragment = custom_fragment(custom_html.get(beat.id), start)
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
                "backdrop": None
                if in_world
                else _backdrop_view(beat, backdrops.get(beat.id), i, start, float(dur)),
                "dim": scenery and not in_world,
            }
        )

    pictured = {b.id for b in sb.beats if b.id in backdrops and b.kind in FULL_BACKDROP_KINDS}
    pills = _build_pills(sb.beats, starts, pictured)
    css = _static_text("base.css") + "\n" + _kind_css()
    if any(view["backdrop"] for view in beat_views):
        css += "\n" + _static_text("backdrop.css")
    if scenery:
        css += "\n" + _static_text("world/world.css")
    template = _jinja_env().get_template("document.html.j2")
    return template.render(
        font_faces_css=Markup(font_faces(brand, "fonts")),
        tokens_css=Markup(css_tokens(brand)),
        accent_override_css=Markup(accent_override),
        base_css=Markup(css),
        runtime_js=Markup(_static_text("runtime.js")),
        handle=brand.handle,
        logo=staged_logo(brand.logo),
        total_duration=total_duration,
        pills=pills,
        beats=beat_views,
        world=_world_view(world, sb, durations, brand, fps, words, free) if world else None,
        flat=_flat_view(flat, sb, durations, brand, fps, words, free, world is None)
        if flat
        else None,
        flat_js=Markup(_static_text("flat/flat.js")) if flat else "",
    )
