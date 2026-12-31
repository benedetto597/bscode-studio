"""Params of the drawn scenes: ``scene``, ``chart``, ``timeline`` and ``versus``.

The author names pieces and actions; the renderer decides where everything goes. Messages are
written for the author, who gets them back to correct its answer."""

from __future__ import annotations

from typing import Annotated, Any, Literal, get_args

from pydantic import BaseModel, Field, field_validator, model_validator

from bscode_studio.storyboard.art import FILLABLE, GROUPS, piece

Tone = Literal["blue", "green", "orange", "gray"]
Mark = Literal["ok", "fail", "warn"]
Action = Literal[
    "show", "link", "send", "fill", "mark", "focus", "say", "tag",
    "morph", "swap", "multiply", "break", "scan", "count", "drop", "orbit",
]  # fmt: skip
WITH_ART = {
    "morph": "the piece it turns into",
    "drop": "the piece that falls into it",
    "orbit": "the piece that goes around it",
}
Entrance = Literal["pop", "fall", "slide", "grow", "spin"]
Shape = Literal["flat", "log", "linear", "nlogn", "quadratic", "exponential", "drop", "spike"]

MAX_ACTORS = 6
MAX_TAGS = 2


def blank_to_none(v: Any) -> Any:
    if isinstance(v, str):
        return v.strip() or None
    return v


def optional_piece(v: Any) -> str | None:
    """A decoration that does not exist is left out; it never costs the whole storyboard."""
    return piece(v) if isinstance(v, str) else None


def required_piece(v: Any) -> str:
    found = piece(v) if isinstance(v, str) else None
    if found is None:
        names = "; ".join(", ".join(group) for group in GROUPS.values())
        raise ValueError(f"art {v!r} does not exist; use one of: {names}")
    return found


class Actor(BaseModel):
    id: str = Field(min_length=1, max_length=16)
    art: str
    label: str = Field(min_length=1, max_length=14)
    note: str | None = Field(default=None, max_length=18)
    tone: Tone = "blue"
    level: float | None = Field(default=None, ge=0, le=1)

    _piece = field_validator("art", mode="before")(required_piece)
    _note = field_validator("note", mode="before")(blank_to_none)


class Step(BaseModel):
    do: Action
    who: list[str] = Field(default_factory=list, max_length=MAX_ACTORS)
    to: str | None = None
    art: str | None = None
    text: str | None = Field(default=None, max_length=26)
    level: float | None = Field(default=None, ge=0, le=1)
    mark: Mark | None = None
    n: float | None = Field(default=None, ge=0, le=1e6, allow_inf_nan=False)
    how: Entrance = "pop"  # how a ``show`` comes in
    on: str | None = None  # the narration word this step waits for

    _piece = field_validator("art", mode="before")(optional_piece)
    _text = field_validator("text", "on", "to", mode="before")(blank_to_none)

    @field_validator("how", mode="before")
    @classmethod
    def _known_entrance(cls, v: Any) -> Any:
        return v if v in get_args(Entrance) else "pop"

    @field_validator("who", mode="before")
    @classmethod
    def _one_or_many(cls, v: Any) -> Any:
        if v is None:
            return []
        return [v] if isinstance(v, str) else v

    @model_validator(mode="after")
    def _complete(self) -> Step:
        if self.do != "tag" and not self.who:
            raise ValueError(f"{self.do} needs who")
        if self.do not in ("show", "tag") and len(self.who) != 1:
            raise ValueError(f"{self.do} takes one actor in who")
        if self.do in ("link", "send", "swap"):
            if self.to is None:
                raise ValueError(f"{self.do} needs to")
            if self.to == self.who[0]:
                raise ValueError(f"{self.do} needs two different actors")
        if self.do == "fill" and self.level is None:
            raise ValueError("fill needs level (0 to 1)")
        if self.do == "mark" and self.mark is None:
            raise ValueError("mark needs mark: ok, fail or warn")
        if self.do in ("say", "tag") and self.text is None:
            raise ValueError(f"{self.do} needs text")
        if self.do == "say" and len(self.text or "") > 18:
            raise ValueError("say text has at most 18 characters")
        if self.do in WITH_ART and self.art is None:
            raise ValueError(f"{self.do} needs art: {WITH_ART[self.do]}")
        if self.do == "morph" and len(self.text or "") > 14:
            raise ValueError("morph text is the new label: at most 14 characters")
        if self.do == "multiply" and (self.n is None or self.n < 2 or self.n % 1):
            raise ValueError("multiply needs n: how many there are, 2 or more")
        if self.do == "count" and self.n is None:
            raise ValueError("count needs n: the number it reaches")
        if self.do == "count" and len(self.text or "") > 8:
            raise ValueError("count text is the unit: at most 8 characters")
        return self


