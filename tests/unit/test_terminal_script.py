"""The program on screen is a complete one: a viewer copies it, installs Pillow and runs it."""

from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from bscode_studio.brand import DEFAULT_BRAND_DIR
from bscode_studio.terminal_art.build import pick_loop, write_art
from bscode_studio.terminal_art.render import Scene, capture
from bscode_studio.terminal_art.script import ScriptNames, build_script
from bscode_studio.terminal_art.source import probe_reference
from bscode_studio.terminal_art.spec import COLS, FPS, ROWS

NAMES = ScriptNames(func="vela", subject="llama")
KINDS = ["clip", "still"]
CELL = re.compile(r"\x1b\[48;2;(\d+);(\d+);(\d+)m\x1b\[38;2;(\d+);(\d+);(\d+)m([ -~])")
NAVY, ORANGE, CREAM = (24, 22, 62), (245, 130, 40), (250, 246, 232)


def scene_image(x: float = 0.5) -> Image.Image:
    """A flame over a candle on a flat night, like a simple illustration."""
    img = Image.new("RGB", (540, 616), NAVY)
    d = ImageDraw.Draw(img)
    d.rectangle((230, 380, 310, 616), fill=CREAM)
    cx = 540 * x
    d.ellipse((cx - 90, 130, cx + 90, 310), fill=ORANGE)
    return img


@pytest.fixture(scope="module")
def arts(tmp_path_factory):
    folder = tmp_path_factory.mktemp("arts")
    scene_image().save(folder / "still.png")
    frames = [scene_image(0.5 + 0.05 * np.sin(2 * np.pi * i / 20)) for i in range(20)]
    frames[0].save(
        folder / "clip.gif", save_all=True, append_images=frames[1:], duration=100, loop=0
    )
    return {
        "still": write_art(
            pick_loop(probe_reference(folder / "still.png")), NAMES, folder / "still"
        ),
        "clip": write_art(pick_loop(probe_reference(folder / "clip.gif")), NAMES, folder / "clip"),
    }


