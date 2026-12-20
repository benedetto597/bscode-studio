from __future__ import annotations

import pytest

from bscode_studio.render.html.schedule import StepSpec, Timed, schedule
from bscode_studio.render.kinds._timing import plan_steps
from bscode_studio.voice.transcribe import Word

FPS = 30


def _w(text: str, start: float) -> Word:
    return Word(text=text, start=start, end=start + 0.3, prob=0.9)


def test_schedule_matches_plan_without_words():
    specs = [StepSpec(), StepSpec(weight=2), StepSpec()]
    got = schedule(specs, 10.0, 4.0, FPS)
    plan = plan_steps(4.0, FPS, [1, 2, 1], max_anim=[0.6, 0.6, 0.6])
    cursor = 0
    for step, timed in zip(plan.steps, got, strict=True):
        assert timed.start == pytest.approx(10.0 + cursor / FPS)
        assert timed.dur == pytest.approx(step.anim / FPS)
        cursor += step.anim + step.pause


def test_anchor_moves_step_to_word_minus_015():
    specs = [StepSpec(), StepSpec(anchor="bloque")]
    words = [_w("Cada", 5.0), _w("bloque", 7.0), _w("guarda", 7.4)]
    got = schedule(specs, 5.0, 4.0, FPS, words)
    assert got[1].start == pytest.approx(6.85, abs=1 / FPS)


def test_anchor_out_of_order_is_ignored():
    # step 2's word is spoken before step 1's: step 2 must not jump ahead of step 1
    specs = [StepSpec(anchor="hash"), StepSpec(anchor="bloque")]
    words = [_w("bloque", 0.5), _w("hash", 2.5)]
    got = schedule(specs, 0.0, 4.0, FPS, words)
    assert got[0].start == pytest.approx(2.35, abs=1 / FPS)
    assert got[1].start >= got[0].start


def test_anchor_not_spoken_keeps_plan():
    specs = [StepSpec(), StepSpec(anchor="nada")]
    assert schedule(specs, 0.0, 3.0, FPS, [_w("hola", 0.2)]) == schedule(specs, 0.0, 3.0, FPS)


def test_words_outside_the_beat_are_ignored():
    specs = [StepSpec(), StepSpec(anchor="bloque")]
    words = [_w("bloque", 9.0)]  # next beat
    assert schedule(specs, 0.0, 3.0, FPS, words) == schedule(specs, 0.0, 3.0, FPS)


def test_accent_insensitive_anchor():
    specs = [StepSpec(), StepSpec(anchor="Función")]
    got = schedule(specs, 0.0, 4.0, FPS, [_w("una", 0.5), _w("funcion,", 2.0)])
    assert got[1].start == pytest.approx(1.85, abs=1 / FPS)


def test_anchor_late_in_beat_still_finishes_before_last_frame():
    specs = [StepSpec(), StepSpec(anchor="fin", max_anim=0.6)]
    got = schedule(specs, 0.0, 2.0, FPS, [_w("fin", 1.95)])
    last_frame = (round(2.0 * FPS) - 1) / FPS
    assert got[1].start + got[1].dur <= last_frame + 1e-9


def test_too_short_beat_reaches_final_state():
    got = schedule([StepSpec()] * 5, 0.0, 1.5, FPS)
    last_frame = (round(1.5 * FPS) - 1) / FPS
    assert len(got) == 5
    assert all(t.start + t.dur <= last_frame + 1e-9 for t in got)
    assert all(t.dur >= 0 for t in got)


def test_starts_are_monotonic_and_on_frame_grid():
    specs = [StepSpec(anchor="b"), StepSpec(), StepSpec(anchor="a")]
    got = schedule(specs, 1.0, 5.0, FPS, [_w("a", 1.2), _w("b", 4.0)])
    starts = [t.start for t in got]
    assert starts == sorted(starts)
    for s in starts:
        assert (s - 1.0) * FPS == pytest.approx(round((s - 1.0) * FPS))


def test_empty_specs():
    assert schedule([], 0.0, 2.0, FPS) == []


def test_timed_is_hashable_value():
    assert Timed(1.0, 0.5) == Timed(1.0, 0.5)
