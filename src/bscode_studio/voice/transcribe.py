"""Word-level Spanish transcription with faster-whisper (CPU, int8)."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

WHISPER_MODEL = "small"

_MODELS: dict[str, Any] = {}
_LOCK = threading.Lock()


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    end: float
    prob: float


def _get_model(model_size: str) -> Any:
    """Load the model lazily; cached per size so repeated calls do not reload it."""
    with _LOCK:
        model = _MODELS.get(model_size)
        if model is None:
            from faster_whisper import WhisperModel

            model = WhisperModel(model_size, device="cpu", compute_type="int8")
            _MODELS[model_size] = model
        return model


def transcribe(path: Path, model_size: str = WHISPER_MODEL, language: str = "es") -> list[Word]:
    model = _get_model(model_size)
    segments, _info = model.transcribe(
        str(path), language=language, word_timestamps=True, vad_filter=True
    )
    out: list[Word] = []
    for seg in segments:
        for w in seg.words or []:
            text = w.word.strip()
            if text:
                out.append(Word(text, float(w.start), float(w.end), float(w.probability)))
    return out
