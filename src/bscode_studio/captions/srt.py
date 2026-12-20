"""SRT / VTT generation."""

from __future__ import annotations

import re

from bscode_studio.voice.align import BeatTiming
from bscode_studio.voice.transcribe import Word

_TS = re.compile(r"(\d\d:\d\d:\d\d),(\d{3})")


def fmt_ts(seconds: float, sep: str = ",") -> str:
    """Format seconds as HH:MM:SS,mmm (rounded to ms, never negative)."""
    ms = max(0, round(seconds * 1000))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def clean_words(words: list[Word]) -> list[Word]:
    """Drop empty words and clamp timings so they are monotonic and non-overlapping."""
    out: list[Word] = []
    prev_end = 0.0
    for w in words:
        text = " ".join(w.text.split())
        if not text:
            continue
        start = max(w.start, prev_end, 0.0)
        end = max(w.end, start + 0.05)
        out.append(Word(text, start, end, w.prob))
        prev_end = end
    return out


def _cue(index: int, start: float, end: float, text: str) -> str:
    return f"{index}\n{fmt_ts(start)} --> {fmt_ts(end)}\n{text}\n"


def words_to_srt(words: list[Word]) -> str:
    from bscode_studio.captions.ass import group_words

    cues = [
        _cue(i, g[0].start, g[-1].end, " ".join(w.text for w in g))
        # Side-file cues stay sentence-sized (up to 5 words), unlike the burned-in phrases.
        for i, g in enumerate(
            group_words(words, max_words=5, max_chars=10_000, min_words=2), start=1
        )
    ]
    return "\n".join(cues)


def beats_to_srt(texts: list[str], timings: list[BeatTiming]) -> str:
    cues = [
        _cue(i, t.start, t.end, " ".join(text.split()))
        for i, (text, t) in enumerate(zip(texts, timings, strict=True), start=1)
    ]
    return "\n".join(cues)


def srt_to_vtt(srt: str) -> str:
    blocks = []
    for block in re.split(r"\n\s*\n", srt.strip()):
        lines = block.splitlines()
        if lines and lines[0].strip().isdigit():
            lines = lines[1:]
        blocks.append(_TS.sub(r"\1.\2", "\n".join(lines)))
    return "WEBVTT\n\n" + "\n\n".join(blocks) + "\n"
