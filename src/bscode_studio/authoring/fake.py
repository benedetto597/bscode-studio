"""Deterministic author for tests and offline runs."""

from __future__ import annotations

import json
from importlib import resources

from bscode_studio.authoring.base import parse_storyboard
from bscode_studio.ideas.models import Idea
from bscode_studio.storyboard.schema import Beat, Storyboard

MINIMAL_SCENE = "from manim import *\n\n\ndef build(scene, duration):\n    scene.wait(duration)\n"


class FakeAuthor:
    name = "fake"

    def write_storyboard(
        self, idea: Idea, note: str | None = None, error: str | None = None
    ) -> Storyboard:
        text = (
            resources.files("bscode_studio.authoring")
            .joinpath("fake_storyboard.json")
            .read_text(encoding="utf-8")
        )
        return parse_storyboard(json.loads(text))

    def write_custom_scene(self, beat: Beat, error: str | None = None) -> str:
        return MINIMAL_SCENE
