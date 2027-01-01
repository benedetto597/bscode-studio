"""What a 3D world may contain. The author names things, tones and actions; the renderer owns the
colours, the light and the camera. Messages are written for the author, who gets them back."""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Tone = Literal["white", "blue", "tint", "slate", "deep", "green", "warn", "metal"]
PartTone = Tone | Literal["main"]  # "main" follows the tone of the thing that holds the part
Shape = Literal["box", "cyl", "ball", "ring", "capsule", "dome", "prism", "tube", "outline", "text"]
Finish = Literal["plastic", "matte", "metal", "glass", "glow"]
Role = Literal["lid", "spin", "level"]
Axis = Literal["x", "y", "z"]
Do = Literal[
    "drop", "rise", "grow", "leave", "go", "stack", "open", "close", "explode", "join",
    "link", "flow", "multiply", "fill", "shake", "break", "glow", "paint", "spin", "hop",
    "ghost", "solid", "scan", "say", "count",
]  # fmt: skip
Angle = Literal["front", "left", "right", "high", "top", "low"]
Move = Literal["still", "push", "pull", "orbit", "slide", "rise"]

ENTER = ("drop", "rise", "grow")
WITH_TARGET = ("go", "stack", "link", "flow")
MAX_THINGS = 14
MAX_ACTIONS = 6
MAX_PARTS = 28
MAX_CROWD = 260
MAX_COPIES = 60
TABLE = 11.0  # how far from the centre a thing may stand

Num = Annotated[float, Field(ge=-20, le=20)]
Vec3 = tuple[Num, Num, Num]
Size = Annotated[list[Annotated[float, Field(gt=0, le=12)]], Field(min_length=1, max_length=3)]
_ID = re.compile(r"[a-z][a-z0-9_]{0,15}")
_SIZES = {"box": 3, "ball": 3, "dome": 3, "prism": 3, "cyl": 2, "ring": 2, "capsule": 2, "text": 2}


def blank_to_none(v: Any) -> Any:
    return (v.strip() or None) if isinstance(v, str) else v


def slug(v: str) -> str:
    if not _ID.fullmatch(v):
        raise ValueError(f"id {v!r} must be lowercase letters, digits and _, up to 16")
    return v


class Part(BaseModel):
    """One basic shape. ``at`` is where it stands: the centre of its base."""

    model_config = ConfigDict(extra="forbid")

    shape: Shape
    size: Size
    at: Vec3 = (0, 0, 0)
    rot: Vec3 | tuple[Annotated[float, Field(ge=-360, le=360)], ...] = (0, 0, 0)
    axis: Axis = "y"
    tone: PartTone = "main"
    finish: Finish = "plastic"
    n: int = Field(default=1, ge=1, le=40)
    step: Vec3 = (0, 0, 0)
    around: tuple[int, float] | None = None  # copies in a circle: how many, radius
    path: list[Vec3] | None = Field(default=None, min_length=2, max_length=16)
    outline: list[tuple[Num, Num]] | None = Field(default=None, min_length=3, max_length=32)
    smooth: bool = False
    role: Role | None = None
    pivot: Vec3 | None = None
    text: str | None = Field(default=None, max_length=10)

    _text = field_validator("text", mode="before")(blank_to_none)

    @model_validator(mode="after")
    def _complete(self) -> Self:
        need = _SIZES.get(self.shape, 1)
        if len(self.size) < need:
            raise ValueError(f"{self.shape} needs {need} numbers in size")
        if len(self.rot) != 3:
            raise ValueError("rot needs three angles")
        if (self.shape == "tube") != (self.path is not None):
            raise ValueError("a tube needs path, and only a tube has it")
        if (self.shape == "outline") != (self.outline is not None):
            raise ValueError("an outline needs its points, and only an outline has them")
        if (self.shape == "text") != (self.text is not None):
            raise ValueError("a text needs text, and only a text has it")
        if self.around is not None and not (2 <= self.around[0] <= 40 and 0 <= self.around[1] <= 6):
            raise ValueError("around is [2..40 copies, radius 0..6]")
        return self


class Model(BaseModel):
    """A thing of the kit."""

    model_config = ConfigDict(extra="forbid")

    about: str = Field(min_length=4, max_length=90)
    parts: list[Part] = Field(min_length=1, max_length=MAX_PARTS)

    def roles(self) -> set[str]:
        return {p.role for p in self.parts if p.role}


