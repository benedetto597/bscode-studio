"""Lyrics-as-code video: an editor/console window that types each code line when its lyric is sung.

Rendered by the HTML scene engine (Playwright CDP -> ffmpeg) with a silent stereo AAC track
on purpose (the song is added in each app from its licensed library). The video renders in the
engine's subprocess worker (``render.html.lyrics_worker``), so a hung Chromium can be killed."""

from __future__ import annotations

import subprocess
import tempfile
from dataclasses import asdict
from pathlib import Path

from bscode_studio.brand import load_brand
from bscode_studio.files import put_in_place
from bscode_studio.lyrics.code import LyricsCode, Style
from bscode_studio.lyrics.fragment import TAIL_SECONDS, Fragment
from bscode_studio.render.engine import effective_browsers_path, run_worker
from bscode_studio.render.html.capture import capture, print_progress, still
from bscode_studio.thumbnail.render import apply_browsers_path
from bscode_studio.voice.clean import _resolve as resolve_binary

W, H, FPS = 1080, 1920, 30
CHAR_SECONDS = 0.055
WORKER = "bscode_studio.render.html.lyrics_worker"
RENDER_TIMEOUT = 600  # seconds for the whole worker run

HOOK = {
    "es": {
        "sql": "pero la letra es SQL",
        "python": "pero la letra es Python",
        "javascript": "pero la letra es código",
    },
    "en": {
        "sql": "but the lyrics are SQL",
        "python": "but the lyrics are Python",
        "javascript": "but the lyrics are code",
    },
}


def type_schedule(code: LyricsCode, fragment: Fragment) -> list[tuple[float, float]]:
    """(start, end) typing window per code line; lines of one lyric split its slot."""
    lyric_t = [ln.t for ln in fragment.lines]
    out: list[tuple[float, float]] = []
    by_lyric: dict[int, list[int]] = {}
    for idx, line in enumerate(code.lines):
        by_lyric.setdefault(line.lyric, []).append(idx)
    windows: dict[int, tuple[float, float]] = {}
    for lyric, idxs in by_lyric.items():
        start = lyric_t[lyric]
        # The last lyric is sung until the tail starts; the tail shows the status chip.
        sung_end = max(fragment.duration - TAIL_SECONDS, start + 0.4)
        nxt = lyric_t[lyric + 1] if lyric + 1 < len(lyric_t) else sung_end
        slot = max(nxt - start, 0.4) / len(idxs)
        for k, idx in enumerate(idxs):
            s = start + k * slot
            chars = max(len(code.lines[idx].code), 1)
            windows[idx] = (s, s + min(slot * 0.85, chars * CHAR_SECONDS))
    for idx in range(len(code.lines)):
        out.append(windows[idx])
    return out


def _build_html(
    code: LyricsCode,
    fragment: Fragment,
    style: Style,
    *,
    artist: str,
    title: str,
    language: str,
    handle: str,
    brand_dir: Path,
    fps: int,
) -> str:
    from bscode_studio.render.html.lyrics_doc import build_lyrics_document

    brand = load_brand(Path(brand_dir) / "brand.toml")
    return build_lyrics_document(
        code,
        fragment,
        style,
        artist=artist,
        title=title,
        language=language,
        handle=handle,
        brand=brand,
        fps=fps,
    )


def _mux_silent_audio(video_in: Path, out: Path) -> Path:
    """Mux a silent stereo AAC track into ``video_in``, writing atomically via a .part.mp4 file."""
    out = Path(out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.stem + ".part.mp4")
    ffmpeg_exe = resolve_binary("ffmpeg")
    cmd = [
        ffmpeg_exe,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(video_in),
        "-f",
        "lavfi",
        "-i",
        "anullsrc=channel_layout=stereo:sample_rate=44100",
        "-shortest",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        "64k",
        "-movflags",
        "+faststart",
        str(part),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            raise RuntimeError(f"ffmpeg failed: {res.stderr.strip()[-400:]}")
        put_in_place(part, out)
        return out
    except BaseException:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def render_lyrics_video(
    code: LyricsCode,
    fragment: Fragment,
    style: Style,
    out: Path,
    *,
    artist: str,
    title: str,
    language: str,
    handle: str,
    brand_dir: Path,
    fps: int = FPS,
    poster: Path | None = None,
    browsers_path: Path | None = None,
    timeout: float = RENDER_TIMEOUT,
) -> Path:
    """Render the lyrics video (and optional final-state PNG ``poster``) in a subprocess.

    Raises ``RenderError`` if the worker fails, or is still running after ``timeout`` seconds
    and gets killed with its Chromium and ffmpeg."""
    poster = Path(poster).resolve() if poster is not None else None
    job = {
        "code": code.model_dump(mode="json"),
        "fragment": asdict(fragment),
        "style": style,
        "out": str(Path(out).resolve()),
        "artist": artist,
        "title": title,
        "language": language,
        "handle": handle,
        "brand_dir": str(Path(brand_dir).resolve()),
        "fps": fps,
        "poster": str(poster) if poster is not None else None,
        "browsers_path": effective_browsers_path(browsers_path),
        "timeout": timeout,
    }
    partials = [poster.with_name(poster.stem + ".part.png")] if poster is not None else []
    return run_worker(WORKER, job, out, timeout=timeout, partials=partials)


def capture_lyrics_video(
    code: LyricsCode,
    fragment: Fragment,
    style: Style,
    out: Path,
    *,
    artist: str,
    title: str,
    language: str,
    handle: str,
    brand_dir: Path,
    fps: int,
    poster: Path | None,
    timeout: float,
) -> Path:
    """The render itself, in the current process: only the worker calls it."""
    brand_dir = Path(brand_dir)
    html = _build_html(
        code,
        fragment,
        style,
        artist=artist,
        title=title,
        language=language,
        handle=handle,
        brand_dir=brand_dir,
        fps=fps,
    )
    frames = max(int(round(fragment.duration * fps)), fps)
    with tempfile.TemporaryDirectory(prefix="lyrics-video-") as tmp:
        raw_video = Path(tmp) / "video.mp4"
        capture(
            html,
            brand_dir,
            raw_video,
            width=W,
            height=H,
            fps=fps,
            frames=frames,
            timeout=timeout,
            on_frame=print_progress,
            poster=poster,
        )
        return _mux_silent_audio(raw_video, Path(out))


def render_lyrics_frame(
    code: LyricsCode,
    fragment: Fragment,
    style: Style,
    out: Path,
    *,
    artist: str,
    title: str,
    language: str,
    handle: str,
    brand_dir: Path,
    browsers_path: Path | None = None,
) -> Path:
    """Render the fully typed final frame (with status chip) as a 1080x1920 PNG."""
    apply_browsers_path(browsers_path)
    brand_dir = Path(brand_dir)
    html = _build_html(
        code,
        fragment,
        style,
        artist=artist,
        title=title,
        language=language,
        handle=handle,
        brand_dir=brand_dir,
        fps=FPS,
    )
    frames = max(int(round(fragment.duration * FPS)), FPS)
    last_t = (frames - 1) / FPS
    return still(html, brand_dir, Path(out), width=W, height=H, t=last_t, timeout=120)
