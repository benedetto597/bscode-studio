"""Beat kinds group A: title_card, keyword, concept_flow, cta.

Each kind is a template under ``templates/kinds/`` plus a ``plan`` function; styles go in
``static/kinds/kinds_a.css``. Register every kind in ``KINDS``.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import Any

from bscode_studio.render.html.kind_spec import KindSpec
from bscode_studio.render.html.schedule import StepSpec, Timed, schedule
from bscode_studio.render.html.textwidth import display_width
from bscode_studio.storyboard.schema import (
    ICONS,
    Beat,
    ConceptFlowParams,
    CtaParams,
    KeywordParams,
    TitleCardParams,
)
from bscode_studio.voice.transcribe import Word

_SAFE_ID_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_KNOWN_ICONS = frozenset(ICONS)

# Content zone inner dimensions in design space (matches .zone in base.css).
_ZONE_W = 448
_ZONE_H = 428


def _safe_uid(beat: Beat, start: float) -> str:
    base = _SAFE_ID_RE.sub("-", beat.id).strip("-") or "beat"
    return f"{base}-{round(start * 1000)}"


def _split_emphasis(text: str, emphasis: Sequence[str]) -> tuple[str, str, str, str | None]:
    """Split ``text`` around the first matching emphasis term (case-insensitive).

    Returns ``(pre, keyword, post, anchor)``. If no emphasis term matches, returns
    ``("", text.strip(), "", None)`` so the entire text renders as the headline.
    """
    cleaned = text.strip()
    for term in emphasis:
        needle = term.strip()
        if not needle:
            continue
        match = re.search(re.escape(needle), cleaned, flags=re.IGNORECASE)
        if match:
            pre = cleaned[: match.start()].strip()
            keyword = cleaned[match.start() : match.end()].strip()
            post = cleaned[match.end() :].strip()
            return pre, keyword, post, needle
    return "", cleaned, "", None


def _display_size(text: str, *, max_px: int = 112, min_px: int = 44) -> int:
    """Compute an Inter Bold font size (px) that fits one line in the 448px content zone."""
    width = display_width(text.strip())
    if width <= 0:
        return max_px
    size = math.floor(_ZONE_W / (0.62 * width))
    return max(min_px, min(max_px, size))


def _post_size(text: str, *, max_px: int = 40, min_px: int = 28) -> int:
    """Compute a Noto Serif Italic size (px) that fits one line in 448px when possible.

    Noto Serif Italic averages ~0.53 em/char on Spanish copy (22 chars measure ~465px at
    40px), so 0.54 keeps lines up to ~29 chars on one line inside the 448px zone while
    longer lines clamp to ``min_px`` and wrap.
    """
    width = display_width(text.strip())
    if width <= 0:
        return max_px
    size = math.floor(_ZONE_W / (0.54 * width))
    return max(min_px, min(max_px, size))


def plan_title_card(
    beat: Beat,
    start: float,
    duration: float,
    fps: int,
    words: Sequence[Word] | None = None,
) -> dict[str, Any]:
    """Plan the hook title card: kicker → glowing keyword → serif line → ribbon."""
    params = beat.typed_params
    assert isinstance(params, TitleCardParams)

    kicker = params.kicker.strip() if params.kicker and params.kicker.strip() else None
    ribbon = params.ribbon.strip() if params.ribbon and params.ribbon.strip() else None
    pre, keyword, post, anchor = _split_emphasis(params.text, params.emphasis)

    on_screen = beat.on_screen_text.strip()
    subline = (
        on_screen
        if (not post and on_screen and on_screen.casefold() != params.text.strip().casefold())
        else None
    )

    specs: list[StepSpec] = []
    keys: list[str] = []
    if kicker:
        specs.append(StepSpec(weight=0.75, max_anim=0.50))
        keys.append("kicker")
    specs.append(StepSpec(weight=1.45, max_anim=0.65, anchor=anchor))
    keys.append("keyword")
    if post:
        specs.append(StepSpec(weight=0.90, max_anim=0.55))
        keys.append("post")
    if subline:
        specs.append(StepSpec(weight=0.90, max_anim=0.55))
        keys.append("subline")
    if ribbon:
        specs.append(StepSpec(weight=0.70, max_anim=0.45))
        keys.append("ribbon")

    timed = schedule(specs, start, duration, fps, words)
    step_map: dict[str, Timed] = dict(zip(keys, timed, strict=True))

    keyword_size = _display_size(keyword, max_px=114, min_px=44)
    if kicker and (post or subline) and ribbon:
        keyword_size = min(keyword_size, 88)
    post_size = _post_size(post, max_px=40, min_px=28)
    subline_size = 28 if subline and len(subline) <= 28 else 24

    return {
        "kicker": kicker,
        "pre": pre,
        "keyword": keyword,
        "post": post,
        "subline": subline,
        "ribbon": ribbon,
        "keyword_size": keyword_size,
        "post_size": post_size,
        "subline_size": subline_size,
        "steps": timed,
        "step_kicker": step_map.get("kicker"),
        "step_keyword": step_map["keyword"],
        "step_post": step_map.get("post"),
        "step_subline": step_map.get("subline"),
        "step_ribbon": step_map.get("ribbon"),
    }


def plan_keyword(
    beat: Beat,
    start: float,
    duration: float,
    fps: int,
    words: Sequence[Word] | None = None,
) -> dict[str, Any]:
    """Plan the section-opener keyword beat: glowing word pop → staggered chips."""
    params = beat.typed_params
    assert isinstance(params, KeywordParams)

    word = params.word.strip()
    chips = [c.strip() for c in params.chips if c.strip()]

    specs: list[StepSpec] = [StepSpec(weight=1.5, max_anim=0.65, anchor=word)]
    specs.extend(StepSpec(weight=0.75, max_anim=0.50) for _ in chips)
    timed = schedule(specs, start, duration, fps, words)

    word_size = _display_size(word, max_px=120, min_px=44)
    longest_chip = max((len(c) for c in chips), default=0)
    chip_size = 15 if longest_chip > 20 else 16

    return {
        "word": word,
        "word_size": word_size,
        "chip_size": chip_size,
        "steps": timed,
        "step_word": timed[0],
        "chips": [
            {"text": text, "step": step} for text, step in zip(chips, timed[1:], strict=True)
        ],
    }


def _flow_geometry(count: int) -> tuple[int, int, int, int]:
    """Return ``(card_w, card_h, gap, shift)`` for 1..5 cards in a 448x428 zone."""
    table = {
        1: (404, 96, 0, 0),
        2: (372, 84, 78, 68),
        3: (368, 78, 52, 72),
        4: (364, 70, 38, 76),
        5: (364, 64, 24, 76),
    }
    return table.get(count, table[5])


def plan_concept_flow(
    beat: Beat,
    start: float,
    duration: float,
    fps: int,
    words: Sequence[Word] | None = None,
) -> dict[str, Any]:
    """Plan 1-5 glass concept cards with drawn SVG connectors and travelling dots."""
    params = beat.typed_params
    assert isinstance(params, ConceptFlowParams)

    items = params.items
    count = len(items)
    card_w, card_h, gap, shift = _flow_geometry(count)

    specs = [StepSpec(weight=1.0, max_anim=0.52, anchor=item.label) for item in items]
    timed = schedule(specs, start, duration, fps, words)

    total_h = count * card_h + max(0, count - 1) * gap
    y0 = max(4, (_ZONE_H - total_h) // 2)
    base_x = (_ZONE_W - card_w) // 2 if shift == 0 else 4
    uid = _safe_uid(beat, start)

    cards: list[dict[str, Any]] = []
    for idx, (item, step) in enumerate(zip(items, timed, strict=True)):
        is_odd = idx % 2 == 1
        x = base_x + (shift if is_odd else 0)
        y = y0 + idx * (card_h + gap)
        focused = params.highlight == idx
        if focused:
            anim_name = "pop"
        elif shift == 0:
            anim_name = "rise"
        else:
            anim_name = "slideR" if is_odd else "slideL"
        icon = item.icon if item.icon in _KNOWN_ICONS else None
        cards.append(
            {
                "index": idx,
                "label": item.label,
                "sub": item.sub,
                "icon": icon,
                "icon_template": f"icons/{icon}.svg" if icon else None,
                "focused": focused,
                "x": x,
                "y": y,
                "w": card_w,
                "h": card_h,
                "anim_name": anim_name,
                "step": step,
            }
        )

    last_frame = start + max(0, round(duration * fps) - 1) / fps
    beat_end = start + duration

    connectors: list[dict[str, Any]] = []
    for idx in range(count - 1):
        c1 = cards[idx]
        c2 = cards[idx + 1]
        x1 = c1["x"] + c1["w"] / 2
        y1 = c1["y"] + c1["h"]
        x2 = c2["x"] + c2["w"] / 2
        y2 = c2["y"]
        y_mid = (y1 + y2) / 2
        path_d = (
            f"M {x1:.1f} {y1:.1f} C {x1:.1f} {y_mid:.1f} {x2:.1f} {y_mid:.1f} {x2:.1f} {y2:.1f}"
        )

        s1 = timed[idx]
        s2 = timed[idx + 1]
        raw_start = s1.start + min(s1.dur * 0.70, 0.30)
        desired_dur = 0.36
        if s2.start > raw_start + 0.16:
            desired_dur = min(0.45, max(0.22, s2.start - raw_start))
        conn_start = min(raw_start, max(s1.start, last_frame - desired_dur))
        conn_dur = max(0.05, min(desired_dur, max(0.05, last_frame - conn_start)))

        dot_start = min(conn_start + conn_dur * 0.55, last_frame)
        dot_dur = 0.90
        remaining = max(0.2, beat_end - dot_start)
        dot_loops = max(1, int(remaining / dot_dur) + 1)

        connectors.append(
            {
                "id": f"cf-{uid}-{idx}",
                "d": path_d,
                "x1": x1,
                "y1": y1,
                "x2": x2,
                "y2": y2,
                "focused": c1["focused"] or c2["focused"],
                "start": conn_start,
                "dur": conn_dur,
                "dot_start": dot_start,
                "dot_dur": dot_dur,
                "dot_loops": dot_loops,
            }
        )

    return {
        "zone_w": _ZONE_W,
        "zone_h": _ZONE_H,
        "compact": count >= 5,
        "cards": cards,
        "connectors": connectors,
        "steps": timed,
    }


def plan_cta(
    beat: Beat,
    start: float,
    duration: float,
    fps: int,
    words: Sequence[Word] | None = None,
) -> dict[str, Any]:
    """Plan the platform-neutral BSCode end card with Seguir → Siguiendo ✓ animation."""
    params = beat.typed_params
    assert isinstance(params, CtaParams)

    specs = [
        StepSpec(weight=0.80, max_anim=0.52),  # logo pop
        StepSpec(weight=0.70, max_anim=0.45),  # wordmark + handle rise
        StepSpec(weight=0.70, max_anim=0.45),  # repo chip rise
        StepSpec(weight=0.70, max_anim=0.45),  # Seguir button rise
        StepSpec(weight=0.90, max_anim=0.50),  # cursor glides in
        StepSpec(weight=1.00, max_anim=0.48),  # press + green fill + Siguiendo ✓
    ]
    timed = schedule(specs, start, duration, fps, words)
    step_logo, step_brand, step_repo, step_btn, step_cursor, step_press = timed

    press_dur = max(step_press.dur, 0.001)
    out_dur = press_dur * 0.40
    bg_dur = press_dur * 0.55
    after_start = step_press.start + press_dur * 0.25
    after_dur = press_dur * 0.75
    click_dur = press_dur * 0.50

    repo_label = params.repo_label.strip()
    repo_size = 13 if len(repo_label) > 36 else 14 if len(repo_label) > 26 else 15

    return {
        "repo_label": repo_label,
        "repo_size": repo_size,
        "steps": timed,
        "step_logo": step_logo,
        "step_brand": step_brand,
        "step_repo": step_repo,
        "step_btn": step_btn,
        "step_cursor": step_cursor,
        "step_press": step_press,
        "out_dur": out_dur,
        "bg_dur": bg_dur,
        "after_start": after_start,
        "after_dur": after_dur,
        "click_dur": click_dur,
    }


KINDS: dict[str, KindSpec] = {
    "title_card": KindSpec("kinds/title_card.html.j2", plan_title_card),
    "keyword": KindSpec("kinds/keyword.html.j2", plan_keyword),
    "concept_flow": KindSpec("kinds/concept_flow.html.j2", plan_concept_flow),
    "cta": KindSpec("kinds/cta.html.j2", plan_cta),
}
