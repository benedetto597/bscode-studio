"""Generate a reproducible mobile demo GIF of the BSCode Studio panel.

Runs completely offline in an isolated temporary data directory with fictional
ideas and the built-in ``fake`` author (no ``.env``, no secrets, no external
APIs, no OAuth). Produces ``docs/media/demo.gif`` and a review contact sheet at
``.demo-tmp/contact.png``.

Usage:
    .venv/Scripts/python scripts/make_demo_gif.py
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_GIF = REPO_ROOT / "docs" / "media" / "demo.gif"
CONTACT_SHEET = REPO_ROOT / ".demo-tmp" / "contact.png"

VIEWPORT = {"width": 390, "height": 844}
GIF_WIDTH = 390
FPS = 4

# Minimal OS environment variables needed for Python, Manim, ffmpeg, and Chromium.
_OS_ENV_ALLOWLIST = (
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "TEMP",
    "TMP",
    "HOME",
    "USERPROFILE",
    "LOCALAPPDATA",
    "APPDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "COMMONPROGRAMFILES",
    "NUMBER_OF_PROCESSORS",
    "OS",
)

SEED_IDEAS: tuple[tuple[str, str], ...] = (
    ("Two pointers: encuentra pares en una sola pasada", "python,algorithms,arrays"),
    ("SQL window functions in 60 seconds", "sql,analytics,database"),
    ("Python generators explained", "python,generators,iterators"),
)


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _bscode_cmd() -> list[str]:
    scripts_dir = Path(sys.executable).parent
    for name in ("bscode-studio.exe", "bscode-studio"):
        candidate = scripts_dir / name
        if candidate.is_file():
            return [str(candidate)]
    found = shutil.which("bscode-studio")
    if found:
        return [found]
    return [sys.executable, "-c", "from bscode_studio.cli import app; app()"]


def _build_child_env(data_dir: Path, port: int, browsers_dir: Path) -> dict[str, str]:
    """Construct a clean child environment without inheriting any user secrets."""
    upper = {k.upper(): v for k, v in os.environ.items()}
    env = {k: upper[k] for k in _OS_ENV_ALLOWLIST if k in upper}
    local = upper.get("LOCALAPPDATA")
    if local:
        winget_links = Path(local) / "Microsoft" / "WinGet" / "Links"
        if winget_links.is_dir():
            env["PATH"] = os.pathsep.join([str(winget_links), env.get("PATH", "")]).rstrip(
                os.pathsep
            )
    env.update(
        {
            "BSCODE_DATA_DIR": str(data_dir),
            "BIND_HOST": "127.0.0.1",
            "PORT": str(port),
            "ENABLE_YOUTUBE": "false",
            "ENABLE_INSTAGRAM": "false",
            "ENABLE_FACEBOOK": "false",
            "AUTHOR_ORDER": '["fake"]',
            "DRAFTS_PER_BATCH": "1",
            "PLAYWRIGHT_BROWSERS_PATH": str(browsers_dir),
            "PYTHONIOENCODING": "utf-8",
        }
    )
    return env


def _ensure_chromium(browsers_dir: Path, env: dict[str, str]) -> None:
    """Install Playwright Chromium into a temp-dir cache if missing."""
    browsers_dir.mkdir(parents=True, exist_ok=True)
    has_chromium = any(browsers_dir.glob("chromium*"))
    if has_chromium:
        return
    print(f"Installing Playwright Chromium into {browsers_dir} ...", flush=True)
    subprocess.run(
        [sys.executable, "-m", "playwright", "install", "chromium"],
        env=env,
        check=True,
    )


def _run_cli(
    args: list[str], *, cwd: Path, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    cmd = [*_bscode_cmd(), *args]
    return subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _seed_data(data_dir: Path, env: dict[str, str]) -> str | None:
    """Seed fictional manual ideas and try to render one offline preview draft."""
    for title, keywords in SEED_IDEAS:
        res = _run_cli(
            [
                "idea",
                "add",
                "--title",
                title,
                "--keywords",
                keywords,
                "--line",
                "educacion",
                "--lang",
                "es",
            ],
            cwd=data_dir,
            env=env,
        )
        if res.returncode != 0:
            raise RuntimeError(f"idea add failed: {res.stderr or res.stdout}")
    print(f"Seeded {len(SEED_IDEAS)} fictional ideas.", flush=True)

    # Create one offline draft with FakeAuthor + Manim preview (no LLM, no network).
    res = _run_cli(["batch"], cwd=data_dir, env=env)
    if res.returncode != 0:
        print(
            f"Offline batch skipped ({res.returncode}): {(res.stderr or res.stdout).strip()}",
            flush=True,
        )
        return None

    lines = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    draft_id = lines[-1] if lines and lines[-1] != "no drafts created" else None
    if not draft_id:
        return None

    preview_path = data_dir / "media" / draft_id / "preview.mp4"
    if not preview_path.is_file():
        render_res = _run_cli(
            ["draft", "render", draft_id, "--preset", "preview"],
            cwd=data_dir,
            env=env,
        )
        if render_res.returncode != 0:
            print(
                f"Offline draft render skipped: {(render_res.stderr or render_res.stdout).strip()}",
                flush=True,
            )
    print(f"Created offline draft {draft_id} (preview={preview_path.is_file()}).", flush=True)
    return draft_id


def _wait_for_server(
    url: str, proc: subprocess.Popen[str], log_path: Path, timeout: float = 25.0
) -> None:
    deadline = time.monotonic() + timeout
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            out = (
                log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
            )
            raise RuntimeError(f"Server exited early ({proc.returncode}): {out[-1000:]}")
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_err = exc
        time.sleep(0.25)
    raise RuntimeError(f"Timed out waiting for panel at {url}: {last_err}")


def _capture_frames(base_url: str, draft_id: str | None, frames_dir: Path) -> list[Path]:
    """Walk the mobile panel in headless Chromium and capture PNG frames."""
    from playwright.sync_api import sync_playwright

    frames: list[Path] = []

    def snap(page, repeat: int = 1) -> None:
        first_path = frames_dir / f"frame_{len(frames):04d}.png"
        page.screenshot(path=str(first_path))
        frames.append(first_path)
        for _ in range(repeat - 1):
            dup_path = frames_dir / f"frame_{len(frames):04d}.png"
            shutil.copyfile(first_path, dup_path)
            frames.append(dup_path)

    def smooth_scroll(page, target_y: int, steps: int = 4) -> None:
        start_y = int(page.evaluate("() => window.scrollY"))
        for i in range(1, steps + 1):
            y = start_y + (target_y - start_y) * i // steps
            page.evaluate("(pos) => window.scrollTo(0, pos)", y)
            page.wait_for_timeout(80)
            snap(page)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(
            viewport=VIEWPORT,
            device_scale_factor=1,
            color_scheme="dark",
            locale="es-ES",
        )
        page = context.new_page()
        try:
            # 1. Today page: drafts list + idea queue
            page.goto(base_url, wait_until="networkidle")
            page.evaluate("() => document.fonts.ready")
            page.wait_for_timeout(150)
            snap(page, repeat=5)  # 1.25 s on Today

            # 2. Add a fictional manual idea from the phone panel
            summary = page.locator("details.idea-add summary").first
            summary.click()
            page.wait_for_timeout(150)
            snap(page, repeat=2)

            page.locator("details.idea-add input[name='title']").first.fill(
                "Docker multi-stage builds"
            )
            snap(page)
            page.locator("details.idea-add input[name='keywords']").first.fill(
                "docker, containers, devops"
            )
            snap(page, repeat=2)

            with page.expect_navigation(wait_until="networkidle"):
                page.locator("details.idea-add button[type='submit']").first.click()
            page.wait_for_timeout(150)
            snap(page, repeat=5)  # 1.25 s showing "Idea guardada para el próximo lote."

            if draft_id:
                # 3. Open the draft item
                with page.expect_navigation(wait_until="networkidle"):
                    page.locator("a.draft-row").first.click()
                page.evaluate("() => document.fonts.ready")
                page.wait_for_timeout(200)

                # Step through key frames of the rendered Manim preview video
                video = page.locator(".player video")
                if video.count() > 0:
                    page.wait_for_function(
                        "() => { const v = document.querySelector('.player video');"
                        " return v && v.readyState >= 1; }",
                        timeout=10_000,
                    )
                    duration = float(
                        page.evaluate("() => document.querySelector('.player video').duration || 0")
                    )
                    if duration > 2.0:
                        seek_times = [
                            min(t, max(duration - 0.5, 0.5))
                            for t in (1.5, 2.5, 6.0, 10.5, 16.0, 19.5, 25.0, 29.0, 33.5)
                        ]
                        for ts in seek_times:
                            page.evaluate(
                                """(t) => new Promise((resolve) => {
                                    const v = document.querySelector('.player video');
                                    const done = () => {
                                        v.removeEventListener('seeked', done);
                                        resolve();
                                    };
                                    v.addEventListener('seeked', done, { once: true });
                                    v.currentTime = t;
                                    setTimeout(done, 800);
                                })""",
                                ts,
                            )
                            page.wait_for_timeout(100)
                            snap(page)
                        snap(page, repeat=2)
                    else:
                        snap(page, repeat=6)
                else:
                    snap(page, repeat=6)

                # 4. Scroll to teleprompter & start scrolling script
                voice_y = int(
                    page.evaluate(
                        "() => Math.max(0, document.getElementById('voice').offsetTop - 16)"
                    )
                )
                smooth_scroll(page, voice_y, steps=3)
                snap(page, repeat=2)

                tp = page.locator("#teleprompter")
                if tp.count() > 0:
                    tp.click()
                    for _ in range(5):
                        page.wait_for_timeout(350)
                        snap(page)
                    tp.click()  # pause

                # 5. Scroll to Beats ("Tramos")
                beats_y = int(
                    page.evaluate(
                        "() => Math.max(0, document.getElementById('beats').offsetTop - 16)"
                    )
                )
                smooth_scroll(page, beats_y, steps=3)
                snap(page, repeat=4)

                # 6. Scroll to Platforms ("Plataformas") and switch tabs
                platforms_y = int(
                    page.evaluate(
                        "() => Math.max(0, document.querySelector('.platforms').offsetTop - 16)"
                    )
                )
                smooth_scroll(page, platforms_y, steps=3)
                snap(page, repeat=4)  # YouTube bilingual texts + counters

                page.locator("#tab-instagram").click()
                page.wait_for_timeout(150)
                snap(page, repeat=4)  # Instagram bilingual texts + counter

                # Show final rendered caption preview
                ig_details = page.locator("#pf-instagram details.final summary")
                if ig_details.count() > 0:
                    ig_details.click()
                    page.wait_for_timeout(150)
                    snap(page, repeat=3)
            else:
                # Fallback if no draft could be rendered offline: visit Publications tab too
                page.locator("nav.tabbar a[href='/publications']").click()
                page.wait_for_load_state("networkidle")
                snap(page, repeat=8)
                page.locator("nav.tabbar a[href='/']").click()
                page.wait_for_load_state("networkidle")
                snap(page, repeat=8)
        finally:
            context.close()
            browser.close()

    return frames


def _encode_gif(frames_dir: Path, out_gif: Path, env: dict[str, str]) -> None:
    """Encode PNG frame sequence to optimized GIF with ffmpeg palettegen/paletteuse."""
    out_gif.parent.mkdir(parents=True, exist_ok=True)
    palette_path = frames_dir / "palette.png"
    pattern = str(frames_dir / "frame_%04d.png")
    vf_scale = f"fps={FPS},scale={GIF_WIDTH}:-1:flags=lanczos"

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-framerate",
            str(FPS),
            "-i",
            pattern,
            "-vf",
            f"{vf_scale},palettegen=max_colors=128:stats_mode=diff",
            str(palette_path),
        ],
        env=env,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-framerate",
            str(FPS),
            "-i",
            pattern,
            "-i",
            str(palette_path),
            "-lavfi",
            f"{vf_scale} [x]; [x][1:v] paletteuse=dither=sierra2_4a:diff_mode=rectangle",
            "-loop",
            "0",
            str(out_gif),
        ],
        env=env,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )


def _write_contact_sheet(gif_path: Path, out_path: Path, count: int = 8) -> None:
    """Write a 4x2 contact sheet of evenly spaced GIF frames for visual review."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(gif_path) as im:
        n_frames = getattr(im, "n_frames", 1)
        if n_frames <= count:
            indices = list(range(n_frames))
        else:
            indices = [round(i * (n_frames - 1) / (count - 1)) for i in range(count)]

        tiles: list[tuple[int, Image.Image]] = []
        elapsed_ms = 0
        timestamps: dict[int, float] = {}
        for idx in range(n_frames):
            im.seek(idx)
            timestamps[idx] = elapsed_ms / 1000.0
            elapsed_ms += int(im.info.get("duration", 0))
        for idx in indices:
            im.seek(idx)
            tiles.append((idx, im.convert("RGB")))

    cols = 4
    rows = (len(tiles) + cols - 1) // cols
    tw, th = tiles[0][1].size
    pad = 16
    header = 28
    sheet = Image.new(
        "RGB",
        (cols * tw + (cols + 1) * pad, rows * (th + header) + (rows + 1) * pad),
        (22, 27, 34),
    )
    draw = ImageDraw.Draw(sheet)
    for pos, (idx, tile) in enumerate(tiles):
        r, c = divmod(pos, cols)
        x = pad + c * (tw + pad)
        y = pad + r * (th + header + pad)
        label = f"Frame {idx + 1}/{n_frames} ({timestamps[idx]:.1f}s)"
        draw.text((x, y + 6), label, fill=(230, 237, 243))
        sheet.paste(tile, (x, y + header))
    sheet.save(out_path)


