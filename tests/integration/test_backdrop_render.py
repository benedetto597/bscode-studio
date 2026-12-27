"""AI backdrops on the painted pixels: visible, on brand, readable text, and the same every time."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from html_kinds_support import Box, assert_in_zone, one_beat
from PIL import Image, ImageDraw

from bscode_studio.authoring.fake import FakeAuthor
from bscode_studio.brand import DEFAULT_BRAND_DIR, load_brand
from bscode_studio.render import engine
from bscode_studio.render.html.capture import Backdrop, still
from bscode_studio.render.html.document import build_document
from bscode_studio.render.html.probe import measure_beat
from bscode_studio.storyboard.schema import Beat, Storyboard
from bscode_studio.visuals.compose import MAX_WIDTH, WINDOW
from bscode_studio.visuals.store import Visual, frames_dir, image_path, save_visuals
from bscode_studio.voice.clean import run_ffmpeg

BRAND = load_brand(DEFAULT_BRAND_DIR / "brand.toml")
SCENES = {
    "title": (
        "title_card",
        {
            "text": "¿Cómo ordena datos una computadora en menos de un seg",
            "emphasis": ["ordena"],
            "kicker": "Lo que nadie te explica de bases de dato",
            "ribbon": "SQL en serio",
        },
    ),
    "keyword": (
        "keyword",
        {"word": "GraphRAG", "chips": ["Busca por relaciones", "Une varios saltos", "Más lento"]},
    ),
    "scene": (
        "scene",
        {
            "rows": [
                [{"id": "a", "art": "ram", "label": "RAM", "tone": "gray"}],
                [{"id": "b", "art": "bot", "label": "Bot", "tone": "gray"}],
            ],
            "steps": [{"do": "show", "who": i} for i in "aba"],
            "hero": "b",
        },
    ),
    "stat": (
        "stat",
        {
            "items": [
                {"value": 95, "unit": "%", "label": "consultas con índice", "bar": 0.95},
                {"value": 12, "unit": "ms", "label": "tiempo medio", "bar": 0.2},
                {"value": 3, "unit": "x", "label": "más memoria", "bar": 0.6},
            ]
        },
    ),
}


def _picture(path: Path, size=(1080, 1920)) -> None:
    """The worst case for reading: bright shapes all over the frame."""
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, BRAND.bg)
    draw = ImageDraw.Draw(img)
    step = size[0] // 6
    for y in range(0, size[1], step):
        for x in range((y // step % 2) * step, size[0], step * 2):
            draw.rectangle((x, y, x + step, y + step), fill=BRAND.accent)
    img.save(path, quality=92)


def _frames(folder: Path, count: int) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(count):  # brighter and brighter, so each frame can be told apart
        value = 40 + i * 25
        Image.new("RGB", (540, 960), (0, 0, value)).save(folder / f"{i + 1:04d}.jpg", quality=95)


def _still(beat: Beat, backdrop: Backdrop | None, out: Path, t: float) -> np.ndarray:
    sb = Storyboard.model_construct(beats=[beat], accent="blue")
    backdrops = {"b1": backdrop} if backdrop else {}
    html = build_document(sb, [4.0], BRAND, fps=30, backdrops=backdrops)
    size = {"width": 540, "height": 960}
    still(html, DEFAULT_BRAND_DIR, out, **size, t=t, timeout=60, backdrops=backdrops)
    return np.asarray(Image.open(out).convert("RGB"), dtype=np.int16)


@pytest.mark.browser
def test_text_stays_in_its_zone_low_and_readable_over_a_busy_picture(tmp_path):
    kind, params = SCENES["title"]
    beat = one_beat(kind, params)
    picture = tmp_path / "b1.jpg"
    _picture(picture)
    boxes = measure_beat(
        beat,
        DEFAULT_BRAND_DIR,
        duration=4.0,
        backdrops={"b1": Backdrop(picture)},
        shot=tmp_path / "shot.jpg",
    )
    assert_in_zone([Box(**b) for b in boxes])
    texts = [b for b in boxes if b["text"]]
    assert max(b["y"] + b["h"] for b in texts) > 600  # sits in the lower part of the zone
    shot = np.asarray(Image.open(tmp_path / "shot.jpg").convert("L"), dtype=np.float32) / 255
    for b in texts:
        y0, y1 = max(0, int(b["y"])), int(b["y"] + b["h"])
        # The picture right beside the text, where only the scrim calms it down.
        beside = np.concatenate([shot[y0:y1, 2:14].ravel(), shot[y0:y1, 526:538].ravel()])
        assert np.percentile(beside, 95) < 0.36, f"{b['text'][:20]!r} sits on a bright picture"


def _blue_box(shot: np.ndarray) -> tuple[int, int, int, int]:
    """Bounds (x0, y0, x1, y1) of the bright blue of the test picture, below the pill."""
    r, b = shot[118:, :, 0], shot[118:, :, 2]
    ys, xs = np.nonzero((b > 200) & (r < 90))
    return int(xs.min()), int(ys.min()) + 118, int(xs.max()), int(ys.max()) + 118


@pytest.mark.browser
@pytest.mark.parametrize("name", ["keyword", "stat", "scene"])
def test_elsewhere_the_picture_is_one_framed_piece_and_the_text_keeps_its_place(name, tmp_path):
    kind, params = SCENES[name]
    beat = one_beat(kind, params)
    picture = tmp_path / "b1.jpg"
    _picture(picture)
    boxes = measure_beat(beat, DEFAULT_BRAND_DIR, duration=4.0, backdrops={"b1": Backdrop(picture)})
    assert_in_zone([Box(**b) for b in boxes])
    assert min(b["fs"] for b in boxes if b["text"] and b["y"] > 122) >= 15
    with_it = _still(beat, Backdrop(picture), tmp_path / "a.png", 3.9)
    plain = _still(beat, None, tmp_path / "p.png", 3.9)
    assert np.abs(with_it[20:70, 20:520] - plain[20:70, 20:520]).mean() < 1  # not a background
    x0, y0, x1, y1 = _blue_box(with_it)
    assert 24 <= x0 < x1 <= 516 and 120 <= y0 < y1 <= 672
    assert (x1 - x0) * (y1 - y0) > 8000


@pytest.mark.browser
@pytest.mark.parametrize("name", ["keyword", "scene"])
def test_the_widest_subject_is_seen_whole_in_its_piece(name, tmp_path):
    """A real balance lost both pans: a subject may take ``MAX_WIDTH`` of the picture."""
    img = Image.new("RGB", (1080, 1920), BRAND.bg)
    draw = ImageDraw.Draw(img)
    left, right = round(540 - 540 * MAX_WIDTH), round(540 + 540 * MAX_WIDTH)
    y = round(1920 * sum(WINDOW) / 2)
    draw.rectangle((left, y - 60, left + 60, y + 60), fill=(255, 0, 0))
    draw.rectangle((right - 60, y - 60, right, y + 60), fill=(0, 255, 0))
    img.save(tmp_path / "b1.jpg", quality=95)
    beat = one_beat(*SCENES[name])
    shot = _still(beat, Backdrop(tmp_path / "b1.jpg"), tmp_path / "s.png", 3.9)[120:672]
    r, g, b = shot[..., 0], shot[..., 1], shot[..., 2]
    ends = [(r > 200) & (g < 70) & (b < 70), (g > 200) & (r < 70) & (b < 70)]
    widths = [np.ptp(np.nonzero(e)[1]) if e.any() else 0 for e in ends]
    assert min(widths) >= 0.8 * max(widths) > 4


@pytest.mark.browser
def test_the_picture_is_seen_from_second_zero_and_moves(tmp_path):
    beat = one_beat("title_card", {"text": "Índices"})
    picture = tmp_path / "b1.jpg"
    _picture(picture)
    first = _still(beat, Backdrop(picture), tmp_path / "0.png", 0.0)
    last = _still(beat, Backdrop(picture), tmp_path / "1.png", 3.9)
    plain = _still(beat, None, tmp_path / "p.png", 0.0)
    top = np.s_[20:80, 20:520]
    assert np.abs(first[top] - plain[top]).mean() > 15
    assert np.abs(first[top] - last[top]).mean() > 3


@pytest.mark.browser
def test_a_clip_plays_forwards_then_backwards_and_is_repeatable(tmp_path):
    beat = one_beat("title_card", {"text": "Async"})
    folder = tmp_path / "b1"
    _frames(folder, 8)
    clip = Backdrop(folder, frames=8, fps=16)

    def blue(t: float) -> float:
        return float(_still(beat, clip, tmp_path / f"{t}.png", t)[20:60, 200:340, 2].mean())

    start, middle, end, back = blue(0.0), blue(3 / 16), blue(7 / 16), blue(11 / 16)
    assert start < middle < end
    assert back == pytest.approx(middle, abs=1.0)
    assert blue(14 / 16) == pytest.approx(start, abs=1.0)


@pytest.mark.browser
def test_a_missing_file_leaves_the_scene_without_its_picture(tmp_path):
    beat = one_beat("keyword", {"word": "Async"})
    for gone in (Backdrop(tmp_path / "none", frames=8), Backdrop(tmp_path / "none.jpg")):
        assert _still(beat, gone, tmp_path / "x.png", 1.0).shape == (960, 540, 3)


@pytest.mark.render
def test_the_engine_finds_the_backdrops_next_to_the_video(tmp_path):
    sb = FakeAuthor().write_storyboard(None)
    first, flow = sb.beats[0].id, sb.beats[1].id
    mdir = tmp_path / "draft"
    for beat_id in (first, flow):  # only the first one can carry a backdrop
        _picture(image_path(mdir, beat_id))
    _frames(frames_dir(mdir, first), 4)
    save_visuals(
        mdir, {first: Visual(first, "huggingface", frames=4), flow: Visual(flow, "gemini")}
    )
    out = mdir / "preview.mp4"
    durations = [0.5] * len(sb.beats)
    engine.render_storyboard(sb, durations, out, engine.RenderPreset.test, {}, DEFAULT_BRAND_DIR)
    job = json.loads((mdir / "job-preview.json").read_text(encoding="utf-8"))
    assert list(job["backdrops"]) == [first]
    run_ffmpeg(["-y", "-i", str(out), "-frames:v", "1", str(tmp_path / "f.png")])
    frame = np.asarray(Image.open(tmp_path / "f.png").convert("RGB"), dtype=np.int16)
    assert frame[5:20, 100:170, 2].mean() > frame[5:20, 100:170, 0].mean() + 8


@pytest.mark.render
def test_without_visuals_the_job_carries_none(tmp_path, monkeypatch):
    sb = FakeAuthor().write_storyboard(None)
    seen = {}

    def run(module, job, out, **kwargs):
        seen.update(job)
        return out

    monkeypatch.setattr(engine, "run_worker", run)
    durations = [0.5] * len(sb.beats)
    engine.render_storyboard(
        sb, durations, tmp_path / "p.mp4", engine.RenderPreset.test, {}, DEFAULT_BRAND_DIR
    )
    assert seen["backdrops"] == {}
