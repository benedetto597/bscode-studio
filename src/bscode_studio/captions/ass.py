"""ASS captions for burn-in: short phrases (1-3 words) that pop in, keywords in accent."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from bscode_studio.brand import Brand
from bscode_studio.brand_tokens import DEEP
from bscode_studio.captions.srt import clean_words
from bscode_studio.storyboard.schema import KeywordParams, Storyboard, TitleCardParams
from bscode_studio.voice.transcribe import Word

MAX_WORDS = 3
MAX_CHARS = 16
MIN_TERM_CHARS = 4  # shorter words ("de", "una") are never colored
FADE_MS = 120
_STRONG = (".", "!", "?", "…")
_WEAK = (",", ";", ":")


def hex_to_ass(color: str) -> str:
    """Convert ``#rrggbb`` to ASS ``&H00BBGGRR``."""
    c = color.lstrip("#")
    return f"&H00{c[4:6]}{c[2:4]}{c[0:2]}".upper()


def norm_word(text: str) -> str:
    """Lowercase, accents and punctuation removed: how caption words are matched."""
    folded = unicodedata.normalize("NFKD", text.casefold())
    return re.sub(r"[^0-9a-z]", "", "".join(c for c in folded if not unicodedata.combining(c)))


def group_words(
    words: list[Word],
    max_words: int = MAX_WORDS,
    max_chars: int = MAX_CHARS,
    min_words: int = 1,
    gap: float = 0.6,
) -> list[list[Word]]:
    """Group words into cues: break on punctuation, pauses, ``max_words`` and ``max_chars``.

    Weak punctuation (comma, semicolon, colon) only breaks once the group has
    ``min_words``. A single word longer than ``max_chars`` stands alone.
    """
    groups: list[list[Word]] = []
    cur: list[Word] = []
    for w in clean_words(words):
        if cur and (
            w.start - cur[-1].end > gap or len(" ".join(x.text for x in [*cur, w])) > max_chars
        ):
            groups.append(cur)
            cur = []
        cur.append(w)
        t = w.text
        if (
            len(cur) >= max_words
            or t.endswith(_STRONG)
            or (t.endswith(_WEAK) and len(cur) >= min_words)
        ):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    return groups


def emphasis_terms(sb: Storyboard) -> set[str]:
    """Words drawn in the accent color: title emphasis, keyword words and section labels."""
    phrases: list[str] = []
    for beat in sb.beats:
        params = beat.typed_params
        if isinstance(params, TitleCardParams):
            phrases.extend(params.emphasis)
        elif isinstance(params, KeywordParams):
            phrases.append(params.word)
        if beat.section:
            phrases.append(beat.section)
    return _terms(phrases)


def _terms(phrases: Iterable[str]) -> set[str]:
    return {
        n
        for phrase in phrases
        for tok in phrase.split()
        if len(n := norm_word(tok)) >= MIN_TERM_CHARS
    }


def _escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("{", "\\{")
        .replace("}", "\\}")
        .replace("\r", " ")
        .replace("\n", " ")
    )


def _ts(seconds: float) -> str:
    cs = max(0, round(seconds * 100))
    h, rem = divmod(cs, 360_000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _color(hex_color: str) -> str:
    return f"&H{hex_to_ass(hex_color)[4:]}&"


def _dialogue(group: list[Word], emphasis: set[str], accent: str, fg: str) -> str:
    parts = []
    for w in group:
        text = _escape(w.text)
        if norm_word(w.text) in emphasis:
            text = f"{{\\c{_color(accent)}}}{text}{{\\c{_color(fg)}}}"
        parts.append(text)
    body = f"{{\\fad({FADE_MS},0)}}" + " ".join(parts)
    return f"Dialogue: 0,{_ts(group[0].start)},{_ts(group[-1].end)},Cap,,0,0,0,,{body}"


def build_ass(
    words: list[Word],
    brand: Brand,
    *,
    emphasis: Iterable[str] = (),
    accent: str | None = None,
    width: int = 1080,
    height: int = 1920,
) -> str:
    """Burn-in captions: Inter Bold 76, white with a dark outline, under the content zone
    (y 684..730 of 960) and above the platform UI."""
    fg = hex_to_ass(brand.fg)
    outline = hex_to_ass(DEEP)
    shadow = "&H80" + hex_to_ass(DEEP)[4:]  # half-transparent deep shadow
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {width}\n"
        f"PlayResY: {height}\n"
        "WrapStyle: 2\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Cap,{brand.font_sans},76,{fg},{fg},{outline},{shadow},"
        "-1,0,0,0,100,100,0,0,1,6,2,2,90,90,460,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    terms = {norm_word(t) for t in emphasis} - {""}
    color = accent or brand.accent
    lines = [_dialogue(g, terms, color, brand.fg) for g in group_words(words)]
    return header + "\n".join(lines) + "\n"
