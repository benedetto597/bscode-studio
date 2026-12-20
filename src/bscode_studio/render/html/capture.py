"""Capture an HTML scene document frame-by-frame via headless Chromium CDP into an MP4."""

from __future__ import annotations

import base64
import logging
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from bscode_studio.voice.clean import _resolve as resolve_binary

log = logging.getLogger(__name__)

DESIGN_WIDTH = 540
DESIGN_HEIGHT = 960


def _check_deadline(deadline: float, timeout: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError(f"capture timed out after {timeout}s")
    return remaining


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
) -> Path:
    """Render ``html`` to ``out`` at ``width x height @ fps`` for exactly ``frames`` frames."""
    if width <= 0 or height <= 0 or width * DESIGN_HEIGHT != height * DESIGN_WIDTH:
        raise ValueError(
            f"dimensions {width}x{height} must keep the {DESIGN_WIDTH}:{DESIGN_HEIGHT} aspect ratio"
        )
    if fps <= 0:
        raise ValueError(f"fps must be positive, got {fps}")
    if frames <= 0:
        raise ValueError(f"frames must be positive, got {frames}")

    from playwright.sync_api import Route, sync_playwright
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

    out = Path(out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.stem + ".part.mp4")
    assets = Path(assets)
    scale = width / DESIGN_WIDTH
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
            tmp_path = Path(tmp)
            index_file = tmp_path / "index.html"
            index_file.write_text(html, encoding="utf-8")
            fonts_src = assets / "fonts"
            if fonts_src.is_dir():
                shutil.copytree(fonts_src, tmp_path / "fonts")
            logo_src = assets / "logo.png"
            if logo_src.is_file():
                shutil.copy2(logo_src, tmp_path / "logo.png")

            _check_deadline(deadline, timeout)
            with sync_playwright() as pw:
                browser = pw.chromium.launch(
                    headless=True,
                    args=[
                        "--run-all-compositor-stages-before-draw",
                        "--disable-new-content-rendering-timeout",
                        "--disable-gpu",
                        "--disable-gpu-compositing",
                        "--num-raster-threads=1",
                        "--disable-partial-raster",
                    ],
                )
                try:
                    context = browser.new_context(
                        viewport={"width": DESIGN_WIDTH, "height": DESIGN_HEIGHT},
                        device_scale_factor=scale,
                    )

                    def _route(route: Route) -> None:
                        url = route.request.url
                        if url.startswith("file:"):
                            route.continue_()
                        else:
                            log.warning("blocked request: %s", url)
                            route.abort()

                    context.route("**/*", _route)
                    page = context.new_page()
                    rem_ms = max(100, int(_check_deadline(deadline, timeout) * 1000))
                    try:
                        page.goto(index_file.as_uri(), wait_until="load", timeout=rem_ms)
                        page.set_default_timeout(
                            max(100, int(_check_deadline(deadline, timeout) * 1000))
                        )
                        page.evaluate("() => window.__ready")
                    except PlaywrightTimeoutError as exc:
                        raise TimeoutError(f"capture timed out after {timeout}s") from exc

                    cdp = context.new_cdp_session(page)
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
                        page.evaluate(
                            "async (t) => { window.__seek(t); "
                            "await new Promise(r => requestAnimationFrame("
                            "() => requestAnimationFrame(r))); }",
                            i / fps,
                        )
                        data = cdp.send("Page.captureScreenshot", shot)["data"]
                        ff.stdin.write(base64.b64decode(data))
                        if on_frame is not None:
                            on_frame(i, frames)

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
        os.replace(part, out)
        return out
    except BaseException:
        _stop_ffmpeg(ff)
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        raise
