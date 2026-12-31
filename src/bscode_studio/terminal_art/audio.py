"""Cut the chosen moment of a sound to the loop, hide its seam and join it to the video."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from bscode_studio.files import put_in_place
from bscode_studio.terminal_art.spec import TerminalArtError
from bscode_studio.voice.clean import FFmpegError, VoiceInputError, probe, run_ffmpeg
from bscode_studio.voice.clean import _resolve as resolve_binary

RATE = 48_000
FADE = 0.35  # seconds of equal-power crossfade at the seam
MIN_SOUND = 1.0


@dataclass(frozen=True)
class AudioCut:
    path: Path
    start: float = 0.0


def check_audio(cut: AudioCut) -> float:
    """Duration of the sound. Raises when it is unreadable or ``start`` is past its end."""
    try:
        duration = probe(cut.path).duration
    except VoiceInputError as exc:
        raise TerminalArtError("No pude leer el audio: usa MP3, M4A, WAV, OGG o un video") from exc
    if duration < MIN_SOUND:
        raise TerminalArtError("El audio dura menos de un segundo")
    if cut.start > duration - MIN_SOUND:
        raise TerminalArtError(f"El audio dura {duration:.0f} s: elige un segundo de inicio menor")
    return duration


def _pcm(cut: AudioCut, seconds: float) -> np.ndarray:
    cmd = [resolve_binary("ffmpeg"), "-hide_banner", "-nostdin", "-loglevel", "error"]
    cmd += ["-ss", f"{cut.start:.3f}", "-t", f"{seconds:.3f}", "-i", str(cut.path), "-vn"]
    cmd += ["-ac", "2", "-ar", str(RATE), "-f", "f32le", "-"]
    proc = subprocess.run(cmd, capture_output=True, timeout=120, check=False)
    if proc.returncode != 0:
        raise TerminalArtError("No pude leer el audio desde ese momento")
    return np.frombuffer(proc.stdout[: len(proc.stdout) // 8 * 8], np.float32).reshape(-1, 2)


def _seam(sound: np.ndarray, length: int) -> np.ndarray:
    """``length`` samples whose end flows into their start (needs extra samples after them)."""
    fade = min(round(FADE * RATE), len(sound) - length, length)
    out = sound[:length].copy()
    if fade > 0:
        x = np.linspace(0, np.pi / 2, fade, dtype=np.float32)[:, None]
        out[:fade] = sound[length : length + fade] * np.cos(x) + out[:fade] * np.sin(x)
    return out


def loop_audio(sound: np.ndarray, length: int) -> np.ndarray:
    """Exactly ``length`` samples that loop. A sound shorter than the video repeats inside it."""
    if len(sound) < RATE * MIN_SOUND:
        raise TerminalArtError("No queda audio suficiente desde ese momento")
    spare = round(FADE * RATE) // 4  # shortest crossfade that still hides the seam
    if len(sound) >= length + spare:
        return _seam(sound, length)
    turns = -(-length // (len(sound) - spare))
    piece = _seam(sound, -(-length // turns))
    return np.tile(piece, (turns, 1))[:length]


def mux(
    video: Path,
    out: Path,
    seconds: float,
    audio: AudioCut | None,
    *,
    fade_out: float = 0.0,
) -> Path:
    """``video`` plus its sound (looped, or direct with ``fade_out``) or silence at ``out``."""
    out = Path(out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.stem + ".part.mp4")
    pcm = Path(video).with_suffix(".f32")
    if audio is None:
        source = ["-f", "lavfi", "-i", f"anullsrc=channel_layout=stereo:sample_rate={RATE}"]
    else:
        length = round(seconds * RATE)
        raw = _pcm(audio, seconds + FADE + 0.1)
        if fade_out > 0 and len(raw) >= length:
            samples = raw[:length].copy()
        else:
            samples = loop_audio(raw, length)
        if fade_out > 0:
            fade = min(round(fade_out * RATE), len(samples))
            if fade > 0:
                samples = samples.copy()
                samples[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)[:, None]
        np.clip(samples, -1, 1).astype(np.float32).tofile(pcm)
        source = ["-f", "f32le", "-ar", str(RATE), "-ac", "2", "-i", str(pcm)]
    try:
        run_ffmpeg(
            ["-y", "-i", str(video), *source, "-map", "0:v:0", "-map", "1:a:0"]
            + ["-c:v", "copy", "-c:a", "aac", "-b:a", "64k" if audio is None else "192k"]
            + ["-t", f"{seconds:.3f}", "-movflags", "+faststart", str(part)]
        )
        put_in_place(part, out)
    except FFmpegError:
        part.unlink(missing_ok=True)
        raise
    return out
