"""Shared Manim helpers for the built-in scene kinds: palette, layout and step runner."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from manim import (
    NORMAL,
    Animation,
    ManimColor,
    Mobject,
    Scene,
    Text,
    config,
    interpolate_color,
)
from manim.animation.animation import prepare_animation
from pydantic import BaseModel

from bscode_studio.brand import Brand
from bscode_studio.render.kinds._timing import Plan, Step, anim_seconds, wait_seconds

# Layout in Manim units on the 9x16 frame. The safe area is x in [-4.5, 2.4] and
# y in [-4.8, 8]. Captions are burned in later at about y in [-3.5, -2.2], so the
# kinds keep their content between BOTTOM and TOP.
LEFT = -4.0
RIGHT = 2.2
CONTENT_W = RIGHT - LEFT
CENTER_X = (LEFT + RIGHT) / 2
TOP = 6.4
BOTTOM = -1.8
CENTER_Y = 2.0

Params = BaseModel | Mapping[str, Any]
StepFactory = Callable[[], Sequence[Animation]]


@dataclass(frozen=True)
class Palette:
    bg: ManimColor
    fg: ManimColor
    surface: ManimColor  # panels and cells
    border: ManimColor  # panel strokes
    muted: ManimColor  # secondary text
    accent: ManimColor
    accent2: ManimColor
    warn: ManimColor


def palette(brand: Brand) -> Palette:
    bg, fg = ManimColor(brand.bg), ManimColor(brand.fg)
    return Palette(
        bg=bg,
        fg=fg,
        surface=interpolate_color(bg, fg, 0.06),
        border=interpolate_color(bg, fg, 0.18),
        muted=interpolate_color(bg, fg, 0.55),
        accent=ManimColor(brand.accent),
        accent2=ManimColor(brand.accent2),
        warn=ManimColor(brand.warn),
    )


def mix(a: ManimColor, b: ManimColor, t: float) -> ManimColor:
    return interpolate_color(a, b, t)


def typed[M: BaseModel](model: type[M], params: Params) -> M:
    """Accept a typed params model or the raw dict from the storyboard."""
    return model.model_validate(params)


def label(s: str, font: str, size: float, color: ManimColor, weight: str = NORMAL) -> Text:
    # No ligatures, so glyph i is character i (emphasis slices rely on it).
    return Text(s, font=font, font_size=size, color=color, weight=weight, disable_ligatures=True)


def fit(mob: Mobject, max_w: float, max_h: float | None = None) -> Mobject:
    """Scale ``mob`` down (never up) to fit the box."""
    factor = max_w / mob.width if mob.width > max_w else 1.0
    if max_h is not None and mob.height * factor > max_h:
        factor = max_h / mob.height
    if factor < 1.0:
        mob.scale(factor)
    return mob


def place(mob: Mobject, *, center_y: float = CENTER_Y, left: float | None = None) -> Mobject:
    """Center ``mob`` (or pin its left edge) and clamp it between BOTTOM and TOP."""
    mob.move_to([CENTER_X, center_y, 0])
    if left is not None:
        mob.shift([left - mob.get_left()[0], 0, 0])
    if mob.get_top()[1] > TOP:
        mob.shift([0, TOP - mob.get_top()[1], 0])
    if mob.get_bottom()[1] < BOTTOM:
        mob.shift([0, BOTTOM - mob.get_bottom()[1], 0])
    return mob


def _apply_instantly(scene: Scene, anims: Sequence[Animation]) -> None:
    """Jump straight to each animation's end state, as Scene.play would leave it."""
    prepared = [prepare_animation(a) for a in anims]
    scene.add_mobjects_from_animations(prepared)
    for anim in prepared:
        anim._setup_scene(scene)  # adds introducers (also inside groups), like Scene.play
        anim.begin()
        anim.finish()
        anim.clean_up_from_scene(scene)


def play_step(scene: Scene, step: Step, fps: float, anims: Sequence[Animation]) -> None:
    """Play ``anims`` in exactly ``step.anim`` frames, then freeze ``step.pause`` frames."""
    pause = step.pause
    if not anims:
        pause += step.anim
    elif step.anim >= 2:
        scene.play(*anims, run_time=anim_seconds(step.anim, fps))
    else:
        # 0 or 1 frame: a 1-frame play would only show the start state, so apply
        # the end state now and let the pause show it.
        _apply_instantly(scene, anims)
        pause += step.anim
    if pause > 0:
        scene.wait(wait_seconds(pause, fps), frozen_frame=True)


def run(scene: Scene, plan: Plan, factories: Sequence[StepFactory]) -> None:
    """Run one lazy factory per step (each sees the state left by the previous one)."""
    fps = config.frame_rate
    for step, factory in zip(plan.steps, factories, strict=True):
        play_step(scene, step, fps, factory())
    if plan.hold > 0:
        scene.wait(wait_seconds(plan.hold, fps), frozen_frame=True)