class SceneParams(BaseModel):
    title: str | None = Field(default=None, max_length=24)
    rows: list[Annotated[list[Actor], Field(min_length=1, max_length=3)]] = Field(
        min_length=1, max_length=3
    )
    steps: list[Step] = Field(min_length=3, max_length=8)
    hero: str | None = None  # the actor an AI picture may replace

    _title = field_validator("title", "hero", mode="before")(blank_to_none)

    @property
    def actors(self) -> list[Actor]:
        return [actor for row in self.rows for actor in row]

    @property
    def main(self) -> Actor:
        """The actor an AI picture stands for: the named one, else the first in focus."""
        by_id = {a.id: a for a in self.actors}
        focused = next((s.who[0] for s in self.steps if s.do == "focus"), None)
        return by_id[self.hero or focused or self.actors[0].id]

    @model_validator(mode="after")
    def _consistent(self) -> SceneParams:
        actors = {a.id: a for a in self.actors}
        if len(actors) != len(self.actors):
            raise ValueError("actor ids must be different")
        if len(self.rows) == 3:
            self.title = None  # no room for it, and the section pill already names the topic
        if len(actors) > MAX_ACTORS:
            raise ValueError(f"a scene has at most {MAX_ACTORS} actors, got {len(actors)}")
        if self.hero is not None and self.hero not in actors:
            raise ValueError(f"hero {self.hero!r} is not an actor")
        for n, step in enumerate(self.steps):
            for ref in [*step.who, *([step.to] if step.to else [])]:
                if ref not in actors:
                    raise ValueError(f"steps[{n}]: {ref!r} is not an actor id")
            if step.do == "fill" and actors[step.who[0]].art not in FILLABLE:
                raise ValueError(
                    f"steps[{n}]: {actors[step.who[0]].art!r} cannot fill; "
                    f"only {', '.join(FILLABLE)}"
                )
        beside = {a.id: len(row) for row in self.rows for a in row}
        gone: dict[str, str] = {}
        for n, step in enumerate(self.steps):
            if step.do == "swap" and beside[step.who[0]] != beside[step.to or ""]:
                raise ValueError(
                    f"steps[{n}]: swap needs two actors of the same row, or of rows with the same"
                    " number of actors"
                )
            if step.do in ("morph", "break"):
                gone[step.who[0]] = step.do
            elif step.do in ("fill", "multiply") and step.who[0] in gone:
                was = gone[step.who[0]]
                raise ValueError(f"steps[{n}]: {step.do} must come before the {was} of that actor")
        if sum(s.do == "tag" for s in self.steps) > MAX_TAGS:
            raise ValueError(f"at most {MAX_TAGS} tag steps")
        return self


class Series(BaseModel):
    label: str = Field(min_length=1, max_length=14)
    shape: Shape | None = None
    points: list[Annotated[float, Field(allow_inf_nan=False)]] | None = Field(
        default=None, min_length=3, max_length=12
    )
    tone: Tone = "blue"

    @model_validator(mode="after")
    def _one_source(self) -> Series:
        if (self.shape is None) == (self.points is None):
            raise ValueError("a series needs either shape or points")
        if self.points and min(self.points) < 0:
            raise ValueError("points cannot be negative")
        return self


class Bar(BaseModel):
    label: str = Field(min_length=1, max_length=20)
    value: float = Field(ge=0, le=1e9, allow_inf_nan=False)
    unit: str = Field(default="", max_length=8)
    tone: Tone = "blue"


class ChartParams(BaseModel):
    title: str | None = Field(default=None, max_length=26)
    x: str | None = Field(default=None, max_length=18)
    y: str | None = Field(default=None, max_length=18)
    series: list[Series] = Field(default_factory=list, max_length=3)
    bars: list[Bar] = Field(default_factory=list, max_length=5)
    note: str | None = Field(default=None, max_length=30)

    _blank = field_validator("title", "x", "y", "note", mode="before")(blank_to_none)

    @model_validator(mode="after")
    def _one_type(self) -> ChartParams:
        if bool(self.series) == bool(self.bars):
            raise ValueError("a chart needs either series or bars")
        if self.bars and len(self.bars) < 2:
            raise ValueError("a bar chart needs at least 2 bars")
        if self.bars and max(b.value for b in self.bars) <= 0:
            raise ValueError("at least one bar must be over 0")
        # A curve by shape has no scale: mixed with real figures it would look measured.
        if len({s.shape is None for s in self.series}) > 1:
            raise ValueError("use shape in every series or points in every series")
        return self


class Moment(BaseModel):
    when: str = Field(min_length=1, max_length=10)
    label: str = Field(min_length=1, max_length=24)
    art: str | None = None
    tone: Tone = "blue"

    _piece = field_validator("art", mode="before")(optional_piece)


class TimelineParams(BaseModel):
    title: str | None = Field(default=None, max_length=24)
    events: list[Moment] = Field(min_length=2, max_length=5)

    _title = field_validator("title", mode="before")(blank_to_none)


class Side(BaseModel):
    title: str = Field(min_length=1, max_length=14)
    art: str
    value: str | None = Field(default=None, max_length=10)
    points: list[Annotated[str, Field(min_length=1, max_length=24)]] = Field(
        default_factory=list, max_length=2
    )
    level: float | None = Field(default=None, ge=0, le=1)
    mark: Mark | None = None

    _piece = field_validator("art", mode="before")(required_piece)
    _value = field_validator("value", mode="before")(blank_to_none)


class VersusParams(BaseModel):
    title: str | None = Field(default=None, max_length=24)
    left: Side
    right: Side

    _title = field_validator("title", mode="before")(blank_to_none)


def pictured_object(beat: Any) -> str | None:
    """What a picture for ``beat`` stands for when it replaces one piece of the scene."""
    if beat.kind != "scene":
        return None
    main = beat.typed_params.main
    return f"{main.label} ({main.art})"
