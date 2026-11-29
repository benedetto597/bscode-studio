"""Whisper smoke test on locally synthesized Spanish speech (needs espeak-ng + ffmpeg)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from bscode_studio.voice.transcribe import transcribe

pytestmark = pytest.mark.slow


def test_transcribe_synthesized_spanish(tmp_path: Path):
    espeak = shutil.which("espeak-ng")
    if espeak is None:
        pytest.skip("espeak-ng not installed")
    wav = tmp_path / "clip.wav"
    text = (
        "Hola, bienvenidos a este video. Hoy vamos a hablar de bases de datos "
        "y de como ordenar una lista de numeros."
    )
    subprocess.run([espeak, "-v", "es", "-w", str(wav), text], check=True)
    words = transcribe(wav, model_size="tiny")
    assert len(words) >= 3
    starts = [w.start for w in words]
    assert starts == sorted(starts)
    assert all(w.end >= w.start for w in words)
