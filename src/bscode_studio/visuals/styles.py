"""The styles of each engine: what the panel offers, what Claude chooses from and what is saved."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from bscode_studio.visuals.spec import Engine

AUTO = "auto"


@dataclass(frozen=True)
class Style:
    key: str
    name: str  # Spanish, for the panel
    line: str  # Spanish, one line that explains it
    fits: str  # English, for the one who chooses: which ideas it is good for


STYLES: Mapping[Engine, tuple[Style, ...]] = {
    Engine.claude: (
        Style(
            "maqueta_3d",
            "Maqueta 3D",
            "Un mundo en miniatura que la cámara recorre",
            "one 3D world on a table; best for a journey, a place or a machine that grows, where "
            "size, amount or what is inside matters",
        ),
        Style(
            "ilustracion_2d",
            "Ilustración 2D",
            "Un mural plano con dibujos hechos para tu video",
            "one flat mural the camera travels over; best for a path between parts, a sequence, a "
            "cause and its effect, characters or signs, things that have no volume",
        ),
        Style(
            "mixto",
            "Mixto",
            "Cada escena en 3D, 2D o con dibujos del catálogo",
            "each scene in the way that explains it best; best when some scenes are places or "
            "objects and others are comparisons, lists, steps or figures",
        ),
    ),
    Engine.gemini: (
        Style(
            "objeto_3d",
            "Objeto 3D",
            "Una pieza de plástico con luz de estudio",
            "one toy-like object in a studio; best when a single thing says the whole idea",
        ),
        Style(
            "plana",
            "Ilustración plana",
            "Formas grandes y lisas, sin sombras",
            "a flat poster; best for a symbol, a contrast or something abstract",
        ),
        Style(
            "isometrico",
            "Isométrico",
            "Un lugar completo en miniatura, visto desde arriba",
            "a whole small place seen from above; best for systems, buildings and parts that work "
            "together",
        ),
        Style(
            "papel",
            "Papel recortado",
            "Capas de papel con sombras suaves",
            "layers of cut paper; best for stories, history, layers and things that are hidden",
        ),
    ),
    Engine.huggingface: (
        Style(
            "camara",
            "Cámara",
            "La cámara se acerca y el objeto queda quieto",
            "only the camera moves and it never goes wrong; best for a place, a thing with "
            "detail, and any flat or paper look",
        ),
        Style(
            "accion",
            "Acción",
            "El objeto hace un solo cambio",
            "one big solid part of the object does one simple change: it opens, closes, falls or "
            "turns; only with objeto_3d, never with an isometric, flat or paper look",
        ),
        Style(
            "ambiente",
            "Ambiente",
            "Un vaivén suave que se repite",
            "one thing sways softly and repeats; best for something that waits, works or stays on",
        ),
    ),
}
# What a draft from before the styles existed looks like.
FIRST: Mapping[Engine, str] = {
    Engine.claude: "maqueta_3d",
    Engine.gemini: "objeto_3d",
    Engine.huggingface: "accion",
}
# How many of the last styles of an engine "Automático" leaves out.
SKIP_LAST: Mapping[Engine, int] = {Engine.claude: 1, Engine.gemini: 2, Engine.huggingface: 1}


def keys(engine: Engine) -> tuple[str, ...]:
    return tuple(s.key for s in STYLES[engine])


def style(engine: Engine, key: str) -> Style:
    return next(s for s in STYLES[engine] if s.key == key)


def name_of(key: str) -> str:
    """Spanish name of any style; empty when it is none."""
    return next((s.name for styles in STYLES.values() for s in styles if s.key == key), "")


def parse_styles(engines: Collection[Engine], raw: Mapping[str, str]) -> dict[Engine, str]:
    """The style of each engine; one that is not said is automatic. ValueError: unknown style."""
    chosen = {}
    for engine in sorted(engines):
        key = raw.get(engine.value) or AUTO
        if key != AUTO and key not in keys(engine):
            raise ValueError(f"unknown style {key!r} for {engine.value}")
        chosen[engine] = key
    return chosen


def options(engine: Engine, recent: Sequence[str]) -> tuple[str, ...]:
    """What "Automático" may choose. ``recent``: styles of the last videos, newest first."""
    last = list(dict.fromkeys(k for k in recent if k in keys(engine)))[: SKIP_LAST[engine]]
    return tuple(k for k in keys(engine) if k not in last)