class Thing(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    model: str | None = None
    parts: list[Part] | None = Field(default=None, min_length=1, max_length=MAX_PARTS)
    at: tuple[float, float] = (0, 0)
    turn: float = Field(default=0, ge=-360, le=360)
    scale: float = Field(default=1, ge=0.25, le=3)
    tone: Tone = "blue"
    label: str | None = Field(default=None, max_length=16)
    on: str | None = None  # stands on top of this thing
    count: int = Field(default=1, ge=1, le=MAX_CROWD)
    spread: float = Field(default=4, ge=1, le=9)
    level: float | None = Field(default=None, ge=0, le=1)
    hidden: bool = False

    _texts = field_validator("label", "on", "model", mode="before")(blank_to_none)
    _slug = field_validator("id")(slug)

    @field_validator("at")
    @classmethod
    def _table(cls, v: tuple[float, float]) -> tuple[float, float]:
        if max(abs(v[0]), abs(v[1])) > TABLE:
            raise ValueError(f"at must stay between -{TABLE:g} and {TABLE:g}")
        return v

    @model_validator(mode="after")
    def _one_body(self) -> Self:
        if (self.model is None) == (self.parts is None):
            raise ValueError(f"{self.id}: give either model or parts")
        return self


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")

    do: Do
    who: list[str] = Field(min_length=1, max_length=6)
    to: str | None = None
    word: str | None = Field(default=None, max_length=40)  # the narration word it happens on
    tone: Tone | None = None
    level: float | None = Field(default=None, ge=0, le=1)
    n: int | None = Field(default=None, ge=1, le=10_000_000_000)
    text: str | None = Field(default=None, max_length=18)

    _texts = field_validator("to", "word", "text", mode="before")(blank_to_none)

    @field_validator("who", mode="before")
    @classmethod
    def _one_or_many(cls, v: Any) -> Any:
        return [v] if isinstance(v, str) else v

    @model_validator(mode="after")
    def _complete(self) -> Self:
        if self.do in WITH_TARGET and self.to is None:
            raise ValueError(f"{self.do} needs to")
        if self.to is not None and self.to in self.who:
            raise ValueError(f"{self.do} needs two different things")
        if self.do == "fill" and self.level is None:
            raise ValueError("fill needs level")
        if self.do == "paint" and self.tone is None:
            raise ValueError("paint needs tone")
        if self.do == "say" and self.text is None:
            raise ValueError("say needs text")
        if self.do == "count" and self.n is None:
            raise ValueError("count needs n")
        if self.do == "multiply" and not 2 <= (self.n or 0) <= MAX_COPIES:
            raise ValueError(f"multiply needs n between 2 and {MAX_COPIES}")
        return self


class Shot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    beat_id: str
    look: list[str] = Field(min_length=1, max_length=6)
    angle: Angle = "front"
    move: Move = "push"
    cut: bool = False
    actions: list[Action] = Field(default_factory=list, max_length=MAX_ACTIONS)


class Scenery(BaseModel):
    """Things, and one shot per scene that only names those things."""

    model_config = ConfigDict(extra="forbid")

    things: list[Any]
    shots: list[Any]

    @model_validator(mode="after")
    def _names(self) -> Self:
        ids = [t.id for t in self.things]
        if len(set(ids)) != len(ids):
            raise ValueError("every thing needs a different id")
        known, problems = set(ids), []
        for t in self.things:
            if t.on is not None and (t.on not in known or t.on == t.id):
                problems.append(f"{t.id}.on: {t.on!r} is not another thing")
        for s in self.shots:
            for a in s.actions:
                bad = [x for x in (*a.who, a.to) if x is not None and x not in known]
                problems += [f"shot {s.beat_id}, {a.do}: {x!r} is not a thing id" for x in bad]
            problems += [f"shot {s.beat_id}, look: {x!r} is not a thing id"
                         for x in s.look if x not in known]  # fmt: skip
        if problems:
            raise ValueError("; ".join(problems[:8]))
        return self


class World(Scenery):
    things: list[Thing] = Field(min_length=1, max_length=MAX_THINGS)
    shots: list[Shot] = Field(min_length=1, max_length=24)


def _inline(node: Any, defs: dict[str, Any]) -> Any:
    if isinstance(node, dict):
        if "$ref" in node:
            return _inline(defs[node["$ref"].rsplit("/", 1)[1]], defs)
        if "prefixItems" in node:  # the claude CLI does not know this keyword
            node = {**node, "items": node["prefixItems"][-1]}
        drop = {"title", "$defs", "default", "prefixItems"}
        return {k: _inline(v, defs) for k, v in node.items() if k not in drop or k == "properties"}
    if isinstance(node, list):
        return [_inline(v, defs) for v in node]
    return node


def answer_schema(model: type[BaseModel]) -> dict[str, Any]:
    """The JSON schema an author must answer with, without references."""
    schema = model.model_json_schema()
    return _inline(schema, schema.get("$defs", {}))


def world_json_schema() -> dict[str, Any]:
    return answer_schema(World)