def run_as_a_viewer(script: Path, columns: int, lines: int, seconds: float = 2.5):
    """``python vela.py`` in its folder, isolated from this project. Returns the printed frames."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "BSCODE"))}
    env |= {"COLUMNS": str(columns), "LINES": str(lines), "TERM": "xterm-256color"}
    proc = subprocess.Popen(
        [sys.executable, "-I", script.name],
        cwd=script.parent,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    data = bytearray()

    def pump() -> None:
        while chunk := proc.stdout.read1(1 << 16):
            data.extend(chunk)

    reader = threading.Thread(target=pump)
    reader.start()
    time.sleep(seconds)
    alive = proc.poll() is None
    proc.kill()
    reader.join()
    err = proc.stderr.read().decode(errors="replace")
    assert alive, err
    text = bytes(data).decode("ascii").replace("\r\n", "\n")  # ASCII only, or this raises
    return [f for f in text.split("\x1b[H")[1:-1] if "\x1b[2J" not in f]  # without the "clear"


@pytest.mark.parametrize("kind", KINDS)
def test_the_program_needs_nothing_from_this_project(kind, arts):
    tree = ast.parse(arts[kind].script.read_text(encoding="utf-8"))
    modules = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    modules |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert {m.split(".")[0] for m in modules} <= {"math", "os", "shutil", "time", "PIL"}
    used = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)}
    files = {p.name for p in arts[kind].script.parent.iterdir()} - {arts[kind].script.name}
    assert len(files) == 1 and files <= used  # the script and the one file it opens


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("size", [(COLS, ROWS + 2), (80, 24), (60, 60)])
def test_a_viewer_sees_the_art_at_the_size_of_the_terminal(kind, size, arts):
    printed = run_as_a_viewer(arts[kind].script, *size)
    assert len(printed) >= 5
    rows = printed[-1].split("\n")
    assert rows.pop() == ""
    cells = [CELL.findall(r) for r in rows]
    width = len(cells[0])
    assert {len(r) for r in cells} == {width}
    assert all(r.endswith("\x1b[0m") for r in rows)
    assert width <= size[0] and len(rows) <= size[1] - 1  # never scrolls or wraps
    assert width == size[0] or len(rows) >= size[1] - 2  # and fills what it can
    assert abs(width / 2 / len(rows) - COLS / 2 / ROWS) < 0.06  # keeps the proportions


def test_the_video_draws_exactly_what_the_program_prints(arts):
    scene = Scene(arts["clip"].script, DEFAULT_BRAND_DIR)
    known = {scene.text(i).replace("\x1b[H", "") for i in range(scene.frames)}
    printed = run_as_a_viewer(arts["clip"].script, COLS, ROWS + 2)
    assert set(printed) <= known
    chars, fg, bg = scene.grid(7)
    cells = CELL.findall(scene.text(7))
    assert chars.shape == (ROWS, COLS) and fg.shape == bg.shape == (ROWS, COLS, 3)
    assert "".join(chars.ravel()) == "".join(c[6] for c in cells)
    assert fg.reshape(-1, 3).tolist() == [[int(v) for v in c[3:6]] for c in cells]
    assert bg.reshape(-1, 3).tolist() == [[int(v) for v in c[:3]] for c in cells]


@pytest.mark.parametrize("kind", KINDS)
def test_the_loop_closes_and_every_second_moves(kind, arts):
    scene = Scene(arts[kind].script, DEFAULT_BRAND_DIR)
    assert scene.fps == FPS and scene.frames == round(arts[kind].seconds * FPS)
    assert scene.text(0) == scene.text(scene.frames)

    def step(i: int, j: int) -> float:
        return float(np.abs(scene.grid(i)[1].astype(int) - scene.grid(j)[1].astype(int)).mean())

    ordinary = max(step(i, i + 1) for i in range(0, 60, 4))
    assert step(scene.frames - 1, scene.frames) <= ordinary * 2 + 1
    assert max(step(0, k) for k in (10, 20, 30)) > 0.3


@pytest.mark.parametrize("kind", KINDS)
def test_the_art_is_faithful_to_the_reference(kind, arts):
    scene = Scene(arts[kind].script, DEFAULT_BRAND_DIR)
    chars, fg, bg = scene.grid(0)
    top = fg.max(axis=2)
    night = (slice(3, 12), slice(3, 30))
    flame = (slice(24, 31), slice(62, 73))
    candle = (slice(58, 72), slice(62, 73))
    # A flat night stays flat, dim and blue: no stripes, no letters.
    assert len(set(chars[night].ravel())) <= (1 if kind == "clip" else 3)
    assert not np.char.isalpha(chars[night]).any()
    assert 15 < top[night].mean() < 120
    assert (fg[night][..., 2] > fg[night][..., 0]).all()
    # The flame is orange, not white, and is written with the name of the site.
    r, g, b = (fg[flame][..., k].astype(int) for k in range(3))
    assert (r > g).all() and (g > b).all() and (r - b).mean() > 90
    rows = ["".join(scene.grid(i)[0][27, 58:78]) for i in range(0, scene.frames, 15)]
    assert any("bscode.dev" in row for row in rows)
    # The candle is white and the brightest thing on screen.
    assert fg[candle].min() > 170 and top[candle].mean() > top[night].mean() * 2
    assert (bg <= fg).all() and bg[candle].mean() > 80
    # Emptiness is the background of the brand, not pure black.
    assert fg.reshape(-1, 3).min(axis=0).max() >= 20 or kind == "still"
    # Shapes keep their place: what is bright in the reference is bright here.
    ref = scene_image() if kind == "still" else Image.open(arts["clip"].script.parent / "vela.webp")
    light = np.asarray(ref.convert("RGB").resize((COLS, ROWS), 4), float).max(axis=2)
    assert np.corrcoef(light.ravel(), top.ravel())[0, 1] > (0.8 if kind == "still" else 0.99)


@pytest.mark.parametrize("kind", KINDS)
def test_the_longest_names_still_fit_the_window(kind):
    names = ScriptNames(func="abcdefghijkl", subject="mnopqrst")
    text = build_script(names, kind, 14.9)
    assert max(len(line) for line in text.splitlines()) <= 57
    assert len(text.splitlines()) <= 44
    assert "\t" not in text and text.isascii()
    assert "pip install pillow" in text.splitlines()[0]


@pytest.mark.parametrize("kind", KINDS)
def test_no_name_can_shadow_a_word_of_the_program(kind):
    tree = ast.parse(build_script(NAMES, kind, 9.0))
    words = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    words |= {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    words |= {a.arg for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) for a in n.args.args}
    for word in words - {NAMES.func, NAMES.subject}:
        with pytest.raises(ValueError):
            ScriptNames(func=word, subject="mar")
        with pytest.raises(ValueError):
            ScriptNames(func="mar", subject=word)


def test_the_studio_leaves_its_folder_and_environment_as_they_were(arts, monkeypatch):
    monkeypatch.setenv("COLUMNS", "33")
    monkeypatch.delenv("LINES", raising=False)
    before = Path.cwd()
    scene = Scene(arts["still"].script, DEFAULT_BRAND_DIR)
    assert scene.grid(0)[0].shape == (ROWS, COLS)
    assert Path.cwd() == before
    assert os.environ["COLUMNS"] == "33" and "LINES" not in os.environ


def test_the_art_folder_can_be_replaced_after_a_render(arts, tmp_path):
    """On Windows an open media file would block the next rebuild of the draft."""
    ref = tmp_path / "ref.png"
    scene_image().save(ref)
    loop = pick_loop(probe_reference(ref))
    art = write_art(loop, NAMES, tmp_path / "art")
    text = art.script.read_text(encoding="utf-8").replace("SECONDS = 10", "SECONDS = 1")
    art.script.write_text(text, encoding="utf-8")
    capture(art.script, tmp_path / "out.mp4", brand_dir=DEFAULT_BRAND_DIR)
    write_art(loop, NAMES, tmp_path / "art")
    assert (tmp_path / "art" / "vela.png").is_file()
