"""What Claude answers when it is asked for a world."""

from __future__ import annotations

import pytest

from bscode_studio.authoring.base import WorldRejected, parse_world
from bscode_studio.authoring.fake import FakeAuthor
from bscode_studio.world.kit import check_world
from bscode_studio.world.make import world_beats


def answer(*beats: str) -> dict:
    shot = {"look": ["hero"], "actions": [{"do": "drop", "who": "hero"}]}
    return {
        "things": [{"id": "hero", "model": "laptop", "at": [0, 0]}],
        "shots": [{"beat_id": b} | shot for b in beats],
    }


def test_a_shot_of_a_scene_without_3d_is_left_out():
    """A real answer had one for the code and one for the farewell: it was a whole retry."""
    sb = FakeAuthor().write_storyboard(None)
    beats = world_beats(sb)
    ids = [b.id for b in beats]
    assert len(ids) < len(sb.beats)

    def check(world):
        return check_world(world, ids)

    world = parse_world(answer(*(b.id for b in sb.beats)), check, sb, beats)
    assert [s.beat_id for s in world.shots] == ids
    with pytest.raises(WorldRejected, match="there is no such beat"):
        parse_world(answer(*ids, "b99"), check, sb, beats)
    with pytest.raises(WorldRejected, match="needs exactly one shot"):
        parse_world(answer(*ids[1:]), check, sb, beats)
