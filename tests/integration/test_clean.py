"""Voice cleanup: accepts speech-like audio, rejects bad input. Needs only ffmpeg."""

from __future__ import annotations

from pathlib import Path

import pytest

from bscode_studio.voice import clean as clean_mod
from bscode_studio.voice.clean import (
    VoiceInputError,
    clean_voice,
    measure_loudness,
    probe,
    run_ffmpeg,
)

pytestmark = pytest.mark.render

# Speech-like: AM tones + pink noise (about -25 dBFS peak), 1 s of silence at each end.
_SPEECH = (
    "sine=f=220:sample_rate=48000[a];"
    "sine=f=440:sample_rate=48000[b];"
    "anoisesrc=color=pink:sample_rate=48000:amplitude=0.05[n];"
    "[a][b][n]amix=inputs=3:normalize=0,tremolo=f=4:d=0.8,volume=-12dB,"
    "atrim=0:{body},adelay=1000:all=1,apad=pad_dur=1[out]"
)


def _gen(dst: Path, body: float, *codec_args: str, rate: int = 48000, channels: int = 2) -> Path:
    graph = _SPEECH.format(body=body)
    run_ffmpeg(
        ["-y", "-filter_complex", graph, "-map", "[out]", "-ar", str(rate), "-ac", str(channels)]
        + list(codec_args)
        + [str(dst)]
    )
    return dst


@pytest.fixture(scope="session")
def audio_dir(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("voice")
    _gen(d / "speech.wav", 8.0, rate=44100)
    _gen(d / "speech.webm", 8.0, "-c:a", "libopus")
    _gen(d / "short.wav", 0.5)  # 0.5 + 2 s silence = 2.5 s
    _gen(d / "long.wav", 179.5, "-c:a", "pcm_s16le", rate=8000, channels=1)  # ~181.5 s
    (d / "empty.wav").write_bytes(b"")
    (d / "fake.wav").write_text("this is not audio", encoding="utf-8")
    return d


@pytest.mark.parametrize("name", ["speech.wav", "speech.webm"])
def test_clean_voice_normalizes(audio_dir, tmp_path, name):
    src = audio_dir / name
    dst = tmp_path / "out.wav"
    report = clean_voice(src, dst)

    out = probe(dst)
    assert out.sample_rate == 48000
    assert out.channels == 1
    assert abs(measure_loudness(dst) - (-14.0)) <= 1.0
    assert report.output_tp <= -1.0
    assert probe(src).duration - out.duration >= 1.5
    assert report.duration == pytest.approx(out.duration, abs=0.1)


@pytest.mark.parametrize(
    ("name", "needle"),
    [("empty.wav", None), ("short.wav", "corto"), ("fake.wav", None), ("long.wav", "largo")],
)
def test_rejects_bad_input(audio_dir, tmp_path, name, needle):
    with pytest.raises(VoiceInputError) as exc:
        clean_voice(audio_dir / name, tmp_path / "out.wav")
    if needle:
        assert needle in str(exc.value)


def test_rejects_oversize(audio_dir, tmp_path, monkeypatch):
    real_stat = Path.stat

    class _Big:
        def __init__(self, st):
            self._st = st
            self.st_size = 51 * 1024 * 1024

        def __getattr__(self, item):
            return getattr(self._st, item)

    def fake_stat(self, *a, **kw):
        st = real_stat(self, *a, **kw)
        return _Big(st) if self.name == "speech.wav" else st

    monkeypatch.setattr(Path, "stat", fake_stat)
    with pytest.raises(VoiceInputError, match="grande"):
        clean_voice(audio_dir / "speech.wav", tmp_path / "out.wav")


def test_run_ffmpeg_error_has_stderr_tail(tmp_path):
    with pytest.raises(clean_mod.FFmpegError) as exc:
        run_ffmpeg(["-i", str(tmp_path / "missing.wav"), str(tmp_path / "o.wav")])
    assert "missing.wav" in str(exc.value)
