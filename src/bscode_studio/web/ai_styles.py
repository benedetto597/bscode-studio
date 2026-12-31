"""View model for the AI engines and per-engine style picker."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from bscode_studio.pipeline.choice import Choice
from bscode_studio.visuals.spec import Engine
from bscode_studio.visuals.styles import AUTO, STYLES

ENGINE_ORDER: tuple[Engine, ...] = (Engine.claude, Engine.gemini, Engine.huggingface)

_ENGINE_INFO: Mapping[Engine, tuple[str, str, str]] = {
    Engine.claude: (
        "Claude",
        "Todo el video en una maqueta 3D animada",
        "Claude elige según la idea",
    ),
    Engine.gemini: (
        "Gemini",
        "Imágenes, con tu plan de Google",
        "El que mejor va con la idea, sin repetir",
    ),
    Engine.huggingface: (
        "Hugging Face",
        "Clips cortos, gratis",
        "El que mejor va con la idea, sin repetir",
    ),
}


@dataclass(frozen=True)
class StyleOption:
    key: str
    name: str
    line: str
    img_url: str
    checked: bool


@dataclass(frozen=True)
class EnginePickerItem:
    key: str
    label: str
    description: str
    ticked: bool
    options: tuple[StyleOption, ...]
    selected_name: str


def _build_picker(ticked: frozenset[Engine], asked: Mapping[Engine, str]) -> list[EnginePickerItem]:
    items: list[EnginePickerItem] = []
    for engine in ENGINE_ORDER:
        label, description, auto_line = _ENGINE_INFO[engine]
        styles = STYLES[engine]
        valid = {s.key for s in styles}
        selected = asked.get(engine, AUTO) if engine in ticked else AUTO
        if selected not in valid:
            selected = AUTO
        options = [
            StyleOption(
                key=AUTO,
                name="Automático",
                line=auto_line,
                img_url=f"/static/styles/{engine.value}-{AUTO}.jpg",
                checked=selected == AUTO,
            ),
            *(
                StyleOption(
                    key=s.key,
                    name=s.name,
                    line=s.line,
                    img_url=f"/static/styles/{engine.value}-{s.key}.jpg",
                    checked=selected == s.key,
                )
                for s in styles
            ),
        ]
        selected_name = next((o.name for o in options if o.checked), "Automático")
        items.append(
            EnginePickerItem(
                key=engine.value,
                label=label,
                description=description,
                ticked=engine in ticked,
                options=tuple(options),
                selected_name=selected_name,
            )
        )
    return items


def new_draft_picker() -> list[EnginePickerItem]:
    """Picker for creating a new AI draft: every engine ticked, every style automatic."""
    return _build_picker(frozenset(ENGINE_ORDER), {})


def choice_picker(choice: Choice) -> list[EnginePickerItem]:
    """Picker prefilled from a draft's saved ``Choice``."""
    return _build_picker(choice.engines, choice.asked)
