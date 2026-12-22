"""The Python on screen: a fixed program with validated names. It is saved and really runs."""

from __future__ import annotations

import builtins
import keyword
import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, field_validator

from bscode_studio.terminal_art.spec import COLS, FPS, NAME, ROWS

MAX_FUNC, MAX_SUBJECT = 12, 8
MAX_LINE_CHARS = 57
RAMP = " .:-=+*"
_IDENT = re.compile(r"^[a-z][a-z0-9_]*$")
_KIT = frozenset({"brand", "clip", "loop", "shade", "still", "weave"})
_LOCALS = frozenset({"t", "chars", "luz"})
_RESERVED = _KIT | _LOCALS | set(keyword.kwlist) | set(keyword.softkwlist) | set(dir(builtins))

CLIP = """\
# {name}
from terminal import brand, clip, loop, shade, weave

FPS = {fps}
SECONDS = {seconds}
COLS, ROWS = {cols}, {rows}
RAMP = "{ramp}"
NAME = "{name}"


@loop(SECONDS, FPS)
def {func}(t):
    {subject} = clip("{media}", t, COLS, ROWS)
    chars = shade({subject}.light / 0.4, RAMP)
    luz = {subject}.light > 0.4
    chars[luz] = weave(NAME, COLS, ROWS)[luz]
    return chars, brand({subject})
"""
STILL = """\
# {name}
from terminal import brand, loop, shade, still, weave

FPS = {fps}
SECONDS = {seconds}
COLS, ROWS = {cols}, {rows}
RAMP = "{ramp}"
NAME = "{name}"


@loop(SECONDS, FPS)
def {func}(t):
    {subject} = still("{media}", COLS, ROWS)
    {subject} = {subject}.sway(t / SECONDS)
    chars = shade({subject}.light / 0.4, RAMP)
    luz = {subject}.light > 0.4
    chars[luz] = weave(NAME, COLS, ROWS)[luz]
    return chars, brand({subject})
"""


def identifier(text: str, limit: int, fallback: str) -> str:
    """A short snake_case ASCII identifier made from free text (``Olas del mar`` -> ``olas``)."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    words = [w for w in re.split(r"[^a-z0-9]+", ascii_text.lower()) if w and not w[0].isdigit()]
    usable = [w for w in words if 3 <= len(w) <= limit and w not in _RESERVED and w not in _STOP]
    return usable[0] if usable else fallback


_STOP = frozenset(
    "del las los una unos unas con por para que como sin sobre the and for with from this that "
    "video reel reels short shorts tiktok instagram youtube official oficial www com".split()
)


class ScriptNames(BaseModel):
    """The only words of the program that change from one reference to another."""

    func: str
    subject: str

    @field_validator("func", "subject")
    @classmethod
    def _identifier(cls, v: str, info) -> str:
        limit = MAX_FUNC if info.field_name == "func" else MAX_SUBJECT
        if len(v) > limit or not _IDENT.match(v) or v in _RESERVED:
            raise ValueError(
                f"{info.field_name} must be a snake_case ASCII name of at most {limit} letters "
                "that is not a Python word"
            )
        return v

    @property
    def filename(self) -> str:
        return f"{self.func}.py"


def names_from(text: str) -> ScriptNames:
    func = identifier(text, MAX_FUNC, "escena")
    return ScriptNames(func=func, subject="arte" if func != "arte" else "luces")


def build_script(names: ScriptNames, kind: Literal["still", "clip"], seconds: float) -> str:
    """The full program for a reference. ``seconds`` is the length of the finished loop."""
    if names.func == names.subject:
        raise ValueError("func and subject must be different names")
    media = f"{names.func}.{'png' if kind == 'still' else 'mp4'}"
    text = (STILL if kind == "still" else CLIP).format(
        name=NAME,
        fps=FPS,
        seconds=f"{seconds:g}",
        cols=COLS,
        rows=ROWS,
        ramp=RAMP,
        func=names.func,
        subject=names.subject,
        media=media,
    )
    longest = max(len(line) for line in text.splitlines())
    if longest > MAX_LINE_CHARS:
        raise ValueError(f"script line has {longest} characters")
    return text
