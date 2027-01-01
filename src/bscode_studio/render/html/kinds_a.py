"""Beat kinds group A: title_card, keyword, concept_flow, cta.

Each kind is a template under ``templates/kinds/`` plus a ``plan`` function; styles go in
``static/kinds/kinds_a.css``. Register every kind in ``KINDS``.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from bscode_studio.render.html.art import resting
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
_CLOSING_PUNCT_RE = re.compile(r"[,.;:!?…)\]»”\"']+\s*")
_OPENING_PUNCT_RE = re.compile(r"[¿¡(\[«“]+$")

# Content zone inner dimensions in design space (matches .zone in base.css).
_ZONE_W = 468
_ZONE_H = 528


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


def _display_size(text: str, *, max_px: int = 124, min_px: int = 44) -> int:
    """Compute an Inter Bold font size (px) that fits one line in the 468px content zone."""
    width = display_width(text.strip())
    if width <= 0:
        return max_px
    size = math.floor(_ZONE_W / (0.62 * width))
    return max(min_px, min(max_px, size))


def _post_size(text: str, *, max_px: int = 48, min_px: int = 34) -> int:
    """Compute a Noto Serif Italic size (px) that fits one line in 468px when possible.

    Noto Serif Italic averages ~0.50 em/char on Spanish copy, so 0.52 keeps medium
    phrases on one line inside the 468px zone while longer lines clamp to ``min_px``
    and wrap cleanly.
    """
    width = display_width(text.strip())
    if width <= 0:
        return max_px
    size = math.floor(_ZONE_W / (0.52 * width))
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
    # Punctuation right after the keyword belongs to it: the serif line must never be a
    # bare "?" nor open with ", ".
    lead = _CLOSING_PUNCT_RE.match(post)
    if lead:
        keyword += lead.group().strip()
        post = post[lead.end() :].strip()
    # So does an opening mark right before it: the line above must never be a bare "¿".
    mark = _OPENING_PUNCT_RE.search(pre)
    if mark:
        keyword = mark.group() + keyword
        pre = pre[: mark.start()].strip()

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

    # The opening card shows its hook from frame 0 and moves it in at once; the glow and the
    # rule still follow the voice. A later card starts while the previous scene is fading
    # out, so its text fades in on its own steps.
    opening = start <= 0
    hook_key, hook_post = step_map["keyword"], step_map.get("post")
    if opening:
        hook_key = replace(hook_key, start=start)
        hook_post = replace(hook_post, start=start) if hook_post else None

    keyword_size = _display_size(keyword, max_px=124, min_px=44)
    wraps = keyword_size * 0.62 * display_width(keyword) > _ZONE_W
    if wraps:  # a whole sentence: two or three lines instead of one that leaves the frame
        keyword_size = 54 if display_width(keyword) <= 42 else 44
    if kicker and (post or subline) and ribbon:
        keyword_size = min(keyword_size, 96)
    post_size = _post_size(post, max_px=48, min_px=34)
    subline_size = _post_size(subline, max_px=38, min_px=28) if subline else 34
    kicker_size = _cf_fit_px(kicker, _ZONE_W, char_em=0.66, max_px=18, min_px=16) if kicker else 18
    affix_size = _cf_fit_px(pre, _ZONE_W, char_em=0.58, max_px=44, min_px=40) if pre else 44
    ribbon_size = 20 if not ribbon or display_width(ribbon) <= 12 else 18

    return {
        "art": resting(params.art),
        "kicker": kicker,
        "pre": pre,
        "keyword": keyword,
        "post": post,
        "subline": subline,
        "ribbon": ribbon,
        "kicker_size": kicker_size,
        "affix_size": affix_size,
        "keyword_size": keyword_size,
        "wraps": wraps,
        "post_size": post_size,
        "subline_size": subline_size,
        "ribbon_size": ribbon_size,
        "affix_anim": "a-hook-drop" if opening else "rise",
        "key_anim": "a-hook-pop" if opening else "pop",
        "post_anim": "a-hook-rise" if opening else "rise",
        "hook_key": hook_key,
        "hook_post": hook_post,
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

    word_size = _display_size(word, max_px=124, min_px=44)
    longest_w = max((display_width(c) for c in chips), default=0)
    avail_chip_text = _ZONE_W - 66
    if longest_w > 0:
        chip_size = max(24, min(28, math.floor(avail_chip_text / (0.62 * longest_w))))
        chip_w = max(408, min(_ZONE_W, math.ceil(longest_w * chip_size * 0.63 + 74)))
    else:
        chip_size = 28
        chip_w = 408

    return {
        "art": resting(params.art),
        "word": word,
        "word_size": word_size,
        "chip_size": chip_size,
        "chip_w": chip_w,
        "steps": timed,
        "step_word": timed[0],
        "chips": [
            {"text": text, "step": step} for text, step in zip(chips, timed[1:], strict=True)
        ],
    }


def _flow_geometry(count: int) -> tuple[int, int, int, int]:
    """Return ``(card_w, card_h, gap, shift)`` for 1..5 cards in a 468x528 zone."""
    table = {
        1: (420, 148, 0, 0),
        2: (404, 150, 72, 64),
        3: (404, 130, 44, 64),
        4: (404, 104, 32, 64),
        5: (408, 88, 22, 60),
    }
    return table.get(count, table[5])


def _converge_row(count: int, y: int) -> list[tuple[int, int, int, int]]:
    """Return ``(x, y, w, h)`` placements for 0, 1, or 2 cards in a converge row."""
    if count == 0:
        return []
    if count == 1:
        w, h = 340, 132
        return [((_ZONE_W - w) // 2, y, w, h)]
    gap = 16
    w = (_ZONE_W - gap) // 2
    h = 160
    return [(0, y, w, h), (_ZONE_W - w, y, w, h)]


def _converge_geometry(
    count: int,
    highlight: int,
) -> tuple[list[tuple[int, int, int, int, str]], list[tuple[int, int, float, float, float, float]]]:
    """Return converge card boxes ``(x, y, w, h, anim)`` and connector endpoints."""
    n_before = highlight
    n_after = count - 1 - highlight

    hero_w, hero_h = 456, 148
    hero_x = (_ZONE_W - hero_w) // 2
    top_h = 132 if n_before == 1 else 160
    bot_h = 0 if n_after == 0 else (132 if n_after == 1 else 160)

    if n_after > 0:
        top_y = 0
        bot_y = _ZONE_H - bot_h
        hero_y = top_h + (bot_y - top_h - hero_h) // 2
    else:
        gap = 56
        total_h = top_h + gap + hero_h
        top_y = (_ZONE_H - total_h) // 2
        hero_y = top_y + top_h + gap
        bot_y = _ZONE_H

    top_boxes = _converge_row(n_before, top_y)
    bot_boxes = _converge_row(n_after, bot_y)

    placements: list[tuple[int, int, int, int, str]] = [
        (x, y, w, h, "rise") for x, y, w, h in top_boxes
    ]
    placements.append((hero_x, hero_y, hero_w, hero_h, "pop"))
    placements.extend((x, y, w, h, "rise") for x, y, w, h in bot_boxes)

    hero_cx = hero_x + hero_w / 2
    links: list[tuple[int, int, float, float, float, float]] = []
    for i, (tx, ty, tw, th) in enumerate(top_boxes):
        offset = 0 if n_before == 1 else (-68 if i == 0 else 68)
        links.append((i, highlight, tx + tw / 2, float(ty + th), hero_cx + offset, float(hero_y)))
    for j, (bx, by, bw, _bh) in enumerate(bot_boxes):
        offset = 0 if n_after == 1 else (-68 if j == 0 else 68)
        links.append(
            (
                highlight,
                highlight + 1 + j,
                hero_cx + offset,
                float(hero_y + hero_h),
                bx + bw / 2,
                float(by),
            )
        )
    return placements, links


def _cf_fit_px(
    text: str,
    avail_px: int,
    *,
    char_em: float,
    max_px: int,
    min_px: int,
) -> int:
    """Compute a font size in ``[min_px, max_px]`` that fits ``text`` inside ``avail_px``."""
    cleaned = text.strip()
    width = display_width(cleaned)
    if width <= 0 or avail_px <= 0:
        return max_px
    upper = sum(1 for ch in cleaned if ch.isupper())
    eff_width = width + 0.18 * upper
    size = math.floor(avail_px / (char_em * eff_width))
    return max(min_px, min(max_px, size))


def _build_cf_connector(
    conn_id: str,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    src_card: dict[str, Any],
    dst_card: dict[str, Any],
    s1: Timed,
    s2: Timed,
    *,
    last_frame: float,
    beat_end: float,
) -> dict[str, Any]:
    y_mid = (y1 + y2) / 2
    path_d = f"M {x1:.1f} {y1:.1f} C {x1:.1f} {y_mid:.1f} {x2:.1f} {y_mid:.1f} {x2:.1f} {y2:.1f}"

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

    return {
        "id": conn_id,
        "d": path_d,
        "x1": x1,
        "y1": y1,
        "x2": x2,
        "y2": y2,
        "focused": src_card["focused"] or dst_card["focused"],
        "tone": "warn" if src_card["tone"] == "warn" else "neutral",
        "start": conn_start,
        "dur": conn_dur,
        "dot_start": dot_start,
        "dot_dur": dot_dur,
        "dot_loops": dot_loops,
    }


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
    highlight = params.highlight
    use_converge = (
        highlight is not None and 1 <= highlight <= 2 and 0 <= (count - 1 - highlight) <= 2
    )
    layout = "converge" if use_converge else "zigzag"

    specs = [StepSpec(weight=1.0, max_anim=0.52, anchor=item.label) for item in items]
    timed = schedule(specs, start, duration, fps, words)
    uid = _safe_uid(beat, start)

    placements: list[tuple[int, int, int, int, str]]
    links: list[tuple[int, int, float, float, float, float]]
    if use_converge:
        assert highlight is not None
        placements, links = _converge_geometry(count, highlight)
    else:
        card_w, card_h, gap, shift = _flow_geometry(count)
        total_h = count * card_h + max(0, count - 1) * gap
        y0 = (_ZONE_H - total_h) // 2
        base_x = (_ZONE_W - card_w - shift) // 2
        placements = []
        for idx in range(count):
            is_odd = idx % 2 == 1
            x = base_x + (shift if is_odd else 0)
            y = y0 + idx * (card_h + gap)
            if highlight == idx:
                anim_name = "pop"
            elif shift == 0:
                anim_name = "rise"
            else:
                anim_name = "slideR" if is_odd else "slideL"
            placements.append((x, y, card_w, card_h, anim_name))
        links = [
            (
                idx,
                idx + 1,
                placements[idx][0] + placements[idx][2] / 2,
                float(placements[idx][1] + placements[idx][3]),
                placements[idx + 1][0] + placements[idx + 1][2] / 2,
                float(placements[idx + 1][1]),
            )
            for idx in range(count - 1)
        ]

    zz_label_bounds = {1: (40, 24), 2: (38, 22), 3: (36, 22), 4: (30, 20), 5: (26, 20)}
    zz_sub_bounds = {1: (26, 18), 2: (25, 17), 3: (24, 17), 4: (21, 16), 5: (19, 16)}
    zz_icon_pad = {1: 80, 2: 80, 3: 80, 4: 68, 5: 60}

    cards: list[dict[str, Any]] = []
    for idx, (item, step, (x, y, w, h, anim_name)) in enumerate(
        zip(items, timed, placements, strict=True)
    ):
        focused = highlight == idx
        if focused:
            tone = "hero"
        elif idx == 0:
            tone = "warn"
        else:
            tone = "neutral"
        kicker = item.sub if (focused and item.sub) else None
        icon = item.icon if item.icon in _KNOWN_ICONS else None
        narrow = use_converge and not focused and w <= 240

        label_size: int | None = None
        sub_size: int | None = None
        kicker_size: int | None = None
        if use_converge and focused:
            avail_w = w - 38 - (80 if icon else 0)
            label_size = _cf_fit_px(item.label, avail_w, char_em=0.60, max_px=54, min_px=28)
            if kicker:
                kicker_size = _cf_fit_px(kicker, avail_w, char_em=0.66, max_px=19, min_px=16)
        elif use_converge and narrow:
            avail_w = w - 22
            label_size = _cf_fit_px(item.label, avail_w, char_em=0.60, max_px=28, min_px=20)
            if item.sub:
                sub_size = _cf_fit_px(item.sub, avail_w, char_em=0.54, max_px=21, min_px=16)
        elif use_converge:
            avail_w = w - 34 - (72 if icon else 0)
            label_size = _cf_fit_px(item.label, avail_w, char_em=0.60, max_px=36, min_px=20)
            if item.sub:
                sub_size = _cf_fit_px(item.sub, avail_w, char_em=0.54, max_px=24, min_px=16)
        else:
            l_max, l_min = zz_label_bounds.get(count, (26, 20))
            s_max, s_min = zz_sub_bounds.get(count, (19, 16))
            avail_w = w - (30 if count >= 5 else 34) - (zz_icon_pad.get(count, 60) if icon else 0)
            label_size = _cf_fit_px(item.label, avail_w, char_em=0.60, max_px=l_max, min_px=l_min)
            if item.sub:
                sub_size = _cf_fit_px(item.sub, avail_w, char_em=0.54, max_px=s_max, min_px=s_min)

        cards.append(
            {
                "index": idx,
                "label": item.label,
                "sub": item.sub,
                "kicker": kicker,
                "tone": tone,
                "icon": icon,
                "icon_template": f"icons/{icon}.svg" if icon else None,
                "focused": focused,
                "narrow": narrow,
                "label_size": label_size,
                "sub_size": sub_size,
                "kicker_size": kicker_size,
                "x": x,
                "y": y,
                "w": w,
                "h": h,
                "anim_name": anim_name,
                "step": step,
            }
        )

    last_frame = start + max(0, round(duration * fps) - 1) / fps
    beat_end = start + duration

    connectors = [
        _build_cf_connector(
            f"cf-{uid}-{conn_idx}",
            x1,
            y1,
            x2,
            y2,
            cards[src_idx],
            cards[dst_idx],
            timed[src_idx],
            timed[dst_idx],
            last_frame=last_frame,
            beat_end=beat_end,
        )
        for conn_idx, (src_idx, dst_idx, x1, y1, x2, y2) in enumerate(links)
    ]

    return {
        "zone_w": _ZONE_W,
        "zone_h": _ZONE_H,
        "layout": layout,
        "count": count,
        "compact": (not use_converge) and count >= 5,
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
    repo_parts = repo_label.split("/") if repo_label else []
    repo_wrap = display_width(repo_label) > 28
    repo_size = 18 if repo_wrap else 20

    return {
        "repo_label": repo_label,
        "repo_parts": repo_parts,
        "repo_wrap": repo_wrap,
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
