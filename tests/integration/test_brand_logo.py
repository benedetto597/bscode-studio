"""The end card shows the logo that ``brand.toml`` names, whatever its file is called."""

from __future__ import annotations

import shutil
import subprocess
from importlib import resources

import pytest

from bscode_studio.brand import DEFAULT_BRAND_DIR
from bscode_studio.pipeline.services import load_storyboard
from bscode_studio.render.engine import RenderPreset, render_storyboard

pytestmark = pytest.mark.browser

DURS = [0.3, 0.3, 0.3, 0.3, 1.5]
MAGENTA_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64">'
    '<rect width="64" height="64" fill="#ff00ff"/></svg>'
)


def _magenta_pixels(video) -> int:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-sseof", "-0.15", "-i", str(video)]
        + ["-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True,
        check=True,
    ).stdout
    assert len(raw) == 270 * 480 * 3
    return sum(
        r > 200 and g < 80 and b > 200
        for r, g, b in zip(raw[::3], raw[1::3], raw[2::3], strict=True)
    )


def test_end_card_uses_the_configured_logo(tmp_path):
    brand_dir = tmp_path / "brand"
    shutil.copytree(DEFAULT_BRAND_DIR, brand_dir)
    (brand_dir / "logo.png").unlink()
    (brand_dir / "marca.svg").write_text(MAGENTA_SVG, encoding="utf-8")
    toml = brand_dir / "brand.toml"
    text = toml.read_text(encoding="utf-8")
    assert 'logo = "logo.png"' in text
    toml.write_text(text.replace('logo = "logo.png"', 'logo = "marca.svg"'), encoding="utf-8")

    raw = resources.files("bscode_studio.authoring").joinpath("fake_storyboard.json")
    sb = load_storyboard(raw.read_text(encoding="utf-8"))
    out = render_storyboard(sb, DURS, tmp_path / "v.mp4", RenderPreset.test, {}, brand_dir)
    # 102 px wide in the 540 px design: about 51x51 at this size, minus the round corners
    assert _magenta_pixels(out) > 1500
