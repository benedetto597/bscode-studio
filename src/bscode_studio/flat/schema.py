"""What a mural may contain: flat shapes, named tones and the same actions as the 3D world. The
renderer owns the colours, the shading and the camera; there is never any code or markup here."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Self, get_args

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from bscode_studio.world.schema import (
    MAX_ACTIONS,
    MAX_CROWD,
    MAX_THINGS,
    Action,
    Do,
    Scenery,
    answer_schema,
    blank_to_none,
    slug,
)

Tone = Literal["white", "blue", "tint", "slate", "deep", "green", "warn"]
PartTone = Tone | Literal["main"]  # "main" follows the tone of the thing that holds the part
Shape = Literal["rect", "oval", "poly", "line", "arc", "text"]
Paint = Literal["fill", "stroke", "soft"]
Role = Literal["lid", "spin", "level"]
FlatDo = Literal[Do, "draw"]
Move = Literal["still", "push", "pull", "slide", "rise"]

ENTER = ("drop", "rise", "grow", "draw")
MAX_PARTS = 40
PLANE = 14.0  # how far from the centre a thing may stand

Num = Annotated[float, Field(ge=-20, le=20)]
Angle = Annotated[float, Field(ge=-360, le=360)]
Point = tuple[Num, Num]
Size = Annotated[list[Annotated[float, Field(gt=0, le=12)]], Field(min_length=2, max_length=2)]
_SIZED = ("rect", "oval", "arc", "text")


class Stroke(BaseModel):
    """One flat shape. ``at`` is its centre; ``points`` are moved by it. Up is positive."""

    model_config = ConfigDict(extra="forbid")

    shape: Shape
    size: Size | None = None  # [w, h]; of an arc, [diameter, thickness]
    points: list[Point] | None = Field(default=None, min_length=2, max_length=40)
    at: Point = (0, 0)
    rot: Angle = 0
    r: float = Field(default=0.12, ge=0, le=6)  # rounded corners of a rect
    sweep: tuple[Angle, Angle] = (0, 360)  # of an arc: from, to; 0 looks right, 90 up
    smooth: bool = False
    tone: PartTone = "main"
    paint: Paint = "fill"
    width: float = Field(default=0.14, ge=0.03, le=2)  # of what is only a line
    n: int = Field(default=1, ge=1, le=40)
    step: Point = (0, 0)
    around: tuple[int, float] | None = None  # copies in a circle: how many, radius
    role: Role | None = None
    pivot: Point | None = None
    text: str | None = Field(default=None, max_length=10)

    _text = field_validator("text", mode="before")(blank_to_none)

    @model_validator(mode="after")
    def _complete(self) -> Self:
        if (self.shape in _SIZED) != (self.size is not None):
            raise ValueError("rect, oval, arc and text need size [a, b], and only they have it")
        if (self.shape in ("poly", "line")) != (self.points is not None):
            raise ValueError("poly and line need points, and only they have them")
        if self.shape == "poly" and len(self.points or []) < 3:
            raise ValueError("a poly needs 3 points or more")
        if (self.shape == "text") != (self.text is not None):
            raise ValueError("a text needs text, and only a text has it")
        if self.around is not None and not (2 <= self.around[0] <= 40 and 0 <= self.around[1] <= 6):
            raise ValueError("around is [2..40 copies, radius 0..6]")
        return self


class Drawing(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    parts: list[Stroke] = Field(min_length=1, max_length=MAX_PARTS)
    at: tuple[float, float] = (0, 0)
    turn: Angle = 0
    scale: float = Field(default=1, ge=0.2, le=4)
    tone: Tone = "blue"
    label: str | None = Field(default=None, max_length=16)
    on: str | None = None  # stands on top of this thing
    count: int = Field(default=1, ge=1, le=MAX_CROWD)
    spread: float = Field(default=4, ge=1, le=9)
    level: float | None = Field(default=None, ge=0, le=1)
    hidden: bool = False

    _texts = field_validator("label", "on", mode="before")(blank_to_none)
    _slug = field_validator("id")(slug)

    @field_validator("at")
    @classmethod
    def _plane(cls, v: tuple[float, float]) -> tuple[float, float]:
        if max(abs(v[0]), abs(v[1])) > PLANE:
            raise ValueError(f"at must stay between -{PLANE:g} and {PLANE:g}")
        return v


class FlatAction(Action):
    do: FlatDo  # type: ignore[assignment]
    tone: Tone | None = None  # type: ignore[assignment]


class Frame(BaseModel):
    model_config = ConfigDict(extra="forbid")

    beat_id: str
    look: list[str] = Field(min_length=1, max_length=6)
    move: Move = "push"
    cut: bool = False
    actions: list[FlatAction] = Field(default_factory=list, max_length=MAX_ACTIONS)


class Mural(Scenery):
    things: list[Drawing] = Field(min_length=1, max_length=MAX_THINGS)
    shots: list[Frame] = Field(min_length=1, max_length=24)


def mural_json_schema() -> dict[str, Any]:
    return answer_schema(Mural)


TONES: tuple[str, ...] = get_args(Tone)
