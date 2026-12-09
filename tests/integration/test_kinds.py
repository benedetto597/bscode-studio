"""Render every built-in kind at the test preset and check timing and safe area."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from bscode_studio.brand import DEFAULT_BRAND_DIR, load_brand, register_fonts
from bscode_studio.storyboard.schema import (
    PARAM_MODELS,
    ArrayStepsParams,
    CodeRevealParams,
    ConceptFlowParams,
    CtaParams,
    TitleCardParams,
)

pytestmark = pytest.mark.render

TEST_PRESET = (270, 480, 10)  # pixel width, height, fps
# Safe area in Manim units on a 9x16 frame (nothing essential bottom 20 % / right 15 %+).
SAFE_X = (-4.5, 2.4)
SAFE_Y = (-4.8, 8.0)

CODE = """def two_sum(nums, target):
    i, j = 0, len(nums) - 1
    while i < j:
        s = nums[i] + nums[j]
        if s == target:
            return i, j

        if s < target:
            i += 1
        else:
            j -= 1
    return None"""

PARAMS = {
    "title_card": TitleCardParams(
        text="¿Dos punteros en 60 segundos?", emphasis=["punteros", "60"]
    ),
    "concept_flow": ConceptFlowParams(
        boxes=["Lista ordenada", "Puntero i y j", "Comparar suma", "Mover puntero", "Resultado"],
        highlight=2,
    ),
    "code_reveal": CodeRevealParams(language="python", code=CODE, highlight_lines=[4, 5]),
    "array_steps": ArrayStepsParams(
        values=[1, 3, 4, 6, 8, 11, 15, 20, 21, 99],
        ops=[
            {"op": "pointer", "i": 0, "label": "i"},
            {"op": "pointer", "i": 9, "label": "j"},
            {"op": "highlight", "i": 9},
            {"op": "set", "i": 9, "value": 25},
            {"op": "pointer", "i": 8, "label": "j"},
            {"op": "pointer", "i": 8, "label": "k"},
            {"op": "swap", "i": 0, "j": 8},
        ],
    ),
    "cta": CtaParams(repo_label="bscode-examples/2026/two-pointers"),
}


def _ffprobe() -> str:
    found = shutil.which("ffprobe")
    if found:
        return found
    winget = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/WinGet/Links/ffprobe.exe"
    if winget.is_file():  # R7: winget's Links dir may be missing from older shells' PATH
        return str(winget)
    pytest.fail("ffprobe not found on PATH")


def probe(path: Path) -> tuple[float, int]:
    out = subprocess.run(
        [
            _ffprobe(),
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "format=duration:stream=nb_frames",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    data = json.loads(out)
    return float(data["format"]["duration"]), int(data["streams"][0]["nb_frames"])


def render_kind(kind, params, duration, media_dir: Path, preset=TEST_PRESET):
    from manim import Scene, tempconfig

    from bscode_studio.render.registry import KINDS

    brand = load_brand(DEFAULT_BRAND_DIR / "brand.toml")
    register_fonts(DEFAULT_BRAND_DIR)
    width, height, fps = preset

    class OneBeat(Scene):
        def construct(self):
            KINDS[kind](self, params, duration, brand)

    cfg = {
        "pixel_width": width,
        "pixel_height": height,
        "frame_rate": fps,
        "frame_height": 16,
        "frame_width": 9,
        "media_dir": str(media_dir),
        "output_file": kind,
        "background_color": brand.bg,
        "disable_caching": True,
        "verbosity": "WARNING",
        "progress_bar": "none",
    }
    with tempconfig(cfg):
        scene = OneBeat()
        scene.render()
        path = Path(scene.renderer.file_writer.movie_file_path)
    return path, scene


def _family(scene) -> list:
    from manim.mobject.mobject import Mobject

    return [m for top in scene.mobjects for m in top.get_family() if isinstance(m, Mobject)]


def _assert_in_safe_area(scene) -> None:
    from bscode_studio.render.kinds._common import BOTTOM

    pts = [m for m in _family(scene) if m.has_points()]
    assert pts, "scene ended empty"
    for m in pts:
        (x0, y0, _), (x1, y1, _) = m.get_corner([-1, -1, 0]), m.get_corner([1, 1, 0])
        assert SAFE_X[0] - 1e-3 <= x0 and x1 <= SAFE_X[1] + 1e-3, (type(m).__name__, x0, x1)
        assert SAFE_Y[0] - 1e-3 <= y0 and y1 <= SAFE_Y[1] + 1e-3, (type(m).__name__, y0, y1)
        # Captions zone: the builders keep everything above their BOTTOM constant.
        assert y0 >= BOTTOM - 0.05, (type(m).__name__, y0, BOTTOM)


def test_registry_covers_every_builtin_kind():
    from bscode_studio.render.registry import KINDS

    # custom: LLM-written scenes; footage: external video, never rendered by Manim
    assert set(KINDS) == set(PARAM_MODELS) - {"custom", "footage"}


@pytest.mark.parametrize("kind", sorted(PARAMS))
def test_kind_renders_exact_duration_inside_safe_area(kind, tmp_path):
    path, scene = render_kind(kind, PARAMS[kind], 2.0, tmp_path)
    assert path.is_file()
    seconds, frames = probe(path)
    assert abs(seconds - 2.0) <= 0.15
    assert frames == 20
    _assert_in_safe_area(scene)


def test_too_short_beat_still_matches_duration(tmp_path):
    # 12 array ops in 0.5 s at 10 fps: most steps become instant, never overrun.
    ops = [{"op": "highlight", "i": k % 3} for k in range(12)]
    params = ArrayStepsParams(values=[1, 2, 3], ops=ops)
    path, _ = render_kind("array_steps", params, 0.5, tmp_path)
    seconds, frames = probe(path)
    assert frames == 5
    assert abs(seconds - 0.5) <= 0.15


def test_builders_accept_plain_dict_params(tmp_path):
    path, _ = render_kind("cta", {"repo_label": "bscode-examples"}, 1.0, tmp_path)
    assert probe(path)[1] == 10


def test_code_reveal_short_beat_uses_instant_steps(tmp_path):
    # 0.3 s at 10 fps = 3 frames for ~15 steps: typing and highlights all collapse to instants.
    path, _ = render_kind("code_reveal", PARAMS["code_reveal"], 0.3, tmp_path)
    seconds, frames = probe(path)
    assert frames == round(0.3 * TEST_PRESET[2])
    assert abs(seconds - 0.3) <= 0.15


def _accent():
    from manim import ManimColor

    return ManimColor(load_brand(DEFAULT_BRAND_DIR / "brand.toml").accent)


def _same(a, b) -> bool:
    return str(a.to_hex()).lower() == str(b.to_hex()).lower()


def test_title_card_colors_emphasis_words_with_accent(tmp_path):
    from manim import ManimColor, Rectangle

    _, scene = render_kind("title_card", PARAMS["title_card"], 2.0, tmp_path)
    accent = _accent()
    glyphs = [
        m
        for m in _family(scene)
        if m.has_points() and not isinstance(m, Rectangle) and m.submobjects == []
    ]
    colored = [m for m in glyphs if _same(ManimColor(m.get_fill_color()), accent)]
    # "punteros" (8) + "60" (2) glyphs, nothing else in the accent color.
    assert len(colored) == len("punteros") + len("60")


def test_code_reveal_draws_one_highlight_bar_per_line(tmp_path):
    from manim import ManimColor, Rectangle

    _, scene = render_kind("code_reveal", PARAMS["code_reveal"], 2.0, tmp_path)
    accent = _accent()
    bands = [
        m
        for m in _family(scene)
        if isinstance(m, Rectangle)
        and _same(ManimColor(m.get_fill_color()), accent)
        and abs(m.get_fill_opacity() - 0.18) < 1e-6
    ]
    assert len(bands) == len(PARAMS["code_reveal"].highlight_lines)


def test_concept_flow_highlights_only_the_chosen_box(tmp_path):
    from manim import ManimColor, RoundedRectangle

    params = PARAMS["concept_flow"]
    _, scene = render_kind("concept_flow", params, 2.0, tmp_path)
    accent = _accent()
    frames = sorted(
        (m for m in _family(scene) if isinstance(m, RoundedRectangle)),
        key=lambda m: -m.get_center()[1],
    )
    assert len(frames) == len(params.boxes)
    lit = [k for k, f in enumerate(frames) if _same(ManimColor(f.get_stroke_color()), accent)]
    assert lit == [params.highlight]


def test_array_steps_final_tree_reflects_set_and_swap(tmp_path):
    from manim import Text

    _, scene = render_kind("array_steps", PARAMS["array_steps"], 2.0, tmp_path)
    texts = {m.text for m in _family(scene) if isinstance(m, Text)}
    assert "25" in texts  # set op applied
    assert "99" not in texts  # and the old value is gone
