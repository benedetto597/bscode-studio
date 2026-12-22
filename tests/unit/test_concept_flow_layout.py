"""Unit tests for concept_flow converge/zigzag layouts, tones, and hero kicker."""

from __future__ import annotations

import re
from html.parser import HTMLParser
from importlib import resources
from typing import Any

import pytest

from bscode_studio.brand import Brand
from bscode_studio.render.html.document import build_document
from bscode_studio.render.html.kinds_a import _ZONE_H, _ZONE_W, plan_concept_flow
from bscode_studio.storyboard.schema import Beat, Storyboard


def test_zone_matches_the_design() -> None:
    assert (_ZONE_W, _ZONE_H) == (468, 528)


def _cf_beat(boxes: list[Any], highlight: int | None = None) -> Beat:
    params: dict[str, Any] = {"boxes": boxes}
    if highlight is not None:
        params["highlight"] = highlight
    return Beat.model_validate(
        {
            "id": "cf1",
            "kind": "concept_flow",
            "params": params,
            "narration_es": "uno dos tres cuatro",
            "narration_en": "one two three four",
            "on_screen_text": "Flujo",
            "est_seconds": 4.0,
        }
    )


def _overlap(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return not (
        a["x"] + a["w"] <= b["x"]
        or b["x"] + b["w"] <= a["x"]
        or a["y"] + a["h"] <= b["y"]
        or b["y"] + b["h"] <= a["y"]
    )


class _CardParser(HTMLParser):
    """Collect elements inside each .cf-card along with top-level classes."""

    def __init__(self) -> None:
        super().__init__()
        self.canvas_classes: list[set[str]] = []
        self.dot_classes: list[set[str]] = []
        self.cards: list[dict[str, Any]] = []
        self._stack: list[set[str]] = []
        self._card_depth: int | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = set((dict(attrs).get("class") or "").split())
        self._stack.append(classes)
        if "cf-canvas" in classes:
            self.canvas_classes.append(classes)
        if "cf-dot" in classes:
            self.dot_classes.append(classes)
        if "cf-card" in classes and self._card_depth is None:
            self._card_depth = len(self._stack)
            self.cards.append({"classes": classes, "parts": []})

    def handle_endtag(self, tag: str) -> None:
        if self._card_depth is not None and len(self._stack) == self._card_depth:
            self._card_depth = None
        if self._stack:
            self._stack.pop()

    def handle_data(self, data: str) -> None:
        text = data.strip()
        if not text or self._card_depth is None or not self._stack:
            return
        cur = self._stack[-1]
        for key in ("cf-kicker", "cf-label", "cf-sub"):
            if key in cur:
                self.cards[-1]["parts"].append((key, text))


def test_converge_when_highlight_has_room() -> None:
    beat = _cf_beat(["Problema", "Pasos precisos", "Código", "Resultado"], highlight=1)
    ctx = plan_concept_flow(beat, start=0.0, duration=4.0, fps=30)

    assert ctx["layout"] == "converge"
    c0, hero, c2, c3 = ctx["cards"]

    assert c0["tone"] == "warn"
    assert c0["focused"] is False
    assert c0["y"] == 0

    assert hero["tone"] == "hero"
    assert hero["focused"] is True
    assert hero["w"] >= 440
    assert hero["w"] == max(c["w"] for c in ctx["cards"])
    assert hero["y"] > c0["y"] + c0["h"]

    assert c2["tone"] == "neutral"
    assert c3["tone"] == "neutral"
    assert c2["y"] == c3["y"]
    assert c2["y"] > hero["y"] + hero["h"]

    connectors = ctx["connectors"]
    assert len(connectors) == 3

    # 0 -> hero
    conn0 = connectors[0]
    assert conn0["x1"] == pytest.approx(c0["x"] + c0["w"] / 2)
    assert conn0["y1"] == pytest.approx(c0["y"] + c0["h"])
    assert conn0["x2"] == pytest.approx(hero["x"] + hero["w"] / 2)
    assert conn0["y2"] == pytest.approx(hero["y"])
    assert conn0["tone"] == "warn"
    assert conn0["focused"] is True

    # hero -> 2 and hero -> 3
    hero_cx = hero["x"] + hero["w"] / 2
    conn1, conn2 = connectors[1], connectors[2]
    spread = hero_cx - conn1["x1"]
    assert 30 <= spread <= 120
    assert conn1["y1"] == pytest.approx(hero["y"] + hero["h"])
    assert conn1["x2"] == pytest.approx(c2["x"] + c2["w"] / 2)
    assert conn1["y2"] == pytest.approx(c2["y"])
    assert conn1["tone"] == "neutral"
    assert conn1["focused"] is True

    assert conn2["x1"] == pytest.approx(hero_cx + spread)
    assert conn2["y1"] == pytest.approx(hero["y"] + hero["h"])
    assert conn2["x2"] == pytest.approx(c3["x"] + c3["w"] / 2)
    assert conn2["y2"] == pytest.approx(c3["y"])
    assert conn2["tone"] == "neutral"
    assert conn2["focused"] is True


def test_converge_two_before_one_after() -> None:
    beat = _cf_beat(["Problema", "Código", "Pasos precisos", "Resultado"], highlight=2)
    ctx = plan_concept_flow(beat, start=0.0, duration=4.0, fps=30)

    assert ctx["layout"] == "converge"
    c0, c1, hero, c3 = ctx["cards"]

    assert c0["y"] == c1["y"] == 0
    assert c0["x"] == 0
    assert c1["x"] + c1["w"] == _ZONE_W
    assert c0["w"] == c1["w"] and c1["x"] - c0["w"] >= 12
    assert c0["tone"] == "warn"
    assert c1["tone"] == "neutral"
    assert hero["tone"] == "hero"
    assert c3["tone"] == "neutral"

    connectors = ctx["connectors"]
    assert len(connectors) == 3

    hero_cx = hero["x"] + hero["w"] / 2
    assert (connectors[0]["x1"], connectors[0]["y1"]) == pytest.approx(
        (c0["x"] + c0["w"] / 2, c0["y"] + c0["h"])
    )
    spread = hero_cx - connectors[0]["x2"]
    assert 30 <= spread <= 120
    assert connectors[0]["y2"] == pytest.approx(hero["y"])
    assert connectors[0]["tone"] == "warn"

    assert (connectors[1]["x1"], connectors[1]["y1"]) == pytest.approx(
        (c1["x"] + c1["w"] / 2, c1["y"] + c1["h"])
    )
    assert (connectors[1]["x2"], connectors[1]["y2"]) == pytest.approx(
        (hero_cx + spread, hero["y"])
    )
    assert connectors[1]["tone"] == "neutral"

    assert (connectors[2]["x1"], connectors[2]["y1"]) == pytest.approx(
        (hero_cx, hero["y"] + hero["h"])
    )
    assert (connectors[2]["x2"], connectors[2]["y2"]) == pytest.approx(
        (c3["x"] + c3["w"] / 2, c3["y"])
    )
    assert connectors[2]["tone"] == "neutral"


def test_zigzag_without_highlight() -> None:
    beat = _cf_beat(["Uno", "Dos", "Tres"], highlight=None)
    ctx = plan_concept_flow(beat, start=0.0, duration=4.0, fps=30)

    assert ctx["layout"] == "zigzag"
    cards = ctx["cards"]
    assert [c["tone"] for c in cards] == ["warn", "neutral", "neutral"]
    assert all(c["focused"] is False for c in cards)
    assert all(c["kicker"] is None for c in cards)

    # Same size and rhythm, second card shifted; the block is centred in the zone.
    assert len({(c["w"], c["h"]) for c in cards}) == 1
    assert cards[0]["x"] == cards[2]["x"] < cards[1]["x"]
    assert cards[1]["y"] - cards[0]["y"] == cards[2]["y"] - cards[1]["y"]
    assert abs(cards[0]["x"] - (_ZONE_W - cards[1]["x"] - cards[1]["w"])) <= 1
    assert abs(cards[0]["y"] - (_ZONE_H - cards[2]["y"] - cards[2]["h"])) <= 1

    assert [conn["tone"] for conn in ctx["connectors"]] == ["warn", "neutral"]


def test_zigzag_when_a_row_overflows() -> None:
    five = ["Uno", "Dos", "Tres", "Cuatro", "Cinco"]

    ctx_zero = plan_concept_flow(_cf_beat(five, highlight=0), start=0.0, duration=4.0, fps=30)
    assert ctx_zero["layout"] == "zigzag"
    assert ctx_zero["cards"][0]["tone"] == "hero"
    assert ctx_zero["cards"][0]["focused"] is True
    assert [c["tone"] for c in ctx_zero["cards"][1:]] == ["neutral"] * 4
    assert all(conn["tone"] == "neutral" for conn in ctx_zero["connectors"])

    ctx_mid = plan_concept_flow(_cf_beat(five, highlight=2), start=0.0, duration=4.0, fps=30)
    assert ctx_mid["layout"] == "converge"
    assert [c["tone"] for c in ctx_mid["cards"]] == [
        "warn",
        "neutral",
        "hero",
        "neutral",
        "neutral",
    ]
    assert len(ctx_mid["connectors"]) == 4


def _highlight_cases() -> list[tuple[int, int | None]]:
    cases: list[tuple[int, int | None]] = []
    for count in range(1, 6):
        candidates = [None, 0, count - 1, count // 2]
        seen: set[int | None] = set()
        for hl in candidates:
            if hl not in seen:
                seen.add(hl)
                cases.append((count, hl))
    return cases


@pytest.mark.parametrize(("count", "highlight"), _highlight_cases())
def test_every_card_inside_zone(count: int, highlight: int | None) -> None:
    boxes = [f"Paso {i + 1}" for i in range(count)]
    ctx = plan_concept_flow(_cf_beat(boxes, highlight=highlight), start=0.0, duration=4.0, fps=30)
    cards = ctx["cards"]
    assert len(cards) == count

    for card in cards:
        assert isinstance(card["x"], int)
        assert isinstance(card["y"], int)
        assert isinstance(card["w"], int)
        assert isinstance(card["h"], int)
        assert 0 <= card["x"]
        assert card["x"] + card["w"] <= _ZONE_W
        assert 0 <= card["y"]
        assert card["y"] + card["h"] <= _ZONE_H

    for i in range(count):
        for j in range(i + 1, count):
            assert not _overlap(cards[i], cards[j])

    # When converge has no bottom row, top+hero block is vertically centered in the zone.
    if ctx["layout"] == "converge" and highlight == count - 1:
        top_y = min(c["y"] for c in cards)
        bot_y = max(c["y"] + c["h"] for c in cards)
        assert abs(top_y - (_ZONE_H - bot_y)) <= 1


def test_hero_kicker_is_its_sub() -> None:
    beat = _cf_beat(
        [
            {"label": "Problema", "sub": "sin orden", "icon": "help-circle"},
            {"label": "Pasos precisos", "sub": "la informática", "icon": "list"},
            {"label": "Resultado", "sub": "predecible", "icon": "check"},
        ],
        highlight=1,
    )
    ctx = plan_concept_flow(beat, start=0.0, duration=4.0, fps=30)
    assert ctx["layout"] == "converge"
    assert ctx["cards"][0]["kicker"] is None
    assert ctx["cards"][1]["kicker"] == "la informática"
    assert ctx["cards"][2]["kicker"] is None

    sb = Storyboard.model_construct(beats=[beat], accent="blue")
    html = build_document(sb, [4.0], Brand(), fps=30)
    parser = _CardParser()
    parser.feed(html)

    assert len(parser.canvas_classes) == 1
    assert "cf-converge" in parser.canvas_classes[0]
    assert len(parser.cards) == 3

    assert "tone-warn" in parser.cards[0]["classes"]
    assert "tone-hero" in parser.cards[1]["classes"]
    assert "card-focus" in parser.cards[1]["classes"]
    assert "tone-neutral" in parser.cards[2]["classes"]

    hero_parts = parser.cards[1]["parts"]
    assert hero_parts == [("cf-kicker", "la informática"), ("cf-label", "Pasos precisos")]
    assert all(cls != "cf-sub" for cls, _ in hero_parts)

    # First connector comes from warn card -> dot carries cf-dot-warn; second does not.
    assert len(parser.dot_classes) == 2
    assert "cf-dot-warn" in parser.dot_classes[0]
    assert "cf-dot-warn" not in parser.dot_classes[1]


def test_cf_kicker_css_has_headroom_for_accents() -> None:
    css = (
        resources.files("bscode_studio.render.html")
        .joinpath("static", "kinds", "kinds_a.css")
        .read_text(encoding="utf-8")
    )
    match = re.search(r"\.cf-kicker\s*\{([^}]*)\}", css, re.S)
    assert match is not None, "missing .cf-kicker CSS rule"
    lh = re.search(r"line-height\s*:\s*([0-9]+(?:\.[0-9]+)?)\s*;", match.group(1))
    assert lh is not None, "missing numeric line-height on .cf-kicker"
    assert float(lh.group(1)) >= 1.3
