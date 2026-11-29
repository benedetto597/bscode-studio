from __future__ import annotations

import math

import numpy as np
import pytest

from bscode_studio.render.kinds._timing import (
    Plan,
    Step,
    anim_seconds,
    plan_steps,
    wait_seconds,
)


def frames(plan: Plan) -> int:
    return sum(s.anim + s.pause for s in plan.steps) + plan.hold


@pytest.mark.parametrize("duration", [0.4, 1.0, 2.0, 2.05, 3.3, 7.77, 30.0])
@pytest.mark.parametrize("fps", [10, 15, 30])
@pytest.mark.parametrize("n", [1, 3, 13])
def test_plan_consumes_exactly_the_duration_in_frames(duration, fps, n):
    plan = plan_steps(duration, fps, [1.0] * n)
    assert frames(plan) == round(duration * fps)
    assert all(s.anim >= 0 and s.pause >= 0 for s in plan.steps)
    assert plan.hold >= 0
    assert len(plan.steps) == n


def test_shares_are_proportional_to_steps_when_time_allows():
    plan = plan_steps(10.0, 30, [1.0] * 4, max_anim=100.0, tail=0.2)
    assert plan.hold == 60
    assert [s.anim for s in plan.steps] == [60, 60, 60, 60]
    assert all(s.pause == 0 for s in plan.steps)


def test_weights_split_the_body():
    plan = plan_steps(4.0, 10, [1.0, 3.0], max_anim=100.0, tail=0.0)
    assert [s.anim for s in plan.steps] == [10, 30]


def test_animations_are_capped_and_the_rest_becomes_a_pause():
    plan = plan_steps(10.0, 30, [1.0, 1.0], max_anim=0.5, tail=0.2)
    for s in plan.steps:
        assert s.anim == 15
        assert s.pause == 120 - 15


def test_per_step_caps():
    plan = plan_steps(4.0, 10, [1.0, 1.0], max_anim=[0.2, 100.0], tail=0.0)
    assert [s.anim for s in plan.steps] == [2, 20]
    assert [s.pause for s in plan.steps] == [18, 0]


def test_every_step_gets_a_frame_before_the_hold_does():
    plan = plan_steps(1.0, 10, [1.0] * 9, tail=0.5)
    assert all(s.anim == 1 for s in plan.steps)
    assert plan.hold == 1


def test_too_short_scales_down_to_instant_steps_never_negative():
    plan = plan_steps(0.3, 10, [1.0] * 6)
    assert frames(plan) == 3
    assert [s.anim for s in plan.steps].count(0) == 3
    assert plan.hold == 0


def test_no_steps_holds_everything():
    plan = plan_steps(2.0, 10, [])
    assert plan == Plan(steps=(), hold=20)


def test_rejects_bad_input():
    with pytest.raises(ValueError):
        plan_steps(0.0, 10, [1.0])
    with pytest.raises(ValueError):
        plan_steps(1.0, 0, [1.0])
    with pytest.raises(ValueError):
        plan_steps(1.0, 10, [0.0])


@pytest.mark.parametrize("fps", [10, 15, 30, 60])
@pytest.mark.parametrize("k", [1, 2, 3, 7, 10, 29, 31, 300])
def test_seconds_map_to_exact_manim_frame_counts(fps, k):
    # Manim plays np.arange(0, run_time, 1/fps) frames and freezes int(t / (1/fps)) frames.
    dt = 1 / fps
    assert len(np.arange(0, anim_seconds(k, fps), dt)) == k
    assert int(wait_seconds(k, fps) / dt) == k
    assert math.isclose(anim_seconds(k, fps), k / fps, abs_tol=1e-3)


def test_step_is_frozen():
    with pytest.raises(AttributeError):
        Step(1, 0).anim = 2  # type: ignore[misc]
