"""Is a valid storyboard also lively? What to tell its author when it is not.

These are matters of taste, so they cost one retry at most and never a draft."""

from __future__ import annotations

from itertools import pairwise

from bscode_studio.storyboard.schema import Storyboard

DRAWN_KINDS = ("scene", "chart", "timeline", "versus", "anatomy", "cycle", "layers", "zoom")
MIN_DRAWN = 2


def dull_points(sb: Storyboard) -> list[str]:
    """Reasons to ask for a livelier version, in English for the author; empty when it is fine."""
    kinds = [b.kind for b in sb.beats]
    out = []
    drawn = sum(k in DRAWN_KINDS or k == "custom" for k in kinds)
    if drawn < MIN_DRAWN:
        out.append(
            f"only {drawn} drawn beats: use at least {MIN_DRAWN} among {', '.join(DRAWN_KINDS)}"
        )
    if kinds.count("concept_flow") > 1:
        out.append("more than one concept_flow: turn the others into a scene")
    out += [
        f"{b.id} repeats the kind of the beat before it ({b.kind})"
        for a, b in pairwise(sb.beats)
        if a.kind == b.kind != "scene"
    ]
    return out
