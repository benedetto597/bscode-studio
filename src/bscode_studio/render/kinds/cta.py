"""cta: where the full code lives and who to follow."""

from __future__ import annotations

from manim import BOLD, DOWN, LEFT, UP, FadeIn, RoundedRectangle, Scene, VGroup, config

from bscode_studio.brand import Brand
from bscode_studio.render.kinds import _common as c
from bscode_studio.render.kinds._timing import plan_steps
from bscode_studio.storyboard.schema import CtaParams

HEADLINE = "Código completo\nen GitHub"
FOLLOW = "Sígueme para más"


def build(scene: Scene, params: c.Params, duration: float, brand: Brand) -> None:
    p = c.typed(CtaParams, params)
    pal = c.palette(brand)

    headline = c.label(HEADLINE, brand.font_sans, 72, pal.fg, weight=BOLD)
    headline[HEADLINE.index("GitHub") :].set_color(pal.accent)
    c.fit(headline, c.CONTENT_W)

    repo = c.label(p.repo_label, brand.font_mono, 30, pal.accent2)
    c.fit(repo, c.CONTENT_W - 0.7)
    pill = RoundedRectangle(
        width=repo.width + 0.7,
        height=repo.height + 0.55,
        corner_radius=0.22,
        stroke_color=pal.border,
        stroke_width=3,
        fill_color=pal.surface,
        fill_opacity=1,
    )
    repo.move_to(pill)
    repo_box = VGroup(pill, repo)

    follow = c.label(FOLLOW, brand.font_sans, 40, pal.muted)
    handle = c.label(brand.handle, brand.font_sans, 84, pal.accent, weight=BOLD)
    c.fit(handle, c.CONTENT_W)

    top = VGroup(headline, repo_box).arrange(DOWN, buff=0.5, aligned_edge=LEFT)
    bottom = VGroup(follow, handle).arrange(DOWN, buff=0.25, aligned_edge=LEFT)
    card = VGroup(top, bottom).arrange(DOWN, buff=1.3, aligned_edge=LEFT)
    c.place(card, left=c.LEFT)

    factories = [
        lambda: [FadeIn(headline, shift=0.3 * UP)],
        lambda: [FadeIn(repo_box, shift=0.2 * LEFT)],
        lambda: [FadeIn(follow, shift=0.2 * UP)],
        lambda: [FadeIn(handle, shift=0.3 * UP, scale=0.94)],
    ]
    plan = plan_steps(duration, config.frame_rate, [1.0] * len(factories))
    c.run(scene, plan, factories)
