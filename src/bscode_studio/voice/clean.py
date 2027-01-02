"""Voice cleanup: validate a narration take, then denoise, trim and loudness-normalize it.

Everything shells out to ffmpeg/ffprobe through :func:`run_ffmpeg` (argv list, no shell).
Messages of :class:`VoiceInputError` are shown verbatim in the panel, so they are short
bilingual sentences (ES · EN).
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import threading
from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

MAX_BYTES = 50 * 1024 * 1024
MIN_SECONDS = 5.0
MAX_SECONDS = 180.0
TARGET_I = -14.0
TARGET_TP = -1.5
TARGET_LRA = 11.0
TIMEOUT_SECONDS = 300
STDERR_TAIL_LINES = 20

# Downmix first: loudness must be measured on the mono signal that is actually delivered
# (stereo energy sums to ~3 LU louder than its mono downmix).
_BASE_CHAIN = (
    "aformat=sample_rates=48000:channel_layouts=mono,"
    "highpass=f=80,afftdn,"
    "silenceremove=start_periods=1:start_threshold=-50dB,areverse,"
    "silenceremove=start_periods=1:start_threshold=-50dB,areverse"
)
_LOUDNORM = f"loudnorm=I={TARGET_I:g}:TP={TARGET_TP:g}:LRA={TARGET_LRA:g}"


class VoiceInputError(Exception):
    """The uploaded audio is unusable; the message is user-facing."""


class FFmpegError(RuntimeError):
    """ffmpeg/ffprobe exited non-zero (or could not run)."""

    def __init__(self, message: str, stderr_tail: str = "") -> None:
        super().__init__(f"{message}\n{stderr_tail}".rstrip())
        self.stderr_tail = stderr_tail


@dataclass(frozen=True)
class AudioInfo:
    duration: float
    codec: str
    sample_rate: int
    channels: int = 0


@dataclass(frozen=True)
class LoudnessReport:
    input_i: float
    output_i: float
    output_tp: float
    duration: float


def _resolve(binary: str) -> str:
    found = shutil.which(binary)
    if found:
        return found
    local = os.environ.get("LOCALAPPDATA")
    if local:
        link = Path(local) / "Microsoft" / "WinGet" / "Links"
        found = shutil.which(binary, path=str(link))
        if found:
            return found
    raise FFmpegError(f"{binary} not found on PATH")


def _ffmpeg_cmd(args: Sequence[str], binary: str = "ffmpeg", *, stdin: bool = False) -> list[str]:
    exe = _resolve(binary)
    if binary == "ffmpeg":
        prefix = ["-hide_banner"] if stdin else ["-hide_banner", "-nostdin"]
    else:
        prefix = []
    return [exe, *prefix, *args]


def _stderr_tail(stderr: str) -> str:
    return "\n".join(stderr.strip().splitlines()[-STDERR_TAIL_LINES:])


def run_ffmpeg(
    args: Sequence[str],
    *,
    binary: str = "ffmpeg",
    cwd: Path | None = None,
    timeout: float = TIMEOUT_SECONDS,
) -> str:
    """Run ffmpeg/ffprobe with an argv list and return stderr (stdout for ffprobe)."""
    cmd = _ffmpeg_cmd(args, binary)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            cwd=cwd,
        )
    except subprocess.TimeoutExpired as exc:
        raise FFmpegError(f"{binary} timed out after {timeout}s") from exc
    if proc.returncode != 0:
        raise FFmpegError(f"{binary} failed (exit {proc.returncode})", _stderr_tail(proc.stderr))
    return proc.stdout if binary == "ffprobe" else proc.stderr


def stream_ffmpeg(
    args: Sequence[str],
    chunks: Iterable[bytes | bytearray | memoryview],
    *,
    cwd: Path | None = None,
    timeout: float = TIMEOUT_SECONDS,
) -> str:
    """Run ffmpeg feeding ``chunks`` to stdin without deadlocking, returning the stderr tail."""
    cmd = _ffmpeg_cmd(args, "ffmpeg", stdin=True)
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        cwd=cwd,
    )
    assert proc.stdin is not None and proc.stderr is not None
    stderr_lines: deque[str] = deque(maxlen=STDERR_TAIL_LINES)
    timed_out = threading.Event()

    def _drain_stderr() -> None:
        assert proc.stderr is not None
        try:
            with io.TextIOWrapper(proc.stderr, encoding="utf-8", errors="replace") as err:
                for line in err:
                    stderr_lines.append(line.rstrip("\r\n"))
        except (OSError, ValueError):
            pass

    def _kill() -> None:
        try:
            proc.kill()
        except OSError:
            pass

    def _on_timeout() -> None:
        timed_out.set()
        _kill()

    reader = threading.Thread(target=_drain_stderr, daemon=True)
    reader.start()
    timer = threading.Timer(max(0.0, float(timeout)), _on_timeout)
    timer.daemon = True
    timer.start()

    try:
        try:
            for chunk in chunks:
                if timed_out.is_set():
                    break
                try:
                    proc.stdin.write(chunk)
                except (BrokenPipeError, OSError):
                    break
            else:
                try:
                    proc.stdin.flush()
                except (BrokenPipeError, OSError):
                    pass
        except BaseException:
            _kill()
            raise
        finally:
            close_chunks = getattr(chunks, "close", None)
            if callable(close_chunks):
                close_chunks()
            try:
                proc.stdin.close()
            except (BrokenPipeError, OSError):
                pass

        proc.wait()
    except BaseException:
        _kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        raise
    finally:
        timer.cancel()
        if proc.poll() is None:
            _kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        reader.join(timeout=5)

    tail = "\n".join(stderr_lines).strip()
    if timed_out.is_set():
        raise FFmpegError(f"ffmpeg timed out after {timeout}s", tail)
    if proc.returncode != 0:
        raise FFmpegError(f"ffmpeg failed (exit {proc.returncode})", tail)
    return tail


def _decoded_duration(path: Path) -> float:
    """Duration by decoding to null: MediaRecorder webm has no duration header."""
    err = run_ffmpeg(["-i", str(path), "-vn", "-f", "null", "-"])
    times = re.findall(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if not times:
        raise ValueError("no duration")
    h, m, s = times[-1]
    return int(h) * 3600 + int(m) * 60 + float(s)


def probe(path: Path) -> AudioInfo:
    """Return audio stream info; raise :class:`VoiceInputError` if it is not decodable audio."""
    try:
        out = run_ffmpeg(
            ["-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
            binary="ffprobe",
        )
        data = json.loads(out)
        stream = next(s for s in data.get("streams", []) if s.get("codec_type") == "audio")
    except (FFmpegError, ValueError, StopIteration) as exc:
        raise VoiceInputError("No se pudo leer el audio · Could not read the audio") from exc
    raw = data.get("format", {}).get("duration") or stream.get("duration")
    try:
        duration = float(raw) if raw not in (None, "N/A") else _decoded_duration(path)
    except (ValueError, FFmpegError) as exc:
        raise VoiceInputError("No se pudo leer el audio · Could not read the audio") from exc
    return AudioInfo(
        duration=duration,
        codec=str(stream.get("codec_name", "")),
        sample_rate=int(stream.get("sample_rate", 0)),
        channels=int(stream.get("channels", 0)),
    )


def _loudnorm_json(stderr: str) -> dict[str, str]:
    blocks = re.findall(r"\{[^{}]*\}", stderr, flags=re.DOTALL)
    if not blocks:
        raise FFmpegError("loudnorm produced no measurement", stderr[-500:])
    return json.loads(blocks[-1])


def _analyze(path: Path, chain: str | None = None) -> dict[str, str]:
    filt = f"{chain}," if chain else ""
    err = run_ffmpeg(
        ["-i", str(path), "-vn", "-af", f"{filt}{_LOUDNORM}:print_format=json", "-f", "null", "-"]
    )
    return _loudnorm_json(err)


def measure_loudness(path: Path) -> float:
    """Integrated loudness (LUFS) of ``path``."""
    return float(_analyze(path)["input_i"])


def _validate(src: Path) -> AudioInfo:
    if src.stat().st_size > MAX_BYTES:
        raise VoiceInputError("Archivo demasiado grande (máximo 50 MB) · File too large")
    info = probe(src)
    if info.duration < MIN_SECONDS:
        raise VoiceInputError(
            f"Audio demasiado corto ({info.duration:.1f} s; mínimo 5 s) · Audio too short"
        )
    if info.duration > MAX_SECONDS:
        raise VoiceInputError(
            f"Audio demasiado largo ({info.duration:.1f} s; máximo 180 s) · Audio too long"
        )
    return info


def clean_voice(src: Path, dst: Path) -> LoudnessReport:
    """Validate ``src`` and write a cleaned 48 kHz mono WAV to ``dst``."""
    _validate(src)
    measured = _analyze(src, _BASE_CHAIN)
    # loudnorm silently drops linear mode when measured_LRA is exactly 0 (steady tones).
    lra = max(float(measured["input_lra"]), 0.1)
    pass2 = (
        f"{_BASE_CHAIN},{_LOUDNORM}"
        f":measured_I={measured['input_i']}:measured_TP={measured['input_tp']}"
        f":measured_LRA={lra:.2f}:measured_thresh={measured['input_thresh']}"
        f":offset={measured['target_offset']}:linear=true:print_format=summary"
    )
    dst.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(["-y", "-i", str(src), "-vn", "-af", pass2, "-ar", "48000", "-ac", "1", str(dst)])
    final = _analyze(dst)
    return LoudnessReport(
        input_i=float(measured["input_i"]),
        output_i=float(final["input_i"]),
        output_tp=float(final["input_tp"]),
        duration=probe(dst).duration,
    )
