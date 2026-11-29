"""concept_flow: up to five numbered steps stacked like a stepper, one reveal each."""

from __future__ import annotations

from manim import (
    BOLD,
    DOWN,
    UP,
    Arrow,
    FadeIn,
    GrowArrow,
    RoundedRectangle,
    Scene,
    VGroup,
    config,
)

from bscode_studio.brand import Brand
from bscode_studio.render.kinds import _common as c
from bscode_studio.render.kinds._timing import plan_steps
from bscode_studio.storyboard.schema import ConceptFlowParams

BOX_H = 1.15
GAP = 0.7
NUM_COL = 1.2  # width of the step-number column inside a box
LABEL_SIZE = 40


def build(scene: Scene, params: c.Params, duration: float, brand: Brand) -> None:
    p = c.typed(ConceptFlowParams, params)
    pal = c.palette(brand)
    n = len(p.boxes)
    avail = c.TOP - c.BOTTOM
    box_h = min(BOX_H, (avail - (n - 1) * GAP) / n)

    labels = [c.label(t, brand.font_sans, LABEL_SIZE, pal.fg, weight=BOLD) for t in p.boxes]
    max_label_w = c.CONTENT_W - NUM_COL - 0.35
    # One font size for every box: shrink all labels by the widest one's factor.
    factor = min(1.0, *(max_label_w / lb.width for lb in labels))
    for lb in labels:
        lb.scale(factor)

    boxes = []
    for k, lb in enumerate(labels):
        frame = RoundedRectangle(
            width=c.CONTENT_W,
            height=box_h,
            corner_radius=0.2,
            stroke_color=pal.border,
            stroke_width=3,
            fill_color=pal.surface,
            fill_opacity=1,
        )
        num = c.label(f"{k + 1:02d}", brand.font_mono, 34, pal.accent, weight=BOLD)
        num.move_to(frame.get_left() + [NUM_COL / 2, 0, 0])
        lb.move_to(frame.get_left() + [NUM_COL + lb.width / 2, 0, 0])
        boxes.append(VGroup(frame, num, lb))
    stack = VGroup(*boxes).arrange(DOWN, buff=GAP)
    c.place(stack)

    arrows = [
        Arrow(
            [a[1].get_x(), a[0].get_bottom()[1], 0],
            [b[1].get_x(), b[0].get_top()[1], 0],
            buff=0.08,
            stroke_width=5,
            max_tip_length_to_length_ratio=0.4,
            color=pal.muted,
        )
        for a, b in zip(boxes, boxes[1:], strict=False)
    ]

    def reveal(k: int):
        anims = [FadeIn(boxes[k], shift=0.2 * UP)]
        if k > 0:
            anims.insert(0, GrowArrow(arrows[k - 1]))
        return anims

    def highlight():
        h = p.highlight
        anims = [
            boxes[h][0]
            .animate.set_stroke(pal.accent, width=4)
            .set_fill(c.mix(pal.surface, pal.accent, 0.22), opacity=1)
        ]
        anims += [boxes[k][2].animate.set_color(pal.muted) for k in range(n) if k != h]
        anims += [boxes[k][1].animate.set_color(pal.muted) for k in range(n) if k != h]
        return anims

    factories = [lambda k=k: reveal(k) for k in range(n)]
    if p.highlight is not None:
        factories.append(highlight)
    plan = plan_steps(duration, config.frame_rate, [1.0] * len(factories))
    c.run(scene, plan, factories)
