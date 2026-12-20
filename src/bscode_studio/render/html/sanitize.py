"""Allowlist sanitizer for LLM-written ``custom`` beat fragments (spec §5.3).

Anything outside the allowlist raises :class:`UnsafeFragment` instead of being silently
stripped, so the author gets the reason back and can retry (or the beat falls back).
The output is re-serialized from the parsed tokens: text and attribute values are escaped
again and ``style`` is rebuilt from allowlisted declarations only.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser

MAX_CHARS = 12_000
MAX_ELEMENTS = 200

ELEMENTS = frozenset("div span p b i em strong svg path circle rect line polyline g text".split())
# HTMLParser lowercases attribute names; map back to the SVG spelling on output.
ATTRIBUTES = {
    name.lower(): name
    for name in (
        "class style viewBox d cx cy r x y width height points fill stroke stroke-width"
    ).split()
}
STYLE_PROPERTIES = frozenset(
    (
        "color background background-color border border-radius opacity transform "
        "transform-origin animation animation-delay animation-duration width height left "
        "top right bottom position display gap padding margin font-size font-weight "
        "letter-spacing text-align filter box-shadow stroke-dasharray stroke-dashoffset "
        # layout helpers (no fetch, no script surface)
        "flex-direction align-items justify-content line-height font-family text-transform"
    ).split()
)
POSITIONS = frozenset({"absolute", "relative", "static"})
# CSS functions that only draw (colors, math, transforms, gradients, filters, easing).
# Anything else is refused: image-set(), cross-fade(), element(), paint()... can load or
# show a resource, and url() is refused outright.
FUNCTIONS = frozenset(
    (
        "rgb rgba hsl hsla color-mix var calc min max clamp "
        "translate translatex translatey translate3d scale scalex scaley rotate rotatez "
        "skew skewx skewy matrix "
        "linear-gradient radial-gradient conic-gradient repeating-linear-gradient "
        "repeating-radial-gradient "
        "cubic-bezier steps "
        "blur brightness contrast drop-shadow grayscale hue-rotate invert opacity saturate sepia"
    ).split()
)
RESERVED_CLASSES = frozenset({"pill"})  # section pills belong to the engine

_CLASS_TOKEN = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
_DECL = re.compile(r"^([a-zA-Z-]+)\s*:\s*(.+)$", re.DOTALL)
_TIME = re.compile(r"^(-?\d*\.?\d+)(ms|s)$")
_FUNCTION = re.compile(r"([A-Za-z_-][A-Za-z0-9_-]*)\s*\(")
_FORBIDDEN_VALUE = re.compile(r"url\s*\(|expression\s*\(|javascript:|@import|[\\<>{}]", re.I)


class UnsafeFragment(ValueError):
    """The fragment uses something outside the allowlist."""


def _seconds(token: str) -> float | None:
    m = _TIME.match(token)
    if m is None:
        return None
    value = float(m.group(1))
    return value / 1000 if m.group(2) == "ms" else value


def _fmt(seconds: float) -> str:
    return f"{round(seconds, 4):g}s"


def _check_functions(value: str, where: str) -> None:
    for name in _FUNCTION.findall(value):
        if name.lower() not in FUNCTIONS:
            raise UnsafeFragment(f"CSS function not allowed in {where}: {name}()")


def _split_top_level(value: str) -> list[str]:
    """Split on commas outside parentheses (``cubic-bezier(.2,.8,.2,1)`` stays whole)."""
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(value):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            parts.append(value[start:i])
            start = i + 1
    parts.append(value[start:])
    return parts


def _shift_animation(value: str, offset: float) -> str:
    """Add ``offset`` to the delay of each comma-separated animation (the second time
    token; a missing delay becomes ``offset``)."""
    shifted = []
    for part in _split_top_level(value):
        tokens = part.split()
        times = [i for i, tok in enumerate(tokens) if _seconds(tok) is not None]
        if len(times) >= 2:
            i = times[1]
            tokens[i] = _fmt(_seconds(tokens[i]) + offset)  # type: ignore[operator]
        elif len(times) == 1:
            tokens.insert(times[0] + 1, _fmt(offset))
        shifted.append(" ".join(tokens))
    return ", ".join(shifted)


def _clean_style(raw: str, offset: float) -> str:
    if "@" in raw or "\\" in raw:
        raise UnsafeFragment("style must not contain '@' or backslashes")
    decls: list[str] = []
    for chunk in raw.split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        m = _DECL.match(chunk)
        if m is None:
            raise UnsafeFragment(f"bad style declaration: {chunk[:40]!r}")
        prop, value = m.group(1).lower(), " ".join(m.group(2).split())
        if prop not in STYLE_PROPERTIES:
            raise UnsafeFragment(f"style property not allowed: {prop}")
        if _FORBIDDEN_VALUE.search(value):
            raise UnsafeFragment(f"style value not allowed for {prop}: {value[:40]!r}")
        _check_functions(value, prop)
        if prop == "position" and value.lower() not in POSITIONS:
            raise UnsafeFragment(f"position not allowed: {value}")
        if offset and prop == "animation":
            value = _shift_animation(value, offset)
        elif offset and prop == "animation-delay":
            value = ", ".join(_fmt((_seconds(v.strip()) or 0.0) + offset) for v in value.split(","))
        decls.append(f"{prop}: {value}")
    return "; ".join(decls)


def _clean_class(raw: str) -> str:
    tokens = raw.split()
    for tok in tokens:
        if not _CLASS_TOKEN.match(tok) or tok.lower() in RESERVED_CLASSES:
            raise UnsafeFragment(f"class not allowed: {tok[:30]!r}")
    return " ".join(tokens)


class _Sanitizer(HTMLParser):
    def __init__(self, offset: float) -> None:
        super().__init__(convert_charrefs=True)
        self.time_offset = offset  # not "offset": HTMLParser uses that for its position
        self.out: list[str] = []
        self.stack: list[str] = []
        self.elements = 0

    def _open(self, tag: str, attrs: list[tuple[str, str | None]], *, close: bool) -> str:
        if tag not in ELEMENTS:
            raise UnsafeFragment(f"element not allowed: <{tag}>")
        self.elements += 1
        if self.elements > MAX_ELEMENTS:
            raise UnsafeFragment(f"more than {MAX_ELEMENTS} elements")
        parts = [tag]
        for name, value in attrs:
            canonical = ATTRIBUTES.get(name)
            if canonical is None:
                raise UnsafeFragment(f"attribute not allowed: {name}")
            value = value or ""
            if canonical == "style":
                value = _clean_style(value, self.time_offset)
            elif canonical == "class":
                value = _clean_class(value)
            elif _FORBIDDEN_VALUE.search(value):
                raise UnsafeFragment(f"value not allowed for {canonical}: {value[:40]!r}")
            else:
                _check_functions(value, canonical)
            parts.append(f'{canonical}="{html.escape(value, quote=True)}"')
        return "<" + " ".join(parts) + ("/>" if close else ">")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.out.append(self._open(tag, attrs, close=False))
        self.stack.append(tag)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.out.append(self._open(tag, attrs, close=True))

    def handle_endtag(self, tag: str) -> None:
        if not self.stack or self.stack[-1] != tag:
            raise UnsafeFragment(f"unbalanced closing tag </{tag}>")
        self.stack.pop()
        self.out.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        self.out.append(html.escape(data, quote=False))

    def handle_comment(self, data: str) -> None:
        raise UnsafeFragment("comments are not allowed")

    def handle_decl(self, decl: str) -> None:
        raise UnsafeFragment("declarations are not allowed")

    def handle_pi(self, data: str) -> None:
        raise UnsafeFragment("processing instructions are not allowed")

    def unknown_decl(self, data: str) -> None:
        raise UnsafeFragment("CDATA and unknown declarations are not allowed")


def sanitize_fragment(fragment: str, *, time_offset: float = 0.0) -> str:
    """Return the fragment re-serialized from allowlisted parts, with every animation
    delay shifted by ``time_offset`` seconds (beats run on the video's absolute clock).
    Raises :class:`UnsafeFragment` on anything outside the allowlist."""
    if len(fragment) > MAX_CHARS:
        raise UnsafeFragment(f"fragment longer than {MAX_CHARS} characters")
    parser = _Sanitizer(time_offset)
    parser.feed(fragment)
    parser.close()
    if parser.stack:
        raise UnsafeFragment(f"unclosed element <{parser.stack[-1]}>")
    if parser.elements == 0:
        raise UnsafeFragment("fragment has no HTML elements")
    return "".join(parser.out)
