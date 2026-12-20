"""Chromium may only read the staged scene folder: no network, no other local file."""

from __future__ import annotations

from pathlib import Path

import pytest

from bscode_studio.render.html.capture import staged_url


@pytest.fixture
def root(tmp_path: Path) -> Path:
    stage = tmp_path / "stage"
    (stage / "fonts").mkdir(parents=True)
    (stage / "index.html").write_text("x", encoding="utf-8")
    (stage / "fonts" / "Inter.ttf").write_bytes(b"x")
    (tmp_path / "secret.jpg").write_bytes(b"x")
    return stage


def test_staged_files_are_allowed(root):
    assert staged_url((root / "index.html").as_uri(), root)
    assert staged_url((root / "fonts" / "Inter.ttf").as_uri(), root)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/x.png",
        "http://127.0.0.1:8000/",
        "data:text/html,hi",
        "file:///C:/Windows/win.ini",
    ],
)
def test_everything_else_is_blocked(root, url):
    assert not staged_url(url, root)


def test_files_outside_the_stage_are_blocked(root):
    assert not staged_url((root.parent / "secret.jpg").as_uri(), root)
    assert not staged_url((root / "index.html").as_uri() + "/../../secret.jpg", root)
