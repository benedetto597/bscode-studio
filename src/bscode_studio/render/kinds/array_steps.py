"""array_steps: a row of cells driven by ops (highlight, swap, pointer, set), one step each."""

from __future__ import annotations

from manim import (
    BOLD,
    DOWN,
    PI,
    RIGHT,
    UP,
    CyclicReplace,
    FadeIn,
    LaggedStart,
    ManimColor,
    ReplacementTransform,
    RoundedRectangle,
    Scene,
    Text,
    Triangle,
    VGroup,
    config,
)

from bscode_studio.brand import Brand
from bscode_studio.render.kinds import _common as c
from bscode_studio.render.kinds._timing import plan_steps
from bscode_studio.storyboard.schema import ArrayOp, ArrayStepsParams

MAX_CELL = 1.0
GAP_RATIO = 0.16  # gap between cells, as a share of the cell size
ROW_Y = 1.0


class ArrayView:
    """Mutable view of the row; each method returns the animations for one op."""

    def __init__(self, values: list[int], brand: Brand) -> None:
        self.brand = brand
        self.pal = c.palette(brand)
        n = len(values)
        self.size = size = min(MAX_CELL, c.CONTENT_W / (n + (n - 1) * GAP_RATIO))
        self.cells = VGroup(
            *(
                RoundedRectangle(
                    width=size,
                    height=size,
                    corner_radius=0.14 * size,
                    stroke_color=self.pal.border,
                    stroke_width=3,
                    fill_color=self.pal.surface,
                    fill_opacity=1,
                )
                for _ in values
            )
        ).arrange(RIGHT, buff=GAP_RATIO * size)
        self.cells.move_to([c.CENTER_X, ROW_Y, 0])
        self.values = [self._value(v, k) for k, v in enumerate(values)]
        self.indices = VGroup(
            *(
                c.label(str(k), brand.font_mono, 22, self.pal.muted).next_to(cell, DOWN, buff=0.18)
                for k, cell in enumerate(self.cells)
            )
        )
        self.pointers: dict[str, VGroup] = {}  # label -> pointer, in creation order
        self.targets: dict[str, int] = {}
        self.active: set[int] = set()

    def _value(self, v: int, k: int, color: ManimColor | None = None) -> Text:
        t = c.label(str(v), self.brand.font_mono, 40, color or self.pal.fg, weight=BOLD)
        c.fit(t, 0.72 * self.size, 0.5 * self.size)
        return t.move_to(self.cells[k])

    def intro(self):
        cells = [VGroup(cell, val) for cell, val in zip(self.cells, self.values, strict=True)]
        return [
            LaggedStart(*(FadeIn(g, shift=0.15 * UP) for g in cells), lag_ratio=0.08),
            FadeIn(self.indices),
        ]

    def _mark(self, cells: set[int], color: ManimColor):
        anims = []
        for k in self.active - cells:
            anims.append(
                self.cells[k]
                .animate.set_stroke(self.pal.border, width=3)
                .set_fill(self.pal.surface)
            )
        for k in cells:
            anims.append(
                self.cells[k]
                .animate.set_stroke(color, width=5)
                .set_fill(c.mix(self.pal.surface, color, 0.3))
            )
        self.active = set(cells)
        return anims

    def _pointer_spots(self) -> dict[str, list[float]]:
        """Stack pointers that share a cell, oldest closest to the row."""
        level: dict[int, int] = {}
        spots = {}
        for name, k in self.targets.items():
            lv = level.get(k, 0)
            level[k] = lv + 1
            cell = self.cells[k]
            spots[name] = [cell.get_x(), cell.get_top()[1] + 0.15 + 0.7 * lv, 0]
        return spots

    def pointer(self, op: ArrayOp):
        name = (op.label or "p")[:3]
        colors = [self.pal.accent2, self.pal.warn, self.pal.accent]
        is_new = name not in self.pointers
        if is_new:
            color = colors[len(self.pointers) % len(colors)]
            tip = Triangle(fill_color=color, fill_opacity=1, stroke_width=0)
            tip.rotate(PI).scale_to_fit_width(0.24)
            text = c.label(name, self.brand.font_mono, 30, color, weight=BOLD)
            self.pointers[name] = VGroup(text, tip).arrange(DOWN, buff=0.06)
        self.targets.pop(name, None)  # a moved pointer goes on top of its new stack
        self.targets[name] = op.i
        anims = []
        for other, spot in self._pointer_spots().items():
            ptr = self.pointers[other]
            if other == name and is_new:
                ptr.move_to(spot, aligned_edge=DOWN)
                anims.append(FadeIn(ptr, shift=0.2 * DOWN))
            elif not _at(ptr, spot):
                anims.append(ptr.animate.move_to(spot, aligned_edge=DOWN))
        return anims

    def highlight(self, op: ArrayOp):
        return self._mark({op.i}, self.pal.accent)

    def swap(self, op: ArrayOp):
        i, j = op.i, op.j
        anims = self._mark({i, j}, self.pal.warn)
        if i != j:
            anims.append(CyclicReplace(self.values[i], self.values[j], path_arc=PI / 2))
            self.values[i], self.values[j] = self.values[j], self.values[i]
        return anims

    def set(self, op: ArrayOp):
        new = self._value(op.value, op.i, self.pal.accent2)
        anims = self._mark({op.i}, self.pal.accent2)
        anims.append(ReplacementTransform(self.values[op.i], new))
        self.values[op.i] = new
        return anims


def _at(mob: VGroup, spot: list[float]) -> bool:
    bottom = mob.get_bottom()
    return abs(bottom[0] - spot[0]) < 1e-6 and abs(bottom[1] - spot[1]) < 1e-6


def build(scene: Scene, params: c.Params, duration: float, brand: Brand) -> None:
    p = c.typed(ArrayStepsParams, params)
    view = ArrayView(p.values, brand)
    factories = [view.intro]
    factories += [lambda op=op: getattr(view, op.op)(op) for op in p.ops]
    plan = plan_steps(duration, config.frame_rate, [1.0] * len(factories))
    c.run(scene, plan, factories)