def _report_gif_stats(gif_path: Path) -> None:
    with Image.open(gif_path) as im:
        n_frames = getattr(im, "n_frames", 1)
        duration_ms = 0
        for i in range(n_frames):
            im.seek(i)
            duration_ms += int(im.info.get("duration", 0))
        size_kb = gif_path.stat().st_size / 1024
        print(
            f"Generated {gif_path.relative_to(REPO_ROOT)}: "
            f"{im.format} {im.size[0]}x{im.size[1]}, {n_frames} frames, "
            f"{duration_ms / 1000:.2f}s, {size_kb:.1f} KB",
            flush=True,
        )


def main() -> int:
    browsers_dir = Path(tempfile.gettempdir()) / "bscode-studio-playwright-browsers"
    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"

    tmp_dir = Path(tempfile.mkdtemp(prefix="bscode-demo-"))
    server_proc: subprocess.Popen[str] | None = None
    try:
        data_dir = tmp_dir / "data"
        frames_dir = tmp_dir / "frames"
        data_dir.mkdir(parents=True, exist_ok=True)
        frames_dir.mkdir(parents=True, exist_ok=True)

        env = _build_child_env(data_dir, port, browsers_dir)
        _ensure_chromium(browsers_dir, env)
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_dir)

        draft_id = _seed_data(data_dir, env)

        serve_cmd = [*_bscode_cmd(), "serve", "--host", "127.0.0.1", "--port", str(port)]
        server_log = tmp_dir / "server.log"
        with server_log.open("w", encoding="utf-8") as log_fh:
            server_proc = subprocess.Popen(
                serve_cmd,
                cwd=data_dir,
                env=env,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            try:
                _wait_for_server(f"{base_url}/", server_proc, server_log)
                print(f"Panel listening at {base_url}", flush=True)

                frames = _capture_frames(base_url, draft_id, frames_dir)
                print(f"Captured {len(frames)} PNG frames.", flush=True)
            finally:
                if server_proc.poll() is None:
                    server_proc.terminate()
                    try:
                        server_proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        server_proc.kill()
                        server_proc.wait(timeout=5)
                server_proc = None

        _encode_gif(frames_dir, OUT_GIF, env)
        _write_contact_sheet(OUT_GIF, CONTACT_SHEET)
        _report_gif_stats(OUT_GIF)
        print(f"Wrote contact sheet: {CONTACT_SHEET.relative_to(REPO_ROOT)}", flush=True)
        return 0
    finally:
        if server_proc is not None and server_proc.poll() is None:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server_proc.kill()
                server_proc.wait(timeout=5)
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
