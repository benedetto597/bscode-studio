"""Final compose: mux the silent Manim video with the cleaned voice and burn ASS captions."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from bscode_studio.brand import DEFAULT_BRAND_DIR
from bscode_studio.voice.clean import probe, run_ffmpeg

_FONT_SUFFIXES = {".ttf", ".otf"}


def compose_final(
    video: Path,
    voice: Path,
    ass: Path,
    out: Path,
    music: Path | None = None,
    *,
    fonts_dir: Path | None = None,
) -> Path:
    """Burn ``ass`` into ``video`` and mux ``voice`` (plus optional ``music`` at -20 dB).

    The output lasts as long as the voice: a shorter video holds its last frame, a longer one
    is cut. ffmpeg runs with ``cwd=out.parent`` and the ASS file and a flat copy of the fonts
    live in a scratch dir below it, so the ``ass`` filter only ever sees relative paths
    (no Windows drive colons) and libass finds the brand fonts even if they are not installed.
    """
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    duration = probe(Path(voice)).duration
    src_fonts = Path(fonts_dir) if fonts_dir is not None else DEFAULT_BRAND_DIR / "fonts"

    work = Path(tempfile.mkdtemp(prefix=".compose-", dir=out.parent))
    try:
        (work / "fonts").mkdir()
        for font in sorted(src_fonts.rglob("*")):
            if font.suffix.lower() in _FONT_SUFFIXES and font.is_file():
                shutil.copy2(font, work / "fonts" / font.name)
        shutil.copy2(ass, work / "captions.ass")

        graph = (
            f"[0:v]fps=30,tpad=stop_mode=clone:stop_duration={duration + 1:.3f},"
            f"ass=filename={work.name}/captions.ass:fontsdir={work.name}/fonts,"
            "format=yuv420p[v];"
        )
        inputs = ["-i", str(Path(video).resolve()), "-i", str(Path(voice).resolve())]
        if music is not None:
            inputs += ["-stream_loop", "-1", "-i", str(Path(music).resolve())]
            graph += (
                "[1:a]aresample=48000[voice];[2:a]aresample=48000,volume=-20dB[bed];"
                "[voice][bed]amix=inputs=2:duration=first:normalize=0[a]"
            )
        else:
            graph += "[1:a]aresample=48000[a]"

        run_ffmpeg(
            [
                "-y",
                *inputs,
                "-filter_complex",
                graph,
                "-map",
                "[v]",
                "-map",
                "[a]",
                "-t",
                f"{duration:.3f}",
                "-r",
                "30",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-preset",
                "medium",
                "-crf",
                "20",
                "-c:a",
                "aac",
                "-ar",
                "48000",
                "-b:a",
                "192k",
                "-movflags",
                "+faststart",
                out.name,
            ],
            cwd=out.parent,
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return out


def grab_frame(video: Path, t: float, out: Path) -> Path:
    """Extract one PNG frame at ``t`` seconds."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(["-y", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1", str(out)])
    return out
