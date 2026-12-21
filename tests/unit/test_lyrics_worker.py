"""The lyrics video renders in the engine's subprocess worker, never in the calling process."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bscode_studio.brand import DEFAULT_BRAND_DIR
from bscode_studio.lyrics.code import CodeLine, LyricsCode
from bscode_studio.lyrics.fragment import Fragment
from bscode_studio.lyrics.source import LyricLine
from bscode_studio.render import engine, lyrics
from bscode_studio.render.html import lyrics_worker

CODE = LyricsCode(
    language="sql",
    filename="cancion.sql",
    lines=[CodeLine(lyric=0, code="SELECT 'ñ';"), CodeLine(lyric=1, code="-- fin")],
)
FRAG = Fragment(start=10.0, end=20.125, lines=[LyricLine(0.0, "año"), LyricLine(2.375, "fin")])


def _render(out: Path, **kw) -> Path:
    return lyrics.render_lyrics_video(
        CODE,
        FRAG,
        "sql",
        out,
        artist="Artista",
        title="Canción",
        language="es",
        handle="@bscode.dev",
        brand_dir=DEFAULT_BRAND_DIR,
        **kw,
    )


@pytest.fixture
def worker_calls(monkeypatch):
    calls = []

    def run_worker(module, job, out, *, timeout, partials=()):
        calls.append({"module": module, "job": job, "timeout": timeout, "partials": partials})
        return Path(out)

    monkeypatch.setattr(lyrics, "run_worker", run_worker)
    return calls


def test_render_hands_the_job_to_the_worker_with_a_hard_timeout(tmp_path, worker_calls):
    out, poster = tmp_path / "final.mp4", tmp_path / "thumb.png"
    assert _render(out, poster=poster) == out
    (call,) = worker_calls
    assert call["module"] == "bscode_studio.render.html.lyrics_worker"
    assert call["timeout"] == lyrics.RENDER_TIMEOUT
    assert call["partials"] == [tmp_path / "thumb.part.png"]
    _render(out, timeout=7)
    assert worker_calls[1]["timeout"] == 7


def test_browsers_path_travels_in_the_job_not_in_our_environment(
    tmp_path, worker_calls, monkeypatch
):
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    _render(tmp_path / "final.mp4", browsers_path=tmp_path / "browsers")
    assert worker_calls[0]["job"]["browsers_path"] == str(tmp_path / "browsers")
    assert "PLAYWRIGHT_BROWSERS_PATH" not in engine.os.environ
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "from-env")  # the user's own setting wins
    _render(tmp_path / "final.mp4", browsers_path=tmp_path / "browsers")
    assert worker_calls[1]["job"]["browsers_path"] == "from-env"


def test_worker_rebuilds_the_same_document_and_frame_count(tmp_path, worker_calls, monkeypatch):
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "already-set")  # restored after the test
    out, poster = tmp_path / "final.mp4", tmp_path / "thumb.png"
    _render(out, poster=poster, fps=10)
    job_path = tmp_path / "job.json"
    job_path.write_text(json.dumps(worker_calls[0]["job"]), encoding="utf-8")
    seen = {}

    def capture(html, assets, raw, **kw):
        seen.update(kw, html=html, assets=assets)
        return raw

    monkeypatch.setattr(lyrics, "capture", capture)
    monkeypatch.setattr(lyrics, "_mux_silent_audio", lambda raw, final: final)
    assert lyrics_worker.run(job_path) == out
    assert seen["html"] == lyrics._build_html(
        CODE,
        FRAG,
        "sql",
        artist="Artista",
        title="Canción",
        language="es",
        handle="@bscode.dev",
        brand_dir=DEFAULT_BRAND_DIR,
        fps=10,
    )
    assert (seen["width"], seen["height"], seen["fps"]) == (1080, 1920, 10)
    assert seen["frames"] == round(FRAG.duration * 10)
    assert seen["poster"] == poster and seen["assets"] == DEFAULT_BRAND_DIR
