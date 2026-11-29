"""code_reveal: an editor window that types the code line by line, then highlights lines."""

from __future__ import annotations

from manim import (
    UP,
    AddTextLetterByLetter,
    Code,
    FadeIn,
    Rectangle,
    Scene,
    VGroup,
    config,
)

from bscode_studio.brand import Brand
from bscode_studio.render.kinds import _common as c
from bscode_studio.render.kinds._timing import plan_steps
from bscode_studio.storyboard.schema import CodeRevealParams

BASE_SIZE = 24
MAX_SCALE = 1.8  # caps short snippets at an effective font size of about 43
WIDE_LEFT = -4.2  # code gets a little more width than text kinds (40-char lines)
WIDE_RIGHT = 2.25
TYPE_SECONDS_PER_CHAR = 0.035
DIM = 0.45


def build(scene: Scene, params: c.Params, duration: float, brand: Brand) -> None:
    p = c.typed(CodeRevealParams, params)
    pal = c.palette(brand)
    code = Code(
        code_string=p.code,
        language=p.language,
        formatter_style="github-dark",
        background="window",
        background_config={
            "fill_color": pal.surface,
            "stroke_color": pal.border,
            "stroke_width": 2,
            "corner_radius": 0.2,
            "buff": 0.3,
        },
        paragraph_config={"font": brand.font_mono, "font_size": BASE_SIZE},
    )
    code.line_numbers.set_color(pal.muted)
    max_w, max_h = WIDE_RIGHT - WIDE_LEFT, c.TOP - c.BOTTOM
    code.scale(min(max_w / code.width, max_h / code.height, MAX_SCALE))
    c.place(code)
    if code.get_left()[0] < WIDE_LEFT:
        code.shift([WIDE_LEFT - code.get_left()[0], 0, 0])

    nums = code.line_numbers
    pitch = (
        (nums[0].get_y() - nums[-1].get_y()) / (len(nums) - 1)
        if len(nums) > 1
        else nums[0].height * 2
    )
    bg = code.background
    lines = list(code.code_lines)
    typed_lines = [k for k, line in enumerate(lines) if line.family_members_with_points()]

    def bar(k: int) -> VGroup:
        y = nums[k].get_y()
        band = Rectangle(
            width=bg.width - 0.06,
            height=pitch,
            stroke_width=0,
            fill_color=pal.accent,
            fill_opacity=0.18,
        ).move_to([bg.get_x(), y, 0])
        gutter = Rectangle(
            width=0.08, height=pitch, stroke_width=0, fill_color=pal.accent, fill_opacity=1
        ).move_to([bg.get_left()[0] + 0.07, y, 0])
        return VGroup(band, gutter).set_z_index(1)  # under the text, over the panel

    bg.set_z_index(0)
    nums.set_z_index(2)
    for line in lines:
        line.set_z_index(2)

    def window():
        return [FadeIn(VGroup(bg, nums), shift=0.2 * UP)]

    def type_line(k: int):
        return [AddTextLetterByLetter(lines[k])]

    lit: set[int] = set()

    def highlight(k: int):
        lit.add(k)
        anims = [FadeIn(bar(k))]
        for j in typed_lines:
            anims.append(lines[j].animate.set_opacity(1.0 if j in lit else DIM))
        return anims

    highlights = [h - 1 for h in dict.fromkeys(p.highlight_lines)]
    factories = [window]
    caps = [0.6]
    factories += [lambda k=k: type_line(k) for k in typed_lines]
    caps += [max(0.15, TYPE_SECONDS_PER_CHAR * len(lines[k])) for k in typed_lines]
    factories += [lambda k=k: highlight(k) for k in highlights]
    caps += [0.5] * len(highlights)
    plan = plan_steps(duration, config.frame_rate, [1.0] * len(factories), max_anim=caps)
    c.run(scene, plan, factories)
