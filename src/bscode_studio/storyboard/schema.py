"""Storyboard schema: what the LLM author returns for one vertical educational Short."""

from __future__ import annotations

import re
from pathlib import PurePosixPath, PureWindowsPath
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    Field,
    PrivateAttr,
    ValidationError,
    field_validator,
    model_validator,
)

from bscode_studio.domain.enums import Platform
from bscode_studio.storyboard.drawn import (
    ChartParams,
    SceneParams,
    TimelineParams,
    VersusParams,
    optional_piece,
)
from bscode_studio.storyboard.explain import EXPLAIN_MODELS
from bscode_studio.storyboard.patterns import pattern_key

Kind = Literal[
    "title_card",
    "concept_flow",
    "code_reveal",
    "array_steps",
    "cta",
    "custom",
    "footage",
    "keyword",
    "stat",
    "compare",
    "list",
    "terminal",
    "scene",
    "chart",
    "timeline",
    "versus",
    "anatomy",
    "cycle",
    "layers",
    "zoom",
]
PatternName = Literal[
    "inventar", "transformar", "contra_pronostico", "invisible", "imposible", "trucos", "escala",
    "confusion", "literal", "decision", "por_dentro",
]  # fmt: skip
Accent = Literal["blue", "green", "orange"]

MIN_BEATS, MAX_BEATS = 4, 8
MAX_FIRST_BEAT_SECONDS = 3.0
MIN_ES_WORDS, MAX_ES_WORDS = 75, 115
MAX_ON_SCREEN_WORDS = 6
SLUG_RE = re.compile(r"^[a-z0-9-]{3,60}$")
MAX_SECTION_CHARS = 18

# Lucide icon names the scene engine ships as inline SVG; anything else renders no icon.
ICONS = (
    "database",
    "server",
    "code",
    "terminal",
    "cpu",
    "cloud",
    "lock",
    "key",
    "user",
    "users",
    "globe",
    "git-branch",
    "git-commit",
    "package",
    "layers",
    "zap",
    "search",
    "file",
    "folder",
    "clock",
    "check",
    "x",
    "alert-triangle",
    "link",
    "help-circle",
    "list",
)


def count_words(text: str) -> int:
    """Whitespace tokens that contain at least one letter or digit."""
    return sum(1 for tok in text.split() if any(ch.isalnum() for ch in tok))


def estimate_seconds(text: str) -> float:
    return max(1.5, count_words(text) / 2.5)


# --- per-kind params ---------------------------------------------------------


class TitleCardParams(BaseModel):
    text: str
    emphasis: list[str] = Field(default_factory=list)
    kicker: str | None = Field(default=None, max_length=40)
    ribbon: str | None = None
    art: str | None = None  # drawn piece above the hook

    _piece = field_validator("art", mode="before")(optional_piece)

    @field_validator("ribbon")
    @classmethod
    def _ribbon_words(cls, v: str | None) -> str | None:
        if v is not None and count_words(v) > 3:
            raise ValueError("ribbon has more than 3 words")
        return v


class ConceptBox(BaseModel):
    label: str = Field(max_length=18)
    sub: str | None = Field(default=None, max_length=24)
    icon: str | None = None

    @field_validator("icon")
    @classmethod
    def _known_icon(cls, v: str | None) -> str | None:
        return v if v in ICONS else None


class ConceptFlowParams(BaseModel):
    boxes: list[str | ConceptBox] = Field(min_length=1, max_length=5)
    highlight: int | None = None

    @field_validator("boxes")
    @classmethod
    def _box_len(cls, v: list[str | ConceptBox]) -> list[str | ConceptBox]:
        for b in v:
            if isinstance(b, str) and len(b) > 18:
                raise ValueError(f"box label {b!r} exceeds 18 characters")
        return v

    @property
    def items(self) -> list[ConceptBox]:
        """Boxes as objects (plain strings become label-only boxes)."""
        return [ConceptBox(label=b) if isinstance(b, str) else b for b in self.boxes]

    @model_validator(mode="after")
    def _highlight_in_range(self) -> ConceptFlowParams:
        if self.highlight is not None and not 0 <= self.highlight < len(self.boxes):
            raise ValueError("highlight is out of range")
        return self


