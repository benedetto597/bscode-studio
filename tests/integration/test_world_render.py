"""A 3D world on the painted pixels: it moves, it is on brand, and it never costs a video."""

from __future__ import annotations

import json
from importlib import resources

import numpy as np
import pytest
from PIL import Image

from bscode_studio.brand import DEFAULT_BRAND_DIR
from bscode_studio.render import engine
from bscode_studio.storyboard.schema import Storyboard
from bscode_studio.visuals.store import Visual, image_path, save_visuals
from bscode_studio.voice.clean import run_ffmpeg
from bscode_studio.world.schema import World
from bscode_studio.world.stills import WorldPhotographer
from bscode_studio.world.store import save_world

pytestmark = pytest.mark.render


def _board() -> Storyboard:
    raw = resources.files("bscode_studio.authoring").joinpath("fake_storyboard.json")
    return Storyboard.model_validate(json.loads(raw.read_text(encoding="utf-8")))


def _world(beat_id: str) -> World:
    things = [
        {"id": "server", "model": "server", "label": "Servidor"},
        {"id": "users", "model": "people", "at": [0, 6], "count": 40, "spread": 4},
        {"id": "db", "model": "database", "at": [0, -5], "hidden": True},
    ]
    actions = [
        {"do": "open", "who": "server"},
        {"do": "drop", "who": "db"},
        {"do": "link", "who": "server", "to": "db"},
        {"do": "flow", "who": "users", "to": "server"},
        {"do": "count", "who": "users", "n": 4000},
    ]
    shot = {"beat_id": beat_id, "look": ["server", "db"], "angle": "high", "actions": actions}
    return World.model_validate({"things": things, "shots": [shot]})


def _pixels(path) -> np.ndarray:
    with Image.open(path) as img:
        return np.asarray(img.convert("RGB"), dtype=np.int16)


def test_the_stills_show_a_blue_world_that_moves(tmp_path):
    sb = _board()
    first = sb.beats[0].id
    shots = WorldPhotographer(DEFAULT_BRAND_DIR).shoot(_world(first), sb, tmp_path)
    middle, end = _pixels(tmp_path / f"{first}-mid.png"), _pixels(shots.scenes[first])
    assert end.shape == (960, 540, 3)
    zone = end[380:640]
    assert zone.max() > 170  # lit
    assert np.median(zone[..., 2] - zone[..., 0]) > 30  # and blue
    assert np.abs(end - middle).mean() > 1.5
    assert shots.sheet.is_file() and shots.problems == []


def test_the_camera_goes_round_what_covers_its_subject(tmp_path):
    """In a real world a truck stood in front of the book that the scene was about."""
    sb = _board()
    things = [
        {"id": "book", "model": "book", "at": [0, -3]},
        {"id": "truck", "model": "truck", "at": [0.5, 2], "turn": 90},
    ]
    actions = [{"do": "say", "who": "book", "text": "142.0.0.1"}, {"do": "glow", "who": "book"}]
    shot = {"beat_id": sb.beats[0].id, "look": ["book"], "angle": "low", "actions": actions}
    world = World.model_validate({"things": things, "shots": [shot]})
    assert WorldPhotographer(DEFAULT_BRAND_DIR).shoot(world, sb, tmp_path).problems == []


def test_what_was_broken_can_be_whole_again(tmp_path):
    sb = _board()
    one, two = sb.beats[0].id, sb.beats[1].id
    things = [{"id": "doc", "model": "document"}]

    def shoot(folder: str, *second: str) -> np.ndarray:
        shots = [
            {"beat_id": b, "look": ["doc"], "angle": "front", "move": "still", "actions": acts}
            for b, acts in (
                (one, [{"do": "glow", "who": "doc"}, {"do": first, "who": "doc"}]),
                (two, [{"do": second[0], "who": "doc"}]),
            )
        ]
        world = World.model_validate({"things": things, "shots": shots})
        stills = WorldPhotographer(DEFAULT_BRAND_DIR).shoot(world, sb, tmp_path / folder)
        return _pixels(stills.scenes[two])[300:640]

    first = "glow"
    whole = shoot("whole", "join")
    first = "break"
    broken, mended = shoot("broken", "glow"), shoot("mended", "join")
    assert np.abs(mended - whole).mean() < 0.3 < np.abs(broken - whole).mean()


def test_a_video_has_its_world_and_survives_without_it(tmp_path, monkeypatch):
    sb = _board()
    first = sb.beats[0].id
    save_world(tmp_path, _world(first))
    image_path(tmp_path, first).parent.mkdir()
    Image.new("RGB", (9, 16)).save(image_path(tmp_path, first))
    save_visuals(tmp_path, {first: Visual(first, "claude")})
    durations = [0.8] * len(sb.beats)

    def frame(name: str) -> np.ndarray:
        out = tmp_path / f"{name}.mp4"
        preset = engine.RenderPreset.test
        engine.render_storyboard(sb, durations, out, preset, {}, DEFAULT_BRAND_DIR)
        png = tmp_path / f"{name}.png"
        run_ffmpeg(["-v", "error", "-i", str(out), "-frames:v", "1", str(png)])
        return _pixels(png)

    with_world = frame("with")
    real = engine.run_worker

    def broken(module, job, out, **kw):
        if job.get("world"):
            raise engine.RenderError("no graphics")
        return real(module, job, out, **kw)

    monkeypatch.setattr(engine, "run_worker", broken)
    without = frame("without")
    assert np.abs(with_world - without).mean() > 5
