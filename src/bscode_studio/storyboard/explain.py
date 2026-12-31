"""Params of the scenes that explain one thing: ``anatomy``, ``cycle``, ``layers`` and ``zoom``.

Like the other drawn scenes, the author names pieces and the renderer places them."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from bscode_studio.storyboard.drawn import (
    Tone,
    blank_to_none,
    optional_piece,
    required_piece,
)

Corner = Literal[
    "top-left", "top", "top-right", "left", "center", "right", "bottom-left", "bottom",
    "bottom-right",
]  # fmt: skip


class _Named(BaseModel):
    label: str = Field(min_length=1, max_length=16)
    note: str | None = Field(default=None, max_length=24)
    on: str | None = None  # the narration word it waits for

    _blank = field_validator("note", "on", mode="before")(blank_to_none)


class _Titled(BaseModel):
    title: str | None = Field(default=None, max_length=24)

    _title = field_validator("title", mode="before")(blank_to_none)


class Callout(_Named):
    at: Corner  # the part of the drawing it points to


class AnatomyParams(_Titled):
    """One large drawing whose parts are named one by one."""

    art: str
    tone: Tone = "blue"
    parts: list[Callout] = Field(min_length=2, max_length=5)

    _piece = field_validator("art", mode="before")(required_piece)

    @model_validator(mode="after")
    def _different_places(self) -> AnatomyParams:
        if len({p.at for p in self.parts}) != len(self.parts):
            raise ValueError("each part needs a different at")
        return self


class Stop(_Named):
    art: str
    tone: Tone = "blue"

    _piece = field_validator("art", mode="before")(required_piece)


class CycleParams(_Titled):
    """Steps in a circle that never ends: the last one leads back to the first."""

    center: str | None = Field(default=None, max_length=12)
    stops: list[Stop] = Field(min_length=3, max_length=6)

    _center = field_validator("center", mode="before")(blank_to_none)


class Layer(_Named):
    label: str = Field(min_length=1, max_length=20)
    art: str | None = None
    tone: Tone = "blue"

    _piece = field_validator("art", mode="before")(optional_piece)


class LayersParams(_Titled):
    """A block that comes apart in the layers it is made of, from top to bottom."""

    items: list[Layer] = Field(min_length=2, max_length=5)
    focus: int | None = None  # the layer that stands out at the end

    @model_validator(mode="after")
    def _focus_exists(self) -> LayersParams:
        if self.focus is not None and not 0 <= self.focus < len(self.items):
            raise ValueError("focus is out of range")
        return self


class Scale(_Named):
    art: str
    tone: Tone = "blue"

    _piece = field_validator("art", mode="before")(required_piece)


class ZoomParams(_Titled):
    """From the largest to the smallest: the camera dives into each thing to find the next."""

    levels: list[Scale] = Field(min_length=2, max_length=4)


EXPLAIN_MODELS: dict[str, type[BaseModel]] = {
    "anatomy": AnatomyParams,
    "cycle": CycleParams,
    "layers": LayersParams,
    "zoom": ZoomParams,
}
