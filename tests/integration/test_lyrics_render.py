"""Lyrics videos on the HTML engine: real Chromium + ffmpeg (marker ``browser``)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import pytest
from PIL import Image

from bscode_studio.brand import DEFAULT_BRAND_DIR, Brand
from bscode_studio.lyrics.code import CodeLine, LyricsCode
from bscode_studio.lyrics.fragment import pick_fragment
from bscode_studio.lyrics.source import parse_lrc
from bscode_studio.render.engine import RenderError
from bscode_studio.render.lyrics import render_lyrics_frame, render_lyrics_video

pytestmark = pytest.mark.browser

LRC = """\
[00:10.00] uno dos tres
[00:12.50] cuatro cinco
[00:15.00] seis siete
[00:17.00] ocho
[00:19.00] nueve
"""
W, H = 540, 960
SAFE_X1 = 0.9 * W  # right edge clears the TikTok/Reels action column


def _frag():
    return pick_fragment(parse_lrc(LRC), start=10.0, end=19.5)


def _code(n: int, width: int, language: str = "sql") -> LyricsCode:
    lines = []
    for i in range(n):
        body = (
            f"SELECT c{i:02d} FROM t WHERE x = 'y'"
            if language == "sql"
            else f"const v{i:02d} = f('abc', 1);"
        )
        lines.append(CodeLine(lyric=min(i * 4 // n, 3), code=(body + " " * width)[:width].rstrip()))
    name = {"sql": "song.sql", "python": "song.py", "javascript": "song.js"}[language]
    return LyricsCode(language=language, filename=name, lines=lines)


def _probe(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(out.stdout)


def test_lyrics_video_frame_count_size_audio_and_poster(tmp_path):
    frag = _frag()
    out, poster = tmp_path / "final.mp4", tmp_path / "thumb.png"
    render_lyrics_video(
        _code(5, 30),
        frag,
        "sql",
        out,
        artist="Bulin 47",
        title="Dame Hombro",
        language="es",
        handle="@bscode.dev",
        brand_dir=DEFAULT_BRAND_DIR,
        fps=10,
        poster=poster,
    )
    streams = _probe(out)["streams"]
    video = next(s for s in streams if s["codec_type"] == "video")
    audio = [s for s in streams if s["codec_type"] == "audio"]
    assert (video["width"], video["height"]) == (1080, 1920)
    assert int(video["nb_read_frames"]) == max(round(frag.duration * 10), 10)
    assert audio and audio[0]["codec_name"] == "aac"  # silent track, the song is added in-app
    assert Image.open(poster).size == (1080, 1920)
    assert not list(tmp_path.glob("*.part.*"))


def test_lyrics_frame_keeps_its_signature(tmp_path):
    out = render_lyrics_frame(
        _code(3, 20, "javascript"),
        _frag(),
        "editor",
        tmp_path / "frame.png",
        artist="A",
        title="T",
        language="en",
        handle="bscode.dev",
        brand_dir=DEFAULT_BRAND_DIR,
    )
    assert Image.open(out).size == (1080, 1920)


def _chromium_in(folder: Path) -> list[str]:
    """Command lines of the live processes that use ``folder`` (Chromium's profile dir)."""
    if os.name == "nt":
        query = "Get-CimInstance Win32_Process | ForEach-Object { $_.CommandLine }"
        cmd = ["powershell", "-NoProfile", "-Command", query]
    else:
        cmd = ["ps", "-ww", "-eo", "args"]
    out = subprocess.run(cmd, capture_output=True, text=True, errors="replace", check=True).stdout
    return [line for line in out.splitlines() if str(folder) in line and "user-data-dir" in line]


def test_hung_chromium_is_killed_and_the_caller_goes_on(tmp_path, monkeypatch):
    """A page stuck in an endless script hangs the real browser; the hard timeout must end
    the whole tree and leave the previous video alone."""
    brand_dir, scratch = tmp_path / "brand", tmp_path / "scratch"
    brand_dir.mkdir()
    scratch.mkdir()
    (brand_dir / "brand.toml").write_text(
        "[fonts]\nsans = '</style><script>for(;;){}</script><style>'\n", encoding="utf-8"
    )
    for key in ("TEMP", "TMP"):  # the worker's Chromium profile lands in ``scratch``
        monkeypatch.setenv(key, str(scratch))
    out = tmp_path / "draft" / "final.mp4"
    out.parent.mkdir()
    out.write_bytes(b"old-video")
    raised: list[BaseException] = []

    def render() -> None:
        try:
            render_lyrics_video(
                _code(3, 20),
                _frag(),
                "sql",
                out,
                artist="A",
                title="T",
                language="es",
                handle="@bscode.dev",
                brand_dir=brand_dir,
                poster=out.parent / "thumb.png",
                timeout=25,
            )
        except BaseException as exc:  # handed to the test thread
            raised.append(exc)

    thread = threading.Thread(target=render, daemon=True)
    thread.start()
    seen: list[str] = []
    while thread.is_alive() and not seen:
        seen = _chromium_in(scratch)
        time.sleep(0.2)
    assert seen, f"Chromium never started: {raised}"
    thread.join(60)
    assert not thread.is_alive(), "the render outlived its timeout"
    assert isinstance(raised[0], RenderError) and "timeout after 25s" in str(raised[0])
    # On POSIX Playwright starts Chromium in its own session: it ends a moment later, when
    # its debugging pipe closes with the killed driver.
    deadline = time.monotonic() + 10
    while (left := _chromium_in(scratch)) and time.monotonic() < deadline:
        time.sleep(0.2)
    assert left == []
    assert out.read_bytes() == b"old-video"
    assert sorted(p.name for p in out.parent.iterdir()) == ["final.mp4", "job-final.json"]


_MEASURE = """
() => {
  const out = [];
  for (const el of document.body.querySelectorAll('*')) {
    if (el.closest('[aria-hidden="true"]')) continue;
    let hidden = false;
    for (let e = el; e && e !== document.body; e = e.parentElement) {
      const cs = getComputedStyle(e);
      if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) < 0.02) {
        hidden = true; break;
      }
    }
    if (hidden) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 0.5 || r.height < 0.5) continue;
    const own = Array.from(el.childNodes).filter((n) => n.nodeType === 3)
      .map((n) => n.textContent).join('').trim();
    const cs = getComputedStyle(el);
    const clips = cs.overflowX !== 'visible' || cs.overflowY !== 'visible';
    out.push({x: r.left, y: r.top, w: r.width, h: r.height, text: own,
      clipped: Boolean(own) && clips &&
        (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1)});
  }
  const lines = [...document.querySelectorAll('[data-start]')].map((e) => e.innerText.trim());
  return {boxes: out, lines, body: document.body.innerText};
}
"""


@pytest.mark.parametrize(("style", "language"), [("sql", "sql"), ("editor", "javascript")])
def test_sixteen_long_lines_fit_and_end_fully_typed(style, language):
    from playwright.sync_api import sync_playwright

    from bscode_studio.render.html import lyrics_doc

    code = _code(16, 34, language)
    frag = _frag()
    doc = lyrics_doc.build_lyrics_document(
        code,
        frag,
        style,
        artist="Artista Con Nombre Largo",
        title="Una Canción Con Título Largo",
        language="es",
        handle="@bscode.dev",
        brand=Brand(),
        fps=30,
    )
    last = (max(round(frag.duration * 30), 30) - 1) / 30
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "index.html").write_text(doc, encoding="utf-8")
        shutil.copytree(DEFAULT_BRAND_DIR / "fonts", root / "fonts")
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": W, "height": H})
                page.goto((root / "index.html").as_uri())
                page.evaluate("() => window.__ready")
                page.evaluate("(t) => window.__seek(t)", last)
                page.evaluate(
                    "() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))"
                )
                got = page.evaluate(_MEASURE)
            finally:
                browser.close()
    assert got["lines"] == [line.code for line in code.lines]
    chip = "✓ query OK" if language == "sql" else "✓ 0 errors"
    assert chip in got["body"]
    bad = [
        b
        for b in got["boxes"]
        if b["x"] < -1 or b["y"] < -1 or b["x"] + b["w"] > SAFE_X1 + 1 or b["y"] + b["h"] > H + 1
    ]
    assert not bad, bad[:5]
    assert not [b for b in got["boxes"] if b["clipped"]]
