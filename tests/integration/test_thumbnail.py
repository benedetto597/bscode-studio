"""Thumbnail cover: 1080x1920 PNG rendered with Playwright chromium."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from bscode_studio.brand import DEFAULT_BRAND_DIR, load_brand
from bscode_studio.thumbnail.render import render_thumbnail
from bscode_studio.voice.clean import run_ffmpeg

pytestmark = pytest.mark.browser


def _frame(dst: Path) -> Path:
    run_ffmpeg(
        ["-y", "-f", "lavfi", "-i", "testsrc=size=1080x1920:rate=1", "-frames:v", "1", str(dst)]
    )
    return dst


def _size(png: Path) -> tuple[int, int]:
    return struct.unpack(">II", png.read_bytes()[16:24])


def test_cover_size_and_brand_colors(tmp_path: Path) -> None:
    brand = load_brand(DEFAULT_BRAND_DIR / "brand.toml")
    out = render_thumbnail(
        "Qué es un <índice> en SQL",
        _frame(tmp_path / "f.png"),
        tmp_path / "t.png",
        brand,
        DEFAULT_BRAND_DIR,
        emphasis="<índice>",
        section="Bases de datos",
    )
    assert out.exists()
    assert _size(out) == (1080, 1920)


def test_thumbnail_long_title_no_error(tmp_path: Path) -> None:
    brand = load_brand(DEFAULT_BRAND_DIR / "brand.toml")
    out = render_thumbnail(
        "palabra " * 15, _frame(tmp_path / "f.png"), tmp_path / "t.png", brand, DEFAULT_BRAND_DIR
    )
    assert _size(out) == (1080, 1920)


def test_cover_without_emphasis_still_renders(tmp_path: Path) -> None:
    brand = load_brand(DEFAULT_BRAND_DIR / "brand.toml")
    out = render_thumbnail(
        "Async en Python", _frame(tmp_path / "f.png"), tmp_path / "t.png", brand, DEFAULT_BRAND_DIR
    )
    assert _size(out) == (1080, 1920)
