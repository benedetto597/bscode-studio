"""A mural on the painted pixels: it moves, it is on brand, and it draws the same twice."""

from __future__ import annotations

import numpy as np
import pytest
from test_world_render import _board, _pixels

from bscode_studio.brand import DEFAULT_BRAND_DIR
from bscode_studio.flat.schema import Mural
from bscode_studio.world.stills import WorldPhotographer

pytestmark = pytest.mark.render

SERVER = [
    {"shape": "rect", "size": [3.2, 4], "at": [0, 2], "r": 0.35},
    {"shape": "rect", "size": [2.6, 0.85], "at": [0, 0.8], "n": 3, "step": [0, 1.15],
     "tone": "slate"},
]  # fmt: skip


def _mural(beat_id: str, *actions: dict, **thing) -> Mural:
    things = [{"id": "server", "parts": SERVER, **thing}]
    shot = {"beat_id": beat_id, "look": ["server"], "move": "still", "actions": list(actions)}
    return Mural.model_validate({"things": things, "shots": [shot]})


def _shoot(folder, *actions, **thing):
    sb = _board()
    beat_id = sb.beats[0].id
    stills = WorldPhotographer(DEFAULT_BRAND_DIR).shoot(
        _mural(beat_id, *actions, **thing), sb, folder
    )
    return _pixels(folder / f"{beat_id}-mid.png"), _pixels(stills.scenes[beat_id]), stills


def test_the_stills_show_a_blue_drawing_that_moves(tmp_path):
    middle, end, stills = _shoot(tmp_path, {"do": "grow", "who": "server"}, hidden=True)
    zone = end[260:600, 120:420]
    assert np.median(zone[..., 2] - zone[..., 0]) > 60  # blue, and it fills the frame
    assert stills.problems == [] and stills.sheet.is_file()
    painted = _shoot(tmp_path / "p", {"do": "paint", "who": "server", "tone": "warn"})[1]
    warm = painted[260:600, 120:420]
    assert np.mean(warm[..., 0] > warm[..., 2] + 60) > 0.2


def test_the_same_second_is_always_the_same_picture(tmp_path):
    actions = ({"do": "shake", "who": "server"}, {"do": "break", "who": "server"})
    one, two = _shoot(tmp_path / "1", *actions), _shoot(tmp_path / "2", *actions)
    assert np.array_equal(one[0], two[0]) and np.array_equal(one[1], two[1])
