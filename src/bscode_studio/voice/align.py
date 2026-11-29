"""Map each storyboard beat's narration to a time span in the spoken take.

Real speech differs from the script (ad-libs, numbers spoken as words, ASR errors), so the
script and the transcript are compared token by token with difflib. Beats that cannot be
matched get spans interpolated from their neighbours; every beat always ends up with a
positive duration and the spans are contiguous over [0, total].
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass, field

from bscode_studio.voice.transcribe import Word

__all__ = ["LOW_CONFIDENCE", "BeatTiming", "Word", "align", "normalize", "nudge"]

LOW_CONFIDENCE = 0.8
_FUZZY_RATIO = 0.8
_MIN_BEAT = 1.0


@dataclass
class BeatTiming:
    start: float
    end: float
    confidence: float
    words: list[Word] = field(default_factory=list)


def normalize(token: str) -> str:
    """Lowercase, strip accents and drop everything but ASCII letters and digits."""
    base = unicodedata.normalize("NFKD", token.lower())
    base = "".join(c for c in base if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", base)


def _match_tokens(script: list[str], spoken: list[str]) -> dict[int, int]:
    """Map script index -> spoken index.

    Exact matches come from difflib's matching blocks. Inside a "replace" opcode, tokens are
    paired by position and also count as matched when their similarity ratio is >= 0.8
    (accent/spelling variants, small ASR errors). Numbers spoken as words never match.
    """
    sm = difflib.SequenceMatcher(None, script, spoken, autojunk=False)
    mapping: dict[int, int] = {}
    for tag, a0, a1, b0, b1 in sm.get_opcodes():
        if tag == "equal":
            mapping.update({a0 + k: b0 + k for k in range(a1 - a0)})
        elif tag == "replace":
            for k in range(min(a1 - a0, b1 - b0)):
                a, b = script[a0 + k], spoken[b0 + k]
                if difflib.SequenceMatcher(None, a, b).ratio() >= _FUZZY_RATIO:
                    mapping[a0 + k] = b0 + k
    return mapping


def _enforce_min_span(starts: list[float], total: float, min_beat: float) -> list[float]:
    n = len(starts)
    m = min(min_beat, total / n)
    out = [0.0] + [min(max(s, 0.0), total) for s in starts[1:]]
    for i in range(1, n):  # forward: each beat at least m long, boundaries non-decreasing
        out[i] = max(out[i], out[i - 1] + m)
    for i in range(n - 1, 0, -1):  # backward: leave room for the following beats
        limit = (out[i + 1] if i + 1 < n else total) - m
        out[i] = min(out[i], limit)
    return out


def _assign_words(timings: list[BeatTiming], words: list[Word]) -> None:
    for t in timings:
        t.words = []
    for w in words:
        idx = 0
        for i, t in enumerate(timings):
            if w.start >= t.start:
                idx = i
        timings[idx].words.append(w)


def _build(
    starts: list[float], confs: list[float], total: float, words: list[Word]
) -> list[BeatTiming]:
    starts = _enforce_min_span(starts, total, _MIN_BEAT)
    ends = starts[1:] + [total]
    timings = [BeatTiming(s, e, c) for s, e, c in zip(starts, ends, confs, strict=True)]
    _assign_words(timings, words)
    return timings


def align(beat_texts: list[str], words: list[Word], total: float) -> list[BeatTiming]:
    if not beat_texts:
        return []
    if total <= 0:
        raise ValueError("total must be positive")
    n = len(beat_texts)
    beat_tokens = [[t for t in (normalize(x) for x in text.split()) if t] for text in beat_texts]
    weights = [max(len(toks), 1) for toks in beat_tokens]

    script = [(i, tok) for i, toks in enumerate(beat_tokens) for tok in toks]
    spoken_idx = [i for i, w in enumerate(words) if normalize(w.text)]
    spoken = [normalize(words[i].text) for i in spoken_idx]
    mapping = _match_tokens([t for _, t in script], spoken) if script and spoken else {}

    matched = [0] * n
    first_start: list[float | None] = [None] * n
    last_end: list[float | None] = [None] * n
    for s_idx, sp_idx in sorted(mapping.items()):
        beat = script[s_idx][0]
        matched[beat] += 1
        if first_start[beat] is None:
            first_start[beat] = words[spoken_idx[sp_idx]].start
        last_end[beat] = words[spoken_idx[sp_idx]].end
    confs = [matched[i] / len(beat_tokens[i]) if beat_tokens[i] else 1.0 for i in range(n)]

    # Known starts: beat 0 is forced to 0; index n is the end sentinel. Monotonic by clamping.
    known: dict[int, float] = {0: 0.0, n: total}
    last = 0.0
    for i in range(1, n):
        s = first_start[i]
        # A stray match (e.g. one "de") must not pin a beat: need >= 30 % or >= 2 tokens.
        strong = matched[i] >= 2 or (beat_tokens[i] and matched[i] / len(beat_tokens[i]) >= 0.3)
        if s is not None and strong:
            last = max(last, min(s, total))
            known[i] = last
    starts = [0.0] * n
    keys = sorted(known)
    for a, b in zip(keys, keys[1:], strict=False):
        # Unmatched beats start where the anchored beat's last matched word ends, if inside.
        origin = known[a]
        end_a = last_end[a]
        if b - a > 1 and end_a is not None and known[a] <= end_a <= known[b]:
            origin = end_a
        starts[a] = known[a]
        lo = a + 1 if origin != known[a] else a
        span_w = sum(weights[lo:b])
        acc = 0
        for i in range(lo, b):
            starts[i] = origin + (known[b] - origin) * acc / span_w
            acc += weights[i]
    return _build(starts, confs, total, words)


def nudge(
    timings: list[BeatTiming], boundary: int, delta: float, min_beat: float = _MIN_BEAT
) -> list[BeatTiming]:
    """Move the boundary between beats `boundary` and `boundary + 1` by `delta` seconds.

    Clamped so neither neighbour gets shorter than `min_beat`; returns a new list.
    """
    if not 0 <= boundary < len(timings) - 1:
        raise IndexError(f"no boundary {boundary}")
    left, right = timings[boundary], timings[boundary + 1]
    lo, hi = left.start + min_beat, right.end - min_beat
    if lo > hi:
        return list(timings)
    new = min(max(left.end + delta, lo), hi)
    out = list(timings)
    out[boundary] = BeatTiming(left.start, new, left.confidence)
    out[boundary + 1] = BeatTiming(new, right.end, right.confidence)
    pool = left.words + right.words
    first, last = out[boundary], out[boundary + 1]
    first.words = [w for w in pool if w.start < new]
    last.words = [w for w in pool if w.start >= new]
    return out
