"""Photos in an edit: what Claude may ask of the camera, and what the studio corrects."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from bscode_studio.art.beats import Pulse
from bscode_studio.art.cuts import (
    MIN_CLOSE,
    Cut,
    Source,
    edit_prompt,
    edit_schema,
    material,
    parse_plan,
    place,
    rule_cuts,
)
from bscode_studio.art.framing import WHOLE, Area, Framing, Scene, Spot, settle, windows
from bscode_studio.art.look import Look, Shot

PHOTO = Source(1, "p", "photo", None, (3000, 4000))
OTHER = Source(2, "q", "photo", None, (4000, 3000))
SMALL = Source(1, "s", "photo", None, (600, 800))
CHAT = Source(1, "c", "photo", None, (720, 1280))  # what a chat leaves of a photo
TIGHT = Source(1, "t", "photo", None, (500, 889))  # almost no room to come closer
CLIP = Source(3, "v", "video", 20.0)
ALL = (PHOTO, OTHER)
FRAME = 1 / 30
ZONE = {"x": 30, "y": 40, "width": 35}
FAR = {"x": 70, "y": 65, "width": 35}
DETAIL = Framing("detail", Spot(0.3, 0.4, 0.35))
TRIP = Framing("travel", Spot(0.3, 0.4, 0.35), Spot(0.7, 0.65, 0.35))


def pulse(bpm: float = 120) -> Pulse:
    return Pulse(tuple(np.arange(60 / bpm, 90, 60 / bpm).tolist()), bpm, True)


def row(view="whole", beats=6, zones=(), piece=1, **more) -> dict:
    base = {"piece": piece, "start": 0, "beats": beats, "shows": "el rostro", "why": "ritmo"}
    return base | {"finished": False, "cover": False, "view": view, "zones": list(zones)} | more


def plan(*rows, sources=(PHOTO,), room=60, works=(), **more) -> list[Cut]:
    raw = {"why": "mira la obra", "works": list(works), "cuts": list(rows)}
    return parse_plan(raw, list(sources), pulse(), room, **more).cuts


def views(cuts) -> list[str]:
    return [c.framing.view if c.framing else "clip" for c in cuts]


GOOD = (row(beats=5), row("detail", 6, [ZONE]), row("travel", 10, [FAR, ZONE]), row(beats=6))


def test_one_photo_is_enough():
    cuts = plan(*GOOD)
    assert views(cuts) == ["whole", "detail", "travel", "whole"]
    assert cuts[1].framing == DETAIL  # percentages of the photo
    assert cuts[2].framing == Framing("travel", TRIP.b, TRIP.a)
    assert material([PHOTO]) >= 9 and material([SMALL]) >= 9


@pytest.mark.parametrize(
    "framing, low, high", [(WHOLE, 1, 4), (DETAIL, 0.8, 2.5), (TRIP, 2, 5), (None, 1, 4)]
)
@pytest.mark.parametrize("bpm", [90, 120, 160])
def test_how_long_each_move_lasts(framing, low, high, bpm):
    for asked in (0.1, 30):
        cuts = [Cut("p", 0, asked, framing=framing), Cut("v", 0, 8)]
        seconds = place(cuts, [PHOTO, CLIP], pulse(bpm), 60).frames[0] / 30
        assert low - FRAME <= seconds <= high + FRAME


def test_it_always_ends_on_the_whole_work():
    cuts = plan(*GOOD[:3])
    assert views(cuts) == ["whole", "detail", "travel", "whole"]
    last = cuts[-1]
    assert last.asset_id == "p" and last.framing == WHOLE and last.finished
    assert last.seconds >= MIN_CLOSE
    placed = place(cuts, [PHOTO], pulse(), 60)
    assert placed.frames[-1] / 30 >= MIN_CLOSE - FRAME
    short = plan(*GOOD[:3], row(beats=1))
    assert place(short, [PHOTO], pulse(), 60).frames[-1] / 30 >= MIN_CLOSE - FRAME


def test_with_video_the_end_is_as_today_and_a_closing_photo_is_whole():
    both = (PHOTO, CLIP)
    clip = row(beats=12, piece=3)
    assert views(plan(row(), clip, sources=both)) == ["whole", "clip"]
    assert views(plan(clip, row("detail", 6, [ZONE]), sources=both))[-1] == "whole"
    assert plan(row(), clip | {"view": "detail", "zones": [ZONE]}, sources=both)[1].framing is None


def test_the_end_survives_a_short_song():
    cuts = plan(*GOOD, room=9)
    placed = place(cuts, [PHOTO], pulse(), 9)
    assert placed.cuts[-1].framing == WHOLE and sum(placed.frames) / 30 <= 9


def test_a_small_photo_is_one_calm_view():
    cuts = plan(row(beats=8), *GOOD[1:], sources=[SMALL])
    assert views(cuts) == ["whole"] and 9 <= cuts[0].seconds <= 10
    assert 9 - FRAME <= sum(place(cuts, [SMALL], pulse(), 60).frames) / 30 <= 10 + FRAME


def test_two_whole_views_in_a_row_are_one():
    cuts = plan(row(beats=4), row(beats=4), *GOOD[1:])
    assert views(cuts) == ["whole", "detail", "travel", "whole"] and cuts[0].seconds == 4
    two = plan(row(beats=8), row(beats=8, piece=2), row(beats=8), sources=(PHOTO, OTHER))
    assert [c.asset_id for c in two] == ["p", "q", "p"]


def test_what_lacks_a_zone_becomes_something_simpler():
    bad = [{"x": 120, "y": -5, "width": 0}]
    cuts = plan(row("travel", 8, [ZONE]), row("detail", 4, []), *GOOD[2:])
    assert views(cuts) == ["detail", "whole", "travel", "whole"]
    for left, top in ((cuts[0].framing.a.x, cuts[0].framing.a.y),):
        assert (left, top) == (0.3, 0.4)
    odd = plan(row("detail", 6, bad), *GOOD[1:])[0].framing
    assert odd.view in ("detail", "whole")
    if odd.a:
        assert 0 <= odd.a.x <= 1 and 0 <= odd.a.y <= 1 and odd.a.width > 0


def test_bare_paper_is_left_out():
    seen = []

    def empty(asset_id: str, spot: Spot) -> bool:
        seen.append(asset_id)
        return spot.x > 0.6

    cuts = plan(GOOD[0], row("detail", 4, [FAR]), *GOOD[1:], empty=empty)
    assert views(cuts) == ["whole", "detail", "travel", "whole"] and set(seen) == {"p"}
    nothing = plan(*GOOD, row("travel", 8, [FAR, FAR]), *GOOD, room=60, empty=empty,
                   sources=(PHOTO, CLIP))  # fmt: skip
    assert Framing("travel", TRIP.b, TRIP.b) not in [c.framing for c in nothing]
    with pytest.raises(ValueError, match="piece 1.*(empty|bare|nothing)"):
        plan(row(beats=4), row("detail", 8, [FAR]), row("travel", 8, [FAR, FAR]), empty=empty)


def test_photos_alone_are_short():
    cuts = plan(*GOOD, row("detail", 5, [FAR]), row("detail", 2, [ZONE]))  # a little too much
    assert 14 <= sum(c.seconds for c in cuts) <= 15.5 and views(cuts)[-1] == "whole"
    many = [row("travel", 12, [ZONE, FAR])] * 4
    with pytest.raises(ValueError, match="15"):
        plan(*many, row())
    assert len(plan(*many, row(piece=2), sources=(PHOTO, OTHER))) == 5
    with pytest.raises(ValueError, match="30"):
        plan(*many, *many, row(piece=2), sources=(PHOTO, OTHER))
    assert plan(*many, row(piece=3, beats=16), sources=(PHOTO, CLIP))  # with video, as today


def test_claude_can_only_ask_for_the_three_moves():
    one = edit_schema([PHOTO])["properties"]["cuts"]["items"]
    assert {"view", "zones"} <= set(one["required"])
    assert one["properties"]["view"]["enum"] == ["whole", "detail", "travel"]
    zone = one["properties"]["zones"]
    assert zone["type"] == "array" and zone["items"]["additionalProperties"] is False
    assert set(zone["items"]["required"]) == {"x", "y", "width"}


def ask(*sources, room=60, **more) -> str:
    look = Look([b"x"], [Shot(s.piece, None, 0, 9) for s in sources])
    fields = dict(note="", hint="", error=None) | more
    return " ".join(edit_prompt(look, sources, pulse(), room, **fields).split())


def test_the_prompt_explains_the_camera():
    text = ask(PHOTO).lower()
    for words in ("whole", "detail", "travel", "ruler", "percent", "complete"):
        assert words in text
    assert "18 to 30 beats" in ask(PHOTO)  # 9 to 15 seconds at 120
    assert "18 to 60 beats" in ask(PHOTO, OTHER)
    assert "18 to 30 beats" not in ask(PHOTO, CLIP)
    assert "piece 1: photo, small" in ask(SMALL) and "small" not in ask(PHOTO)
    before = ask(PHOTO, before=[Cut("p", 0, 3, "la mano", framing=DETAIL)])
    assert "detail" in before and "30" in before and "40" in before


def zone(x, y, width=40) -> dict:
    return {"x": x, "y": y, "width": width}


def test_views_that_would_look_the_same_become_one():
    """Three details of a photo with no room to come closer: cutting between them looks broken."""
    cuts = plan(
        row("detail", 3, [zone(45, 57, 50)], cover=True),
        row("travel", 7, [zone(30, 53), zone(56, 56)]),
        row("detail", 3, [zone(62, 81)]),
        row("detail", 4, [zone(24, 80)], finished=True),
        row(beats=7),
        sources=[TIGHT],
    )
    assert views(cuts) == ["travel", "whole"]
    assert cuts[0].framing == Framing("travel", Spot(0.3, 0.53, 0.4), Spot(0.56, 0.56, 0.4))
    assert cuts[0].seconds == 5 and cuts[0].cover  # as long as a trip may be
    assert sum(c.cover for c in cuts) == 1


def test_a_closer_look_right_before_or_after_a_trip_is_part_of_it():
    near = {**ZONE, "x": 33}
    first = plan(row(beats=5), row("detail", 4, [near]), row("travel", 5, [ZONE, FAR]), row())
    last = plan(row(beats=5), row("travel", 5, [ZONE, FAR]), row("detail", 4, [FAR]), row())
    for cuts in (first, last):
        assert views(cuts) == ["whole", "travel", "whole"]
        assert cuts[1].framing == TRIP and cuts[1].seconds == 4.5
    two = plan(row(), row("detail", 4, [ZONE]), row("detail", 6, [near]), row())
    assert views(two) == ["whole", "detail", "whole"]
    assert two[1].framing == DETAIL and two[1].seconds == 2.5  # as long as a detail may be


def test_different_places_and_different_photos_stay_apart():
    assert views(plan(*GOOD)) == ["whole", "detail", "travel", "whole"]
    far = plan(row(), row("detail", 4, [ZONE]), row("detail", 4, [FAR]), row())
    assert views(far) == ["whole", "detail", "detail", "whole"]
    closer = plan(row("detail", 6, [zone(40, 50, 70)]), row("detail", 6, [zone(40, 50, 30)]), row())
    assert views(closer) == ["detail", "detail", "whole"]  # same place, twice as close
    both = plan(
        row("detail", 6, [ZONE]), row("detail", 6, [ZONE], piece=2), row(piece=2), sources=ALL
    )
    assert views(both) == ["detail", "detail", "whole"]
    unknown = Source(1, "n", "photo", None, None)
    assert len(plan(*[row("detail", 5, [ZONE])] * 3, row(), sources=[unknown])) == 4


def test_when_joining_leaves_too_little_claude_hears_why():
    with pytest.raises(ValueError, match="too short.*piece 1: .*look the same"):
        plan(row("detail", 8, [zone(45, 57)]), row("detail", 8, [zone(50, 50)]), sources=[TIGHT])


def test_claude_knows_how_close_each_photo_lets_it_get():
    assert "piece 1: photo, closest width 14" in ask(PHOTO)
    assert "piece 1: photo, closest width 56" in ask(CHAT)
    assert "closest width" not in ask(SMALL).split("Rhythm")[0]
    text = ask(CHAT).lower()
    assert "look the same" in text and "closest width" in text.split("rhythm", 1)[1]


# --- where the work is -------------------------------------------------------------------


def box(left, top, right, bottom) -> dict:
    return {"left": left, "top": top, "right": right, "bottom": bottom}


def work(piece=1, drawn=(21, 24, 83, 85), clean=(16, 20, 89, 86)) -> dict:
    return {"piece": piece, "work": box(*drawn), "clean": box(*clean)}


def scenes(cuts) -> list[Scene | None]:
    return [c.framing.scene for c in cuts]


def sides(area: Area) -> list[float]:
    return [round(v, 4) for v in (area.left, area.top, area.right, area.bottom)]


def test_every_view_of_a_photo_knows_where_its_work_is():
    other = row("travel", 8, [ZONE, FAR], piece=2)
    cuts = plan(*GOOD[:3], other, sources=ALL, works=[work(), work(9)])
    assert views(cuts) == ["whole", "detail", "travel", "travel", "whole"]
    one = scenes(cuts)[0]
    assert sides(one.work) == [0.21, 0.24, 0.83, 0.85]
    assert sides(one.clean) == [0.17, 0.21, 0.88, 0.85]  # a little inside, never into the work
    assert scenes(cuts) == [one, one, one, None, None]
    ends = plan(*GOOD[:3], works=[work()])  # the end that the studio adds
    assert ends[-1].framing == Framing(scene=scenes(ends)[0])


def test_the_edges_of_the_photo_are_clean():
    (scene, *_) = scenes(plan(*GOOD, works=[work(drawn=(0, 39, 74, 96), clean=(0, 34, 89, 100))]))
    assert sides(scene.clean) == [0, 0.35, 0.88, 1]


def test_strange_boxes_do_no_harm():
    (scene, *_) = scenes(plan(*GOOD, works=[work(drawn=(-5, 10, 130, 60), clean=(30, 30, 40, 40))]))
    assert sides(scene.work) == [0, 0.1, 1, 0.6] == sides(scene.clean)
    (scene, *_) = scenes(plan(*GOOD, works=[work(clean=(50, 50, 50, 50))]))
    assert sides(scene.clean) == [0, 0, 1, 1]  # not understood: the whole photo
    nan = float("nan")
    for drawn in ((80, 10, 20, 60), (50, 50, 52, 52), (nan, 0, 50, 50)):
        assert set(scenes(plan(*GOOD, works=[work(drawn=drawn)]))) == {None}
    both = plan(*GOOD, row(beats=8, piece=3), sources=(PHOTO, CLIP), works=[work(3)])
    assert both[-1].framing is None and both[0].framing == WHOLE


def test_a_small_drawing_in_a_large_photo_is_one_calm_view():
    photo = Source(1, "p", "photo", None, (1186, 1600))
    small = work(drawn=(45, 45, 55, 50), clean=(10, 10, 90, 90))
    cuts = plan(row(beats=8), *GOOD[1:], sources=[photo], works=[small])
    assert views(cuts) == ["whole"] and 9 <= cuts[0].seconds <= 10


def test_claude_says_where_each_work_is():
    schema = edit_schema([PHOTO, CLIP, OTHER])
    assert "works" in schema["required"]
    works = schema["properties"]["works"]
    assert works["minItems"] == works["maxItems"] == 2  # one for each photo
    item = works["items"]
    assert item["additionalProperties"] is False and set(item["required"]) == {
        "piece",
        "work",
        "clean",
    }
    assert set(item["properties"]["piece"]["enum"]) == {1, 2}
    for name in ("work", "clean"):
        one = item["properties"][name]
        assert one["additionalProperties"] is False
        assert set(one["required"]) == {"left", "top", "right", "bottom"}
    assert edit_schema([CLIP])["properties"]["works"]["maxItems"] == 0
    text = ask(PHOTO).lower()
    for words in ("works", "signature", "clean", "table", "6 to 9 cuts", "3 to 5"):
        assert words in text


# --- without Claude ----------------------------------------------------------------------


def test_without_claude_it_looks_twice_and_shows_it_whole():
    spots = {"p": [DETAIL.a, TRIP.b]}
    cuts = rule_cuts([PHOTO], [], 60, spots=spots)
    assert views(cuts) == ["whole", "travel", "whole"]
    assert {cuts[1].framing.a, cuts[1].framing.b} == set(spots["p"])
    assert 9 <= sum(c.seconds for c in cuts) <= 15 and cuts[-1].finished


@pytest.mark.parametrize("source", [PHOTO, OTHER])
def test_a_trip_without_places_still_moves(source):
    (_, trip, _) = rule_cuts([source], [], 60)
    boxes = windows(settle(trip.framing, source.size, trip.seconds), source.size, 150)
    moved = max(abs(boxes[-1][0] - boxes[0][0]), abs(boxes[-1][1] - boxes[0][1]))
    assert moved > (boxes[0][2] - boxes[0][0]) * 0.3


@pytest.mark.parametrize("room", [9, 12, 30, 60])
@pytest.mark.parametrize("bpm", [75, 120, 170])
@pytest.mark.parametrize("found", [True, False])
@pytest.mark.parametrize(
    "sources",
    [
        [PHOTO],
        [SMALL],
        [PHOTO, OTHER],
        [PHOTO, replace(SMALL, piece=2)],
        [Source(n, f"p{n}", "photo", None, (3000, 4000)) for n in range(1, 11)],
        [Source(n, f"s{n}", "photo", None, (800, 800)) for n in range(1, 4)],
        [PHOTO, CLIP],
        [CLIP, replace(PHOTO, piece=4)],
    ],
)
def test_the_rules_always_give_a_reel(sources, room, bpm, found):
    spots = {s.asset_id: [DETAIL.a, TRIP.b] for s in sources if s.kind == "photo"} if found else {}
    cuts = rule_cuts(sources, [], room, spots=spots)
    placed = place(cuts, sources, pulse(bpm), room)
    seconds = sum(placed.frames) / 30
    assert 8 - 60 / bpm <= seconds <= room
    kinds = {s.asset_id: s.kind for s in sources}
    for cut in placed.cuts:
        assert (cut.framing is not None) == (kinds[cut.asset_id] == "photo")
    last = placed.cuts[-1]
    assert last.asset_id == sources[-1].asset_id
    if kinds[last.asset_id] == "photo":
        assert last.framing == WHOLE and placed.frames[-1] / 30 >= MIN_CLOSE - FRAME
    if all(k == "photo" for k in kinds.values()):
        assert seconds <= (15 if len(sources) == 1 else 30) + FRAME
        if room >= 30:
            assert {c.asset_id for c in placed.cuts} == set(kinds)


def test_without_claude_it_keeps_to_the_work():
    """The studio found the paper by itself: no cut shows the table."""
    found = Scene(Area(0.2, 0.25, 0.8, 0.8), Area(0.15, 0.2, 0.9, 0.9))
    for sources in ([PHOTO], [PHOTO, OTHER], [CLIP, replace(PHOTO, piece=4)]):
        cuts = rule_cuts(sources, [], 60, scenes={"p": found})
        mine = [c.framing.scene for c in cuts if c.asset_id == "p"]
        assert mine and set(mine) == {found}
        others = [c.framing for c in cuts if c.asset_id not in ("p", "v")]
        assert all(f is None or f.scene is None for f in others)
    for cut in rule_cuts([PHOTO], [], 60, scenes={"p": found}):
        settled = settle(cut.framing, PHOTO.size, cut.seconds)
        assert settled.view == cut.framing.view  # the places fit in the work


def test_a_work_too_small_to_zoom_into_is_shown_whole_by_the_rules():
    tiny = Scene(Area(0.4, 0.4, 0.5, 0.45), Area(0.38, 0.38, 0.52, 0.5))
    small = replace(PHOTO, size=(1200, 1600))
    (only,) = rule_cuts([small], [], 60, scenes={"p": tiny})
    assert only.framing == Framing(scene=tiny) and only.finished


def test_what_claude_does_not_mark_the_studio_finds():
    found = Scene(Area(0.2, 0.25, 0.8, 0.8), Area(0.15, 0.2, 0.9, 0.9))
    asked = []

    def scene_of(asset_id):
        asked.append(asset_id)
        return found

    raw = {"why": "w", "works": [], "cuts": list(GOOD)}
    plan_ = parse_plan(raw, [PHOTO], pulse(), 60, scene_of=scene_of)
    assert set(scenes(plan_.cuts)) == {found} and asked == ["p"]
    marked = parse_plan(raw | {"works": [work()]}, [PHOTO], pulse(), 60, scene_of=scene_of)
    assert found not in scenes(marked.cuts) and asked == ["p"]  # his eyes come first
