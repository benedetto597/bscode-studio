"""Find the beat of a song using spectral flux onset detection and Ellis dynamic programming."""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from bscode_studio.voice.clean import run_ffmpeg

RATE = 22_050
CLEAR = 0.35  # below this confidence the song has no clear pulse
STEP = 0.5  # even pulse when there is no clear one

_HOP = 256
_WINDOW = 1024
_MIN_SECONDS = 4


@dataclass(frozen=True)
class Pulse:
    """Beat timestamps in seconds from the chosen start, with tempo and clarity."""

    times: tuple[float, ...]
    bpm: float
    clear: bool

    @property
    def period(self) -> float:
        """Median difference between consecutive beat times, in seconds."""
        if len(self.times) < 2:
            return float(60.0 / self.bpm)
        return float(np.median(np.diff(self.times)))


def steady(seconds: float) -> Pulse:
    """Return an even 120 BPM pulse every ``STEP`` seconds covering ``seconds``."""
    count = max(1, int(seconds / STEP) + 1)
    return Pulse(times=tuple(float(i * STEP) for i in range(count)), bpm=120.0, clear=False)


def _onset_envelope(samples: np.ndarray) -> np.ndarray:
    frames = sliding_window_view(samples, _WINDOW)[::_HOP] * np.hanning(_WINDOW)
    mag = np.log1p(100 * np.abs(np.fft.rfft(frames, axis=1)) / _WINDOW)
    diff = np.maximum(0, np.diff(mag, axis=0)).sum(1)
    diff = diff - np.convolve(diff, np.ones(43) / 43, "same")
    return np.maximum(0, diff) / (diff.std() + 1e-9)


def _estimate_lag(onset: np.ndarray, fps: float) -> tuple[int, float]:
    ac = np.correlate(onset, onset, "full")[len(onset) - 1 :]
    if ac[0] <= 0:
        return 0, 0.0
    lags = np.arange(int(fps * 60 / 190), int(fps * 60 / 60))
    weight = np.exp(-0.5 * (np.log2(60 * fps / lags / 115) / 0.7) ** 2)
    lag = int(lags[int(np.argmax(ac[lags] * weight))])
    return lag, float(ac[lag] / ac[0])


def _track_beats(onset: np.ndarray, lag: int) -> list[float]:
    score = onset.copy()
    back = np.full(len(onset), -1)
    for i in range(lag // 2, len(onset)):
        before = np.arange(max(0, i - 2 * lag), i - lag // 2 + 1)
        if not len(before):
            continue
        v = score[before] - 100 * np.log((i - before) / lag) ** 2
        j = int(np.argmax(v))
        if v[j] > 0:
            score[i] += v[j]
            back[i] = before[j]
    idx = int(len(onset) - lag + np.argmax(score[-lag:]))
    frames: list[int] = []
    while idx >= 0:
        frames.append(idx)
        idx = int(back[idx])
    frames.reverse()
    return [float(i * _HOP / RATE + _WINDOW / 2 / RATE) for i in frames]


def _cover(times: list[float], period: float, seconds: float) -> tuple[float, ...]:
    head: list[float] = []
    first = times[0]
    while first >= period:
        first -= period
        head.append(first)
    head.reverse()
    covered = head + times
    limit = seconds + 0.5 * period
    covered = [t for t in covered if t <= limit] or [covered[0]]
    while covered[-1] < seconds - 0.5 * period:
        covered.append(covered[-1] + period)
    return tuple(float(t) for t in covered)


def find_pulse(samples: np.ndarray, seconds: float) -> Pulse:
    """Find the beat of mono audio ``samples`` (at ``RATE``) covering ``seconds``."""
    x = np.asarray(samples, dtype=np.float32).ravel()
    if len(x) < _MIN_SECONDS * RATE:
        return steady(seconds)
    onset = _onset_envelope(x)
    fps = RATE / _HOP
    lag, confidence = _estimate_lag(onset, fps)
    if confidence < CLEAR:
        return steady(seconds)
    times = _track_beats(onset, lag)
    period = float(np.median(np.diff(times))) if len(times) >= 2 else float(lag / fps)
    return Pulse(
        times=_cover(times, period, seconds),
        bpm=float(60 * fps / lag),
        clear=True,
    )


def song_pulse(song: Path, start: float, seconds: float) -> Pulse:
    """Decode ``song`` from ``start`` for up to ``seconds`` + 1 and return its beat pulse."""
    with tempfile.TemporaryDirectory() as tmp:
        pcm = Path(tmp) / "audio.f32"
        run_ffmpeg(
            [
                "-y",
                "-loglevel",
                "error",
                "-ss",
                f"{start:.3f}",
                "-t",
                f"{seconds + 1:.3f}",
                "-i",
                str(song),
                "-vn",
                "-ac",
                "1",
                "-ar",
                str(RATE),
                "-f",
                "f32le",
                str(pcm),
            ]
        )
        samples = np.fromfile(pcm, dtype="<f4")
    return find_pulse(samples, seconds)
