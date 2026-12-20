"""Pick the 8-20 s piece of the song that becomes the video (the chorus by default)."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from bscode_studio.lyrics.source import LyricLine, LyricsError

MIN_SECONDS, MAX_SECONDS = 8.0, 20.0
MAX_LINES = 8
TAIL_SECONDS = 1.8  # hold the last line so the status chip is seen
_NORM_RE = re.compile(r"[^\w]+")


@dataclass(frozen=True)
class Fragment:
    start: float  # absolute song time where the video begins
    end: float  # absolute song time where the video ends
    lines: list[LyricLine]  # times relative to ``start``

    @property
    def duration(self) -> float:
        return round(self.end - self.start, 3)


def _norm(text: str) -> str:
    return _NORM_RE.sub(" ", text.lower()).strip()


def _line_end(lines: list[LyricLine], i: int, song_end: float | None) -> float:
    if i + 1 < len(lines):
        return lines[i + 1].t
    return song_end if song_end else lines[i].t + 4.0


def _window(lines: list[LyricLine], first: int, song_end: float | None) -> Fragment:
    start = lines[first].t
    picked: list[LyricLine] = []
    end = start
    for i in range(first, len(lines)):
        if picked and (lines[i].t - start >= MAX_SECONDS or len(picked) >= MAX_LINES):
            break
        picked.append(lines[i])
        end = min(_line_end(lines, i, song_end), lines[i].t + 6.0)
        if end - start >= MAX_SECONDS:
            end = start + MAX_SECONDS
            break
    end = max(end, start + MIN_SECONDS) if song_end is None else end
    return Fragment(
        start=round(start, 3),
        end=round(min(end + TAIL_SECONDS, start + MAX_SECONDS + TAIL_SECONDS), 3),
        lines=[LyricLine(round(ln.t - start, 3), ln.text) for ln in picked],
    )


def pick_fragment(
    lines: list[LyricLine],
    start: float | None = None,
    end: float | None = None,
    song_end: float | None = None,
) -> Fragment:
    """``start``/``end`` (song seconds) pick it explicitly; otherwise the most repeated
    line (the chorus hook) opens the window."""
    if not lines:
        raise LyricsError("no lyric lines")
    if start is not None:
        if end is not None and not MIN_SECONDS <= end - start <= MAX_SECONDS + 10:
            raise LyricsError(f"fragment must last {MIN_SECONDS:g}-{MAX_SECONDS + 10:g} s")
        inside = [ln for ln in lines if start - 0.5 <= ln.t < (end or start + MAX_SECONDS)]
        if not inside:
            raise LyricsError("no lyric lines inside the requested fragment")
        # An explicit end is where the singing stops; the tail (status chip) comes after it,
        # as in _window.
        stop = (
            end + TAIL_SECONDS
            if end is not None
            else _window(lines, lines.index(inside[0]), song_end).end
        )
        return Fragment(
            start=round(start, 3),
            end=round(stop, 3),
            lines=[LyricLine(round(max(ln.t - start, 0.0), 3), ln.text) for ln in inside],
        )
    counts = Counter(_norm(ln.text) for ln in lines)
    best = max(range(len(lines)), key=lambda i: (counts[_norm(lines[i].text)], -i))
    if counts[_norm(lines[best].text)] < 2:
        best = 0
    return _window(lines, best, song_end)


def parse_clock(value: str | None) -> float | None:
    """``"0:47"``, ``"1:02.5"`` or ``"47"`` -> seconds."""
    if value is None or not str(value).strip():
        return None
    text = str(value).strip()
    if ":" in text:
        mins, _, secs = text.partition(":")
        return int(mins) * 60 + float(secs)
    return float(text)


def clock(seconds: float) -> str:
    whole = int(round(seconds))
    return f"{whole // 60}:{whole % 60:02d}"