class CodeRevealParams(BaseModel):
    language: Literal["python", "sql", "javascript", "java", "bash"]
    code: str
    highlight_lines: list[int] = Field(default_factory=list)
    filename: str | None = Field(default=None, max_length=28)
    note: str | None = Field(default=None, max_length=32)

    @model_validator(mode="after")
    def _check_code(self) -> CodeRevealParams:
        lines = self.code.splitlines()
        if not lines:
            raise ValueError("code is empty")
        if len(lines) > 18:
            raise ValueError(f"code has {len(lines)} lines (max 18)")
        for n, line in enumerate(lines, start=1):
            if len(line) > 40:
                raise ValueError(f"code line {n} has {len(line)} chars (max 40)")
        for h in self.highlight_lines:
            if not 1 <= h <= len(lines):
                raise ValueError(f"highlight line {h} is out of range")
        return self


class ArrayOp(BaseModel):
    op: Literal["highlight", "swap", "pointer", "set"]
    i: int
    j: int | None = None
    label: str | None = None
    value: int | None = None


class ArrayStepsParams(BaseModel):
    values: list[int] = Field(min_length=3, max_length=10)
    ops: list[ArrayOp] = Field(min_length=1, max_length=12)
    title: str | None = Field(default=None, max_length=22)
    tagline: str | None = Field(default=None, max_length=24)

    @field_validator("title", "tagline", mode="before")
    @classmethod
    def _blank_to_none(cls, v: Any) -> Any:
        if isinstance(v, str):
            v = v.strip()
            return v or None
        return v

    @model_validator(mode="after")
    def _indices_in_range(self) -> ArrayStepsParams:
        n = len(self.values)
        for k, op in enumerate(self.ops):
            for name, idx in (("i", op.i), ("j", op.j)):
                if idx is not None and not 0 <= idx < n:
                    raise ValueError(f"ops[{k}].{name}={idx} is out of range 0..{n - 1}")
            if op.op == "swap" and op.j is None:
                raise ValueError(f"ops[{k}]: swap needs j")
            if op.op == "set" and op.value is None:
                raise ValueError(f"ops[{k}]: set needs value")
        return self


class CtaParams(BaseModel):
    repo_label: str


class KeywordParams(BaseModel):
    word: str = Field(min_length=1, max_length=14)
    chips: list[Annotated[str, Field(max_length=24)]] = Field(default_factory=list, max_length=3)
    art: str | None = None  # drawn piece above the word

    _piece = field_validator("art", mode="before")(optional_piece)


class StatItem(BaseModel):
    # Finite and card-sized: the count-up renders it whole (1e9 -> "1000000000").
    value: float = Field(ge=-1e9, le=1e9, allow_inf_nan=False)
    unit: str = Field(default="", max_length=8)
    label: str = Field(max_length=28)
    bar: float | None = Field(default=None, ge=0, le=1)
    art: str | None = None  # drawn piece beside the number

    _piece = field_validator("art", mode="before")(optional_piece)


class StatParams(BaseModel):
    items: list[StatItem] = Field(min_length=1, max_length=3)


class CompareRow(BaseModel):
    label: str = Field(max_length=22)
    left: str = Field(max_length=14)
    right: str = Field(max_length=14)


class CompareParams(BaseModel):
    left: str = Field(max_length=16)
    right: str = Field(max_length=16)
    rows: list[CompareRow] = Field(min_length=1, max_length=5)


class ListItem(BaseModel):
    label: str = Field(max_length=28)
    tag: str | None = Field(default=None, max_length=12)


class ListParams(BaseModel):
    title: str = Field(max_length=28)
    items: list[ListItem] = Field(min_length=2, max_length=6)


