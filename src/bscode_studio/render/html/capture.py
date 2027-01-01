"""Capture an HTML scene document frame-by-frame via headless Chromium CDP into an MP4."""

from __future__ import annotations

import base64
import logging
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from bscode_studio.files import put_in_place
from bscode_studio.render.html.world_view import stage_world
from bscode_studio.voice.clean import _resolve as resolve_binary

log = logging.getLogger(__name__)

DESIGN_WIDTH = 540
DESIGN_HEIGHT = 960

_CHROMIUM_ARGS = [
    "--run-all-compositor-stages-before-draw",
    "--disable-new-content-rendering-timeout",
    "--disable-gpu",
    "--disable-gpu-compositing",
    "--num-raster-threads=1",
    "--disable-partial-raster",
]


# A 3D world needs the graphics card; without one, Chromium draws it on the processor.
_WORLD_ARGS = [
    *(a for a in _CHROMIUM_ARGS if not a.startswith("--disable-gpu")),
    "--enable-gpu",
    "--ignore-gpu-blocklist",
    "--enable-unsafe-swiftshader",
    *(["--use-angle=d3d11"] if os.name == "nt" else []),
]


_FACTS = "() => { const s = window.__flat || window.__world; return s ? s.report() : []; }"


def _launch(pw, world: bool):
    return pw.chromium.launch(headless=True, args=_WORLD_ARGS if world else _CHROMIUM_ARGS)


