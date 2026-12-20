"""``render_storyboard`` keeps the last good video until a new one replaces it."""

from __future__ import annotations

import json
from importlib import resources
from pathlib import Path

import pytest

from bscode_studio.render import engine
from bscode_studio.storyboard.schema import Storyboard


class _FailingProc:
    returncode = 1

    def communicate(self, timeout=None):
        return b"boom", None


def test_failed_render_keeps_the_previous_video(tmp_path, monkeypatch):
    raw = resources.files("bscode_studio.authoring").joinpath("fake_storyboard.json")
    sb = Storyboard.model_validate(json.loads(raw.read_text(encoding="utf-8")))
    out = tmp_path / "preview.mp4"
    out.write_bytes(b"old-video")
    seen = {}

    def popen(cmd, **kw):
        seen["job"] = Path(cmd[-1])
        return _FailingProc()

    monkeypatch.setattr(engine.subprocess, "Popen", popen)
    with pytest.raises(engine.RenderError):
        engine.render_storyboard(
            sb, [b.est_seconds for b in sb.beats], out, engine.RenderPreset.test, {}, tmp_path
        )
    assert out.read_bytes() == b"old-video"
    assert seen["job"].name == "job-preview.json"  # one job file per output