class TermLine(BaseModel):
    cmd: str | None = Field(default=None, max_length=40)
    out: str | None = Field(default=None, max_length=40)

    @model_validator(mode="after")
    def _one_side(self) -> TermLine:
        if self.cmd is None and self.out is None:
            raise ValueError("a terminal line needs cmd or out")
        return self


class TerminalParams(BaseModel):
    title: str = Field(default="terminal", max_length=24)
    lines: list[TermLine] = Field(min_length=1, max_length=10)


def _validate_safe_relative(v: str) -> str:
    win, posix = PureWindowsPath(v), PurePosixPath(v)
    if not v or win.drive or win.root or posix.is_absolute() or v.startswith(("/", "\\")):
        raise ValueError("path must be relative")
    if ".." in win.parts or ".." in posix.parts:
        raise ValueError("path must not contain '..'")
    return v


class CustomParams(BaseModel):
    description: str
    code: str | None = None


class FootageParams(BaseModel):
    path: str | None = None

    @field_validator("path")
    @classmethod
    def _safe_relative(cls, v: str | None) -> str | None:
        return None if v is None else _validate_safe_relative(v)


PARAM_MODELS: dict[str, type[BaseModel]] = {
    "title_card": TitleCardParams,
    "concept_flow": ConceptFlowParams,
    "code_reveal": CodeRevealParams,
    "array_steps": ArrayStepsParams,
    "cta": CtaParams,
    "custom": CustomParams,
    "footage": FootageParams,
    "keyword": KeywordParams,
    "stat": StatParams,
    "compare": CompareParams,
    "list": ListParams,
    "terminal": TerminalParams,
    "scene": SceneParams,
    "chart": ChartParams,
    "timeline": TimelineParams,
    "versus": VersusParams,
    **EXPLAIN_MODELS,
}


# --- beat --------------------------------------------------------------------


