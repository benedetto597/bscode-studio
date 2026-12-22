"""The Python on screen: a standalone program with validated names that really runs."""

from __future__ import annotations

import ast
import builtins
import keyword
import re
import unicodedata
from string import Template
from typing import Literal

from pydantic import BaseModel, field_validator

from bscode_studio.terminal_art.spec import FPS, NAME

MAX_FUNC, MAX_SUBJECT = 12, 8
MAX_LINE_CHARS = 57
RAMP = "   .:-=+*"
_IDENT = re.compile(r"^[a-z][a-z0-9_]*$")

CLIP = r"""# $name | pip install pillow
from os import system
from shutil import get_terminal_size
from time import time

from PIL import Image

FPS = $fps
RAMP = "$ramp"
NAME = "$name"
W, H = get_terminal_size()
COLS = min(W, (H - 1) * 7 // 4)
ROWS = COLS * 4 // 7
$subject = Image.open("$media")


def $func(t):
    $subject.seek(int(t * FPS) % $subject.n_frames)
    img = $subject.convert("RGB").resize((COLS, ROWS), 4)
    pixel, out = img.load(), "\x1b[H"
    for y in range(ROWS):
        for x in range(COLS):
            r, g, b = pixel[x, y]
            c = NAME[(x + 7 * y) % len(NAME)]
            if max(r, g, b) < 180:
                c = RAMP[max(r, g, b) * len(RAMP) // 180]
            out += f"\x1b[48;2;{r//2};{g//2};{b//2}m"
            out += f"\x1b[38;2;{r};{g};{b}m{c}"
        out += "\x1b[0m\n"
    return out


if __name__ == "__main__":
    system("cls || clear")
    while True:
        print($func(time()), end="", flush=True)
"""

STILL = r"""# $name | pip install pillow
from math import cos, sin, tau
from os import system
from shutil import get_terminal_size
from time import time

from PIL import Image

SECONDS = $seconds
RAMP = "$ramp"
NAME = "$name"
W, H = get_terminal_size()
COLS = min(W, (H - 1) * 7 // 4)
ROWS = COLS * 4 // 7
$subject = Image.open("$media").convert("RGB")


def $func(t):
    a = tau * t / SECONDS
    dx, dy = 24 + 24 * sin(a), 24 + 24 * cos(a)
    box = (dx, dy, dx + 492, dy + 568)
    img = $subject.resize((COLS, ROWS), 4, box)
    pixel, out = img.load(), "\x1b[H"
    for y in range(ROWS):
        for x in range(COLS):
            ola = 0.8 + cos(2 * a - 0.05 * (x + y)) / 5
            r, g, b = (int(v * ola) for v in pixel[x, y])
            c = NAME[(x + 7 * y) % len(NAME)]
            if max(r, g, b) < 180:
                c = RAMP[max(r, g, b) * len(RAMP) // 180]
            out += f"\x1b[48;2;{r//2};{g//2};{b//2}m"
            out += f"\x1b[38;2;{r};{g};{b}m{c}"
        out += "\x1b[0m\n"
    return out


if __name__ == "__main__":
    system("cls || clear")
    while True:
        print($func(time()), end="", flush=True)
"""


def _template_words() -> frozenset[str]:
    """Every name bound, imported or read in the templates (except func/subject)."""
    sentinels = ("_func_placeholder_", "_subject_placeholder_")
    values = {
        "name": NAME,
        "fps": FPS,
        "seconds": 10,
        "ramp": RAMP,
        "func": sentinels[0],
        "subject": sentinels[1],
        "media": "x.webp",
    }
    words: set[str] = set()
    for template in (CLIP, STILL):
        tree = ast.parse(Template(template).substitute(values))
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                words.add(node.id)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    words.add(alias.asname or alias.name.split(".")[0])
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                words.add(node.name)
            elif isinstance(node, ast.arg):
                words.add(node.arg)
    return frozenset(words - set(sentinels))


_RESERVED = _template_words() | set(keyword.kwlist) | set(keyword.softkwlist) | set(dir(builtins))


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
    media = f"{names.func}.{'png' if kind == 'still' else 'webp'}"
    text = Template(STILL if kind == "still" else CLIP).substitute(
        name=NAME,
        fps=FPS,
        seconds=f"{seconds:g}",
        ramp=RAMP,
        func=names.func,
        subject=names.subject,
        media=media,
    )
    longest = max(len(line) for line in text.splitlines())
    if longest > MAX_LINE_CHARS:
        raise ValueError(f"script line has {longest} characters")
    return text