def _check_deadline(deadline: float, timeout: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError(f"capture timed out after {timeout}s")
    return remaining


def _validate_dimensions(width: int, height: int) -> float:
    if width <= 0 or height <= 0 or width * DESIGN_HEIGHT != height * DESIGN_WIDTH:
        raise ValueError(
            f"dimensions {width}x{height} must keep the {DESIGN_WIDTH}:{DESIGN_HEIGHT} aspect ratio"
        )
    return width / DESIGN_WIDTH


def staged_url(url: str, root: Path) -> bool:
    """Chromium may only read files inside the staged scene folder ``root``: no network,
    no ``data:``, no other local file (a custom fragment must not paint one)."""
    parsed = urlparse(url)
    if parsed.scheme != "file" or parsed.netloc not in ("", "localhost"):
        return False
    try:
        path = Path(url2pathname(unquote(parsed.path))).resolve()
    except (OSError, ValueError):
        return False
    return path.is_relative_to(root.resolve())


def staged_logo(logo: str) -> str:
    """Name of the logo inside the staged folder. It keeps the extension of the configured
    file, because Chromium reads a local SVG as an image only when it is named ``.svg``."""
    return "logo" + Path(logo).suffix.lower()


def stage_logo(assets: Path, logo: str, root: Path) -> None:
    """Copy the configured logo (``brand.logo``, relative to ``assets``) next to the document."""
    src = assets / logo
    if src.is_file():
        shutil.copy2(src, root / staged_logo(logo))


@dataclass(frozen=True)
class Backdrop:
    """A picture behind one scene, or a clip as a folder of frames (0001.jpg, 0002.jpg...)."""

    source: Path
    frames: int = 0  # 0 = still picture
    fps: int = 16
    travel: bool = False  # move the camera toward the subject by code
    sway: bool = False  # a soft sway by code


def staged_backdrop(beat_id: str, backdrop: Backdrop) -> str:
    """URL of a backdrop inside the staged folder; a clip ends in ``/``."""
    return f"bg/{beat_id}/" if backdrop.frames else f"bg/{beat_id}.jpg"


def stage_backdrops(backdrops: Mapping[str, Backdrop], root: Path) -> None:
    for beat_id, backdrop in backdrops.items():
        target = root / staged_backdrop(beat_id, backdrop)
        target.parent.mkdir(exist_ok=True)
        if backdrop.frames and backdrop.source.is_dir():
            shutil.copytree(backdrop.source, target)
        elif not backdrop.frames and backdrop.source.is_file():
            shutil.copy2(backdrop.source, target)


def _stage_document(
    tmp_path: Path,
    html: str,
    assets: Path,
    logo: str | None = None,
    backdrops: Mapping[str, Backdrop] | None = None,
    world: bool = False,
) -> Path:
    index_file = tmp_path / "index.html"
    index_file.write_text(html, encoding="utf-8")
    fonts_src = assets / "fonts"
    if fonts_src.is_dir():
        shutil.copytree(fonts_src, tmp_path / "fonts")
    if logo:
        stage_logo(assets, logo, tmp_path)
    stage_backdrops(backdrops or {}, tmp_path)
    if world:
        stage_world(tmp_path)
    return index_file


def _open_scene(browser, index_file: Path, scale: float, deadline: float, timeout: float):
    from playwright.sync_api import Route
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

    context = browser.new_context(
        viewport={"width": DESIGN_WIDTH, "height": DESIGN_HEIGHT},
        device_scale_factor=scale,
    )

    root = index_file.parent

    def _route(route: Route) -> None:
        url = route.request.url
        if staged_url(url, root):
            route.continue_()
        else:
            log.warning("blocked request: %s", url)
            route.abort()

    context.route("**/*", _route)
    page = context.new_page()
    rem_ms = max(100, int(_check_deadline(deadline, timeout) * 1000))
    try:
        page.goto(index_file.as_uri(), wait_until="load", timeout=rem_ms)
        page.set_default_timeout(max(100, int(_check_deadline(deadline, timeout) * 1000)))
        page.evaluate("() => window.__ready")
    except PlaywrightTimeoutError as exc:
        raise TimeoutError(f"capture timed out after {timeout}s") from exc
    cdp = context.new_cdp_session(page)
    return context, page, cdp


def _seek_and_flush(page, t: float) -> None:
    page.evaluate(
        "async (t) => { window.__seek(t); "
        "await new Promise(r => requestAnimationFrame("
        "() => requestAnimationFrame(r))); }",
        t,
    )


def _stop_ffmpeg(ff: subprocess.Popen[bytes] | None) -> None:
    if ff is None:
        return
    if ff.stdin is not None:
        try:
            ff.stdin.close()
        except OSError:
            pass
    if ff.poll() is None:
        ff.kill()
        try:
            ff.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def print_progress(index: int, total: int) -> None:
    """``on_frame`` of the workers: the log tail of a killed render says how far it got."""
    done = index + 1
    if done % 30 == 0 or done == total:
        print(f"frame {done}/{total}", flush=True)


def stills(
    html: str,
    assets: Path,
    shots: Sequence[tuple[float, Path]],
    *,
    width: int,
    height: int,
    timeout: float = 60.0,
    logo: str | None = None,
    backdrops: Mapping[str, Backdrop] | None = None,
    world: bool = False,
) -> list[dict[str, Any]]:
    """Render the frame at each moment of ``shots`` (seconds, PNG) in one browser session.
    With a 3D world or a mural, returns how each thing is seen in each scene (``report``)."""
    scale = _validate_dimensions(width, height)

    from playwright.sync_api import sync_playwright

    pairs = [(t, Path(out).resolve()) for t, out in shots]
    parts = [out.with_name(out.stem + ".part.png") for _, out in pairs]
    for _, out in pairs:
        out.parent.mkdir(parents=True, exist_ok=True)
    assets = Path(assets)
    deadline = time.monotonic() + float(timeout)

    try:
        with tempfile.TemporaryDirectory(prefix="html-still-") as tmp:
            index_file = _stage_document(Path(tmp), html, assets, logo, backdrops, world)
            _check_deadline(deadline, timeout)
            with sync_playwright() as pw:
                browser = _launch(pw, world)
                try:
                    _, page, _ = _open_scene(browser, index_file, scale, deadline, timeout)
                    for (t, _), part in zip(pairs, parts, strict=True):
                        _check_deadline(deadline, timeout)
                        _seek_and_flush(page, t)
                        page.screenshot(path=str(part), type="png", scale="device")
                    facts = page.evaluate(_FACTS)
                finally:
                    browser.close()
        for (_, out), part in zip(pairs, parts, strict=True):
            put_in_place(part, out)
        return facts
    except BaseException:
        for part in parts:
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
        raise


def still(
    html: str,
    assets: Path,
    out_png: Path,
    *,
    width: int,
    height: int,
    t: float,
    timeout: float = 60.0,
    backdrops: Mapping[str, Backdrop] | None = None,
) -> Path:
    """Render one frame of ``html`` at ``t`` seconds to a ``width x height`` PNG."""
    size = {"width": width, "height": height}
    stills(html, assets, [(t, out_png)], **size, timeout=timeout, backdrops=backdrops)
    return Path(out_png).resolve()


def capture(
    html: str,
    assets: Path,
    out: Path,
    *,
    width: int,
    height: int,
    fps: int,
    frames: int,
    timeout: float,
    on_frame: Callable[[int, int], None] | None = None,
    poster: Path | None = None,
    logo: str | None = None,
    backdrops: Mapping[str, Backdrop] | None = None,
    world: bool = False,
) -> Path:
    """Render ``html`` to ``out`` at ``width x height @ fps`` for exactly ``frames`` frames.

    ``logo`` is the brand's logo file, relative to ``assets``, for documents that show it;
    ``backdrops`` are the pictures and clips behind its scenes, by beat id; ``world``: the
    document draws a 3D world.
    If ``poster`` is given, also writes a PNG of the final frame from the same Chromium session."""
    scale = _validate_dimensions(width, height)
    if fps <= 0:
        raise ValueError(f"fps must be positive, got {fps}")
    if frames <= 0:
        raise ValueError(f"frames must be positive, got {frames}")

    from playwright.sync_api import sync_playwright

    out = Path(out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.stem + ".part.mp4")
    poster_path = Path(poster).resolve() if poster is not None else None
    poster_part: Path | None = None
    if poster_path is not None:
        poster_path.parent.mkdir(parents=True, exist_ok=True)
        poster_part = poster_path.with_name(poster_path.stem + ".part.png")
    assets = Path(assets)
    deadline = time.monotonic() + float(timeout)
    ffmpeg_exe = resolve_binary("ffmpeg")

    ffmpeg_cmd = [
        ffmpeg_exe,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "image2pipe",
        "-framerate",
        str(fps),
        "-c:v",
        "mjpeg",
        "-i",
        "-",
        "-vf",
        f"scale={width}:{height}:in_range=full:out_range=tv,format=yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-color_range",
        "tv",
        "-r",
        str(fps),
        "-movflags",
        "+faststart",
        str(part),
    ]

    ff: subprocess.Popen[bytes] | None = None
    try:
        with tempfile.TemporaryDirectory(prefix="html-scene-") as tmp:
            index_file = _stage_document(Path(tmp), html, assets, logo, backdrops, world)
            _check_deadline(deadline, timeout)
            with sync_playwright() as pw:
                browser = _launch(pw, world)
                try:
                    _, page, cdp = _open_scene(browser, index_file, scale, deadline, timeout)

                    ff = subprocess.Popen(
                        ffmpeg_cmd,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.PIPE,
                    )
                    assert ff.stdin is not None
                    shot = {"format": "jpeg", "quality": 93, "optimizeForSpeed": True}
                    for i in range(frames):
                        _check_deadline(deadline, timeout)
                        _seek_and_flush(page, i / fps)
                        data = cdp.send("Page.captureScreenshot", shot)["data"]
                        ff.stdin.write(base64.b64decode(data))
                        if on_frame is not None:
                            on_frame(i, frames)

                    if poster_part is not None:
                        _check_deadline(deadline, timeout)
                        page.screenshot(path=str(poster_part), type="png", scale="device")

                    ff.stdin.close()
                    ff.stdin = None
                    rem = _check_deadline(deadline, timeout)
                    try:
                        _, err_bytes = ff.communicate(timeout=rem)
                    except subprocess.TimeoutExpired as exc:
                        raise TimeoutError(f"capture timed out after {timeout}s") from exc
                    if ff.returncode != 0:
                        err = err_bytes.decode("utf-8", errors="replace").strip()
                        raise RuntimeError(f"ffmpeg exited with code {ff.returncode}: {err}")
                    ff = None
                finally:
                    browser.close()

        if not part.is_file():
            raise RuntimeError("ffmpeg produced no output file")
        put_in_place(part, out)
        if poster_path is not None and poster_part is not None:
            put_in_place(poster_part, poster_path)
        return out
    except BaseException:
        _stop_ffmpeg(ff)
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        if poster_part is not None:
            try:
                poster_part.unlink(missing_ok=True)
            except OSError:
                pass
        raise
