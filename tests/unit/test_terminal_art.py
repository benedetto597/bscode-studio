"""Terminal art engine: references, loops, the on-screen script, sound and links."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from bscode_studio.brand import DEFAULT_BRAND_DIR
from bscode_studio.terminal_art import fetch
from bscode_studio.terminal_art.audio import FADE, RATE, AudioCut, check_audio, loop_audio
from bscode_studio.terminal_art.brief import ArtBrief, fallback_brief
from bscode_studio.terminal_art.build import loop_preview, pick_loop, write_art
from bscode_studio.terminal_art.loop import close_loop, find_loop
from bscode_studio.terminal_art.render import Scene, capture
from bscode_studio.terminal_art.script import ScriptNames, build_script, names_from
from bscode_studio.terminal_art.source import probe_reference
from bscode_studio.terminal_art.spec import (
    FPS,
    MAX_SECONDS,
    MIN_SECONDS,
    TerminalArtError,
)
from bscode_studio.terminal_art.window import GAP_ROWS, plan_typing
from bscode_studio.voice.clean import _resolve

NAMES = ScriptNames(func="olas", subject="mar")


def ffmpeg(*args: str) -> None:
    subprocess.run([_resolve("ffmpeg"), "-v", "error", "-y", *args], check=True)


def build_art(ref, names, folder):
    return write_art(pick_loop(ref), names, folder)


def make_clip(path: Path, seconds: float = 3.0, audio: bool = False) -> Path:
    args = ["-f", "lavfi", "-i", f"testsrc2=size=320x240:rate=30:duration={seconds}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", "-shortest"]
    ffmpeg(*args, "-pix_fmt", "yuv420p", str(path))
    return path


def make_drawing(path: Path, background: str) -> Path:
    img = Image.new("RGB", (400, 400), background)
    ImageDraw.Draw(img).ellipse((120, 120, 280, 280), fill="#cc3333")
    img.save(path)
    return path


def moving_dot(n: int, period: int) -> np.ndarray:
    frames = np.zeros((n, 103, 120, 3), np.uint8)
    for i in range(n):
        x = 60 + 40 * np.cos(2 * np.pi * i / period)
        y = 50 + 30 * np.sin(2 * np.pi * i / period)
        frames[i, int(y) - 6 : int(y) + 6, int(x) - 6 : int(x) + 6] = 255
    return frames


# --- loop ----------------------------------------------------------------------------------


def test_a_periodic_clip_loops_on_its_own_period():
    frames = moving_dot(600, 90)
    plan = find_loop(frames)
    assert plan.length % 90 == 0
    assert MIN_SECONDS <= plan.seconds <= MAX_SECONDS


@pytest.mark.parametrize("n", [7, 40, 130])
def test_a_short_clip_repeats_whole_turns_until_the_minimum(n):
    plan = find_loop(moving_dot(n, max(n, 2)))
    assert MIN_SECONDS <= plan.seconds <= MAX_SECONDS + 0.1
    assert len(close_loop(moving_dot(n, max(n, 2)), plan)) >= 1


def test_the_seam_is_no_bigger_than_a_normal_step():
    rng = np.random.default_rng(1)
    drift = np.cumsum(rng.normal(0, 3, (450, 1, 1, 1)), axis=0) + 128
    ramp = np.linspace(-60, 60, 120)[None, None, :, None]
    frames = np.clip(drift + ramp, 0, 255).repeat(103, 1).repeat(3, 3).astype(np.uint8)
    out = close_loop(frames, find_loop(frames)).astype(float)
    steps = np.abs(np.diff(out, axis=0)).mean(axis=(1, 2, 3))
    assert np.abs(out[-1] - out[0]).mean() <= steps.max() * 1.5


# --- script --------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["still", "clip"])
def test_the_script_is_valid_python_and_names_the_brand(kind):
    text = build_script(NAMES, kind, 11.4)
    compile(text, "olas.py", "exec")
    assert text.startswith("# bscode.dev") and 'NAME = "bscode.dev"' in text


@pytest.mark.parametrize(
    "bad", ["", "Olas", "olas del mar", "import", "print", "pixel", "x" * 13, "año", 'a");b(']
)
def test_names_that_are_not_plain_identifiers_are_refused(bad):
    with pytest.raises(ValueError):
        ScriptNames(func=bad, subject="mar")


def test_names_come_from_a_title_or_a_neutral_word():
    assert names_from("Las Olas del océano").func == "olas"
    assert names_from("¡¿12 — 🌊?!").func == "escena"
    assert names_from("arte").subject != "arte"


def test_typing_plan_covers_the_loop_and_is_a_ring():
    text = build_script(NAMES, "clip", 9.0)
    typing = plan_typing(text, 9.0)
    assert len(typing.chars) == len(text.rstrip("\n").split("\n")) + GAP_ROWS
    assert typing.starts[0] == 0 and typing.starts[-1] == 9.0
    assert typing.at(0.0) == typing.at(9.0)
    row, shown, _ = typing.at(float(typing.starts[2]) - 1e-3)
    assert (row, shown) == (1, typing.chars[1])


# --- references ----------------------------------------------------------------------------


def test_white_background_does_not_become_a_solid_block(tmp_path):
    for color in ("white", "black"):
        ref = probe_reference(make_drawing(tmp_path / f"{color}.png", color))
        art = build_art(ref, NAMES, tmp_path / color)
        chars, _, _ = Scene(art.script, DEFAULT_BRAND_DIR).grid(FPS)
        filled = (chars != " ").mean()
        assert 0.02 < filled < 0.6, color
        assert (chars[5:15, 5:15] == " ").all(), color


def test_a_two_frame_gif_is_a_clip(tmp_path):
    a, b = Image.new("P", (80, 80), 0), Image.new("P", (80, 80), 0)
    ImageDraw.Draw(b).rectangle((20, 20, 60, 60), fill=200)
    a.save(tmp_path / "x.gif", save_all=True, append_images=[b], duration=120, loop=0)
    ref = probe_reference(tmp_path / "x.gif")
    assert ref.kind == "clip"
    assert MIN_SECONDS <= build_art(ref, NAMES, tmp_path / "art").seconds <= MAX_SECONDS + 0.1


def test_unreadable_files_are_explained(tmp_path):
    (tmp_path / "x.png").write_bytes(b"not an image")
    with pytest.raises(TerminalArtError, match="No pude leer|no tiene imagen"):
        probe_reference(tmp_path / "x.png")


def test_the_author_sees_a_small_jpeg_of_the_loop(tmp_path):
    for path in (make_clip(tmp_path / "a.mp4", 1), make_drawing(tmp_path / "b.png", "white")):
        assert loop_preview(pick_loop(probe_reference(path))).startswith(b"\xff\xd8")


@pytest.mark.parametrize("kind", ["still", "clip"])
def test_render_writes_a_looping_video_with_sound(kind, tmp_path):
    ref = probe_reference(make_clip(tmp_path / "in.mp4", 2.0, audio=True))
    assert ref.has_audio
    picture = probe_reference(make_drawing(tmp_path / "in.png", "black"))
    art = build_art(ref if kind == "clip" else picture, NAMES, tmp_path / "art")
    if kind == "still":  # one second is enough here
        text = art.script.read_text(encoding="utf-8")
        assert "SECONDS = 10\n" in text
        art.script.write_text(text.replace("SECONDS = 10\n", "SECONDS = 1\n"), encoding="utf-8")
    else:
        media = art.script.with_suffix(".webp")
        with Image.open(media) as img:
            turn = [img.seek(i) or img.convert("RGB") for i in range(FPS)]
        turn[0].save(media, save_all=True, append_images=turn[1:], duration=33, lossless=True)
    out = capture(
        art.script,
        tmp_path / "out.mp4",
        brand_dir=DEFAULT_BRAND_DIR,
        poster=tmp_path / "thumb.png",
        audio=AudioCut(ref.path),
    )
    made = probe_reference(out)
    assert (made.width, made.height, made.has_audio) == (1080, 1920, True)
    assert abs(made.duration - 1) < 0.05
    assert Image.open(tmp_path / "thumb.png").size == (1080, 1920)
    scene = Scene(art.script, DEFAULT_BRAND_DIR)
    assert np.array_equal(scene.frame(0), scene.frame(scene.frames))
    assert scene.frames == FPS


def test_the_texts_say_what_the_program_really_does():
    brief = fallback_brief("Las olas")
    assert "convierte" in brief.body_es and "turns" in brief.body_en
    assert "dibuja" not in brief.body_es


# --- sound ---------------------------------------------------------------------------------


@pytest.mark.parametrize("have", [1.2, 4.0, 9.9, 10.0, 10.1, 30.0])
def test_sound_always_fills_the_loop_without_silence_or_clicks(have):
    t = np.arange(round(have * RATE)) / RATE
    tone = np.repeat(np.sin(2 * np.pi * 50 * t)[:, None], 2, axis=1).astype(np.float32)
    out = loop_audio(tone, 10 * RATE)
    assert len(out) == 10 * RATE
    blocks = np.abs(out[: 10 * RATE // 4800 * 4800, 0]).reshape(-1, 4800).max(axis=1)
    assert blocks.min() > 0.3
    if have >= 10 + FADE:
        assert abs(out[-1, 0] - out[0, 0]) < 0.05


def test_sound_start_past_the_end_is_refused(tmp_path):
    clip = make_clip(tmp_path / "a.mp4", 2.0, audio=True)
    assert check_audio(AudioCut(clip, 0.5)) == pytest.approx(2.0, abs=0.1)
    with pytest.raises(TerminalArtError, match="inicio menor"):
        check_audio(AudioCut(clip, 60))
    with pytest.raises(TerminalArtError):
        check_audio(AudioCut(make_clip(tmp_path / "mute.mp4", 1.5)))


# --- links ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/shorts/abc",
        "https://youtu.be/abc?t=3",
        "instagram.com/reel/abc/",
        "https://vm.tiktok.com/ZM1/",
    ],
)
def test_supported_links(url):
    assert fetch.check_link(f" {url} ").startswith("https://")


@pytest.mark.parametrize(
    "url",
    [
        "",
        "http://youtube.com/watch?v=a",
        "https://evil.com/youtube.com",
        "https://youtube.com.evil.com/a",
        "https://notyoutube.com/a",
        "https://youtube.com:8443/a",
        "https://user@youtube.com/a",
        "file:///etc/passwd",
        "https://127.0.0.1/a",
        "https://[bad",
        "--exec=calc",
    ],
)
def test_other_links_are_refused(url):
    with pytest.raises(TerminalArtError):
        fetch.check_link(url)


@pytest.mark.parametrize(
    ("output", "message"),
    [
        ("ERROR: [Instagram] x: login required", "iniciar sesión"),
        ("ERROR: [youtube] x: Sign in to confirm you're not a bot", "iniciar sesión"),
        ("ERROR: [youtube] x: This video is unavailable", "no está disponible"),
        ("[download] x does not pass filter (duration <=? 1200), skipping ..", "20 minutos"),
        ("ERROR: No video formats found!", "no lleva a un video"),
        ("boom", "No pude descargar"),
    ],
)
def test_download_errors_are_explained(output, message):
    assert message in fetch._explain(output)


def test_the_link_can_never_be_read_as_an_option(tmp_path):
    cmd = fetch._command("https://youtu.be/x", tmp_path, audio_only=True)
    assert cmd[-2:] == ["--", "https://youtu.be/x"]
    assert "--ignore-config" in cmd and not any("cookies" in c for c in cmd)


# --- brief ---------------------------------------------------------------------------------


def test_brief_refuses_links_handles_and_bad_names():
    good = fallback_brief("Olas del mar").model_dump()
    assert good["func"] == "olas" and ArtBrief(**good)
    for change in (
        {"title_es": "Mira @alguien"},
        {"body_en": "see https://x.com"},
        {"title_en": ""},
        {"func": "os.system"},
        {"subject": good["func"]},
        {"tag": "dos palabras"},
    ):
        with pytest.raises(ValueError):
            ArtBrief(**{**good, **change})


@pytest.mark.parametrize("hint", ["", "Olas del mar", "🌊", "a" * 80, "import os"])
def test_fallback_brief_is_always_valid(hint):
    assert fallback_brief(hint).names
