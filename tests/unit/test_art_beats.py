"""The cuts of an edit fall on the beat: first, the beat has to be found."""

from __future__ import annotations

import numpy as np
import pytest

from bscode_studio.art.beats import CLEAR, RATE, STEP, find_pulse, song_pulse, steady
from tests.art_support import SONG_RATE, save_song, song


def _nearest(found: np.ndarray, beats: np.ndarray) -> np.ndarray:
    """Distance to the closest beat or half beat: both sound on time."""
    half = np.sort(np.r_[beats, beats[:-1] + np.diff(beats) / 2])
    return np.abs(found[:, None] - half).min(axis=1)


def test_constants():
    assert (RATE, CLEAR, STEP) == (SONG_RATE, 0.35, 0.5)


@pytest.mark.parametrize("soft", [False, True], ids=["drums", "soft"])
@pytest.mark.parametrize("bpm", [72, 96, 124, 160])
def test_every_pulse_falls_on_the_beat_for_a_whole_minute(bpm, soft):
    samples, beats = song(bpm, 62, soft=soft, seed=bpm)
    pulse = find_pulse(samples, 60)
    times = np.array(pulse.times)
    assert pulse.clear
    assert _nearest(times[(times > 1) & (times < 60)], beats).max() < 0.05
    ratio = pulse.bpm / bpm
    assert min(abs(ratio - r) for r in (0.5, 1, 2)) < 0.04
    assert pulse.period == pytest.approx(60 / pulse.bpm, rel=0.04)
    # it covers all the time asked for, without gaps
    steps = np.diff(times)
    assert (steps > 0).all() and steps.max() < 1.5 * pulse.period
    assert 0 <= times[0] < pulse.period and times[-1] >= 60 - pulse.period
    assert times[-1] <= 60 + pulse.period


def test_noise_and_silence_have_no_clear_pulse():
    noise = np.random.default_rng(0).normal(0, 0.2, RATE * 30).astype(np.float32)
    assert find_pulse(noise, 30) == steady(30)
    assert find_pulse(np.zeros(RATE * 30, np.float32), 30) == steady(30)


@pytest.mark.parametrize("seconds", [0, 0.01, 1, 3])
def test_very_little_sound_does_not_break(seconds):
    samples, _ = song(120, 4)
    assert find_pulse(samples[: round(seconds * RATE)], 20) == steady(20)


def test_steady_pulse():
    pulse = steady(8)
    assert not pulse.clear and pulse.period == STEP and pulse.bpm == 120
    assert pulse.times[0] == 0 and pulse.times[-1] >= 8 - STEP
    assert set(np.diff(pulse.times)) == {STEP}


@pytest.mark.render
def test_the_pulse_counts_from_the_chosen_second(tmp_path):
    samples, beats = song(100, 40, seed=3)
    path = save_song(tmp_path / "song.wav", samples)
    times = np.array(song_pulse(path, 7.3, 20).times)
    assert times[-1] <= 21
    assert _nearest(times[times > 1] + 7.3, beats).max() < 0.05


@pytest.mark.render
def test_a_song_shorter_than_asked_keeps_the_pulse_going(tmp_path):
    samples, _ = song(100, 20, seed=3)
    pulse = song_pulse(save_song(tmp_path / "song.wav", samples), 8, 60)
    assert pulse.clear and pulse.times[-1] >= 60 - pulse.period
