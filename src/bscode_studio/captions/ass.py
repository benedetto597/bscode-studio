"""ASS (Advanced SubStation) karaoke captions for burn-in."""

from __future__ import annotations

from bscode_studio.brand import Brand
from bscode_studio.captions.srt import clean_words
from bscode_studio.voice.transcribe import Word

MAX_LINE_CHARS = 22
_STRONG = (".", "!", "?", "…")
_WEAK = (",", ";", ":")


def hex_to_ass(color: str) -> str:
    """Convert ``#rrggbb`` to ASS ``&H00BBGGRR``."""
    c = color.lstrip("#")
    return f"&H00{c[4:6]}{c[2:4]}{c[0:2]}".upper()


def group_words(
    words: list[Word], max_words: int = 5, min_words: int = 2, gap: float = 0.6
) -> list[list[Word]]:
    """Group words into caption cues; break on sentence punctuation, gaps and max size.

    Weak punctuation (comma, semicolon, colon) only breaks once the group has min_words.
    """
    groups: list[list[Word]] = []
    cur: list[Word] = []
    for w in clean_words(words):
        if cur and w.start - cur[-1].end > gap:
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


def _break_index(texts: list[str]) -> int | None:
    """Index of the word that starts line 2, or None if one line is enough."""
    if len(" ".join(texts)) <= MAX_LINE_CHARS or len(texts) < 2:
        return None
    return min(
        range(1, len(texts)),
        key=lambda i: abs(len(" ".join(texts[:i])) - len(" ".join(texts[i:]))),
    )


def _dialogue(group: list[Word]) -> str:
    start, end = group[0].start, group[-1].end
    # Cumulative rounding keeps the \k sum within rounding error of the span.
    bounds = [round(w.start * 100) for w in group] + [round(end * 100)]
    texts = [_escape(w.text) for w in group]
    brk = _break_index(texts)
    parts = []
    for i, text in enumerate(texts):
        k = max(0, bounds[i + 1] - bounds[i])
        sep = "" if i == 0 else ("\\N" if i == brk else " ")
        parts.append(f"{sep}{{\\k{k}}}{text}")
    return f"Dialogue: 0,{_ts(start)},{_ts(end)},Cap,,0,0,0,,{''.join(parts)}"


def build_ass(words: list[Word], brand: Brand, width: int = 1080, height: int = 1920) -> str:
    # libass: text starts in SecondaryColour and switches to PrimaryColour as \k fires,
    # so Primary carries the highlight (accent) and Secondary the unspoken text (fg).
    primary = hex_to_ass(brand.accent)
    secondary = hex_to_ass(brand.fg)
    outline = hex_to_ass(brand.bg)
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
        f"Style: Cap,{brand.font_sans},64,{primary},{secondary},{outline},{outline},"
        "-1,0,0,0,100,100,0,0,1,5,3,2,90,90,540,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines = [_dialogue(g) for g in group_words(words)]
    return header + "\n".join(lines) + "\n"
