"""The lyric fragment rewritten as code, plus the visual style it is rendered with."""

from __future__ import annotations

import unicodedata
from typing import Literal

from pydantic import BaseModel, Field, model_validator

Style = Literal["sql", "editor"]
STYLES: tuple[Style, ...] = ("sql", "editor")  # C (data) and A (editor), rotating
STYLE_LANGUAGES: dict[Style, tuple[str, ...]] = {
    "sql": ("sql", "python"),
    "editor": ("javascript",),
}
MAX_CODE_LINES = 16
MAX_LINE_CHARS = 34


class CodeLine(BaseModel):
    lyric: int = Field(ge=0)  # index of the lyric line it is typed with
    code: str


class LyricsCode(BaseModel):
    language: Literal["sql", "python", "javascript"]
    filename: str = Field(min_length=3, max_length=28)
    lines: list[CodeLine] = Field(min_length=1, max_length=MAX_CODE_LINES)

    @model_validator(mode="after")
    def _check(self) -> LyricsCode:
        last = -1
        for n, line in enumerate(self.lines, start=1):
            if len(line.code) > MAX_LINE_CHARS:
                raise ValueError(f"line {n} has {len(line.code)} chars (max {MAX_LINE_CHARS})")
            if any(unicodedata.category(ch) in ("Cc", "Zl", "Zp") for ch in line.code):
                raise ValueError(f"line {n} must be one line without tabs or control characters")
            if line.lyric < last:
                raise ValueError(f"line {n}: lyric indexes must not go backwards")
            last = line.lyric
        return self

    def check_against(self, lyric_count: int, style: Style) -> None:
        if self.language not in STYLE_LANGUAGES[style]:
            allowed = ", ".join(STYLE_LANGUAGES[style])
            raise ValueError(f"style {style} needs language {allowed}, got {self.language}")
        used = {line.lyric for line in self.lines}
        missing = [i for i in range(lyric_count) if i not in used]
        if missing:
            raise ValueError(f"every lyric line needs code; missing indexes {missing}")
        if max(used) >= lyric_count:
            raise ValueError(f"lyric index {max(used)} is out of range 0..{lyric_count - 1}")


def lyrics_code_schema() -> dict:
    return LyricsCode.model_json_schema()


def next_style(previous_lyrics_drafts: int) -> Style:
    return STYLES[previous_lyrics_drafts % len(STYLES)]