class Beat(BaseModel):
    id: str
    kind: Kind
    params: dict[str, Any]
    narration_es: str
    narration_en: str
    on_screen_text: str
    est_seconds: float = Field(gt=0)
    section: str | None = None  # opens a new numbered section pill (motion style)

    _typed_params: BaseModel | None = PrivateAttr(default=None)

    @property
    def typed_params(self) -> BaseModel:
        assert self._typed_params is not None
        return self._typed_params

    @field_validator("section")
    @classmethod
    def _section(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        v = v.strip()
        if len(v) > MAX_SECTION_CHARS:
            raise ValueError(f"section exceeds {MAX_SECTION_CHARS} characters")
        return v

    @field_validator("on_screen_text")
    @classmethod
    def _on_screen_len(cls, v: str) -> str:
        if count_words(v) > MAX_ON_SCREEN_WORDS:
            raise ValueError(f"on_screen_text has more than {MAX_ON_SCREEN_WORDS} words")
        return v

    @model_validator(mode="after")
    def _parse_params(self) -> Beat:
        try:
            self._typed_params = PARAM_MODELS[self.kind].model_validate(self.params)
        except ValidationError as exc:
            # ValueError so pydantic folds it into the Storyboard's own ValidationError.
            raise ValueError(f"params invalid for kind {self.kind!r}: {exc}") from None
        return self


# --- example -----------------------------------------------------------------


class ExampleFile(BaseModel):
    path: str
    content: str

    @field_validator("path")
    @classmethod
    def _safe_relative(cls, v: str) -> str:
        return _validate_safe_relative(v)


class ExampleBlock(BaseModel):
    slug: str
    language: Literal["python", "sql", "other"]
    files: list[ExampleFile] = Field(min_length=1, max_length=6)
    readme_en: str
    summary_es: str
    run_command: str

    @field_validator("slug")
    @classmethod
    def _slug(cls, v: str) -> str:
        if not SLUG_RE.match(v):
            raise ValueError("slug must match ^[a-z0-9-]{3,60}$")
        return v


class PlatformTextDraft(BaseModel):
    title_es: str
    title_en: str
    body_es: str
    body_en: str
    hashtags: list[str] = Field(min_length=3, max_length=5)


class SoundCue(BaseModel):
    """Song the user adds in each app (lyrics line): the video itself is silent."""

    title: str
    artist: str
    start_seconds: float = Field(ge=0)
    end_seconds: float = Field(gt=0)
    style: str = ""


# --- storyboard --------------------------------------------------------------


class Storyboard(BaseModel):
    title_es: str
    title_en: str
    hook_es: str
    summary_en: str
    keywords: list[str]
    pattern: PatternName | None = None  # how the idea is told
    accent: Accent = "blue"  # kept for saved drafts; every video is drawn in the brand blue
    audio_rights: Literal["original", "library_only", "none"] = "none"
    repo_url: str | None = None
    footage_path: str | None = None
    sound: SoundCue | None = None
    beats: list[Beat]
    example: ExampleBlock | None = None
    platform_texts: dict[Platform, PlatformTextDraft]

    @property
    def uses_footage(self) -> bool:
        return self.footage_path is not None

    @field_validator("pattern", mode="before")
    @classmethod
    def _known_pattern(cls, v: Any) -> str | None:
        return pattern_key(v)

    @field_validator("footage_path")
    @classmethod
    def _safe_footage_path(cls, v: str | None) -> str | None:
        return None if v is None else _validate_safe_relative(v)

    @model_validator(mode="after")
    def _check(self) -> Storyboard:
        if self.footage_path is not None:
            if not 1 <= len(self.beats) <= MAX_BEATS:
                raise ValueError(f"need 1-{MAX_BEATS} beats, got {len(self.beats)}")
            if any(b.kind != "footage" for b in self.beats):
                raise ValueError("footage storyboard beats must all have kind 'footage'")
            if es_word_count(self) < 1:
                raise ValueError("footage narration must contain at least 1 word")
        else:
            if any(b.kind == "footage" for b in self.beats):
                raise ValueError("footage beats require footage_path")
            if not MIN_BEATS <= len(self.beats) <= MAX_BEATS:
                raise ValueError(f"need {MIN_BEATS}-{MAX_BEATS} beats, got {len(self.beats)}")
            first, last = self.beats[0], self.beats[-1]
            if first.kind != "title_card":
                raise ValueError("first beat must be a title_card")
            if first.est_seconds > MAX_FIRST_BEAT_SECONDS:
                raise ValueError(f"first beat est_seconds must be <= {MAX_FIRST_BEAT_SECONDS}")
            if last.kind != "cta":
                raise ValueError("last beat must be a cta")
            words = es_word_count(self)
            if not MIN_ES_WORDS <= words <= MAX_ES_WORDS:
                raise ValueError(
                    f"ES narration has {words} words; must be {MIN_ES_WORDS}-{MAX_ES_WORDS}"
                )
        missing = set(Platform) - set(self.platform_texts)
        if missing:
            raise ValueError(f"platform_texts missing: {sorted(p.value for p in missing)}")
        return self


def es_word_count(sb: Storyboard) -> int:
    return sum(count_words(b.narration_es) for b in sb.beats)


def storyboard_json_schema() -> dict[str, Any]:
    """JSON Schema for ``--json-schema`` (Claude) and Gemini structured output.

    ``params`` stays a generic object; per-kind validation happens in Python.
    Footage fields are omitted so LLM authors only emit animated (HTML scene) storyboards.
    """
    schema = Storyboard.model_json_schema()
    props = schema.get("properties")
    if isinstance(props, dict):
        props.pop("footage_path", None)
        props.pop("sound", None)
        schema.get("$defs", {}).pop("SoundCue", None)
    beat_def = schema.get("$defs", {}).get("Beat", {})
    kind_prop = beat_def.get("properties", {}).get("kind", {})
    if isinstance(kind_prop.get("enum"), list):
        kind_prop["enum"] = [k for k in kind_prop["enum"] if k != "footage"]
    return schema
