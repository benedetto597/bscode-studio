from __future__ import annotations

import os
from functools import partial

from bscode_studio.config import Settings
from bscode_studio.thumbnail.render import apply_browsers_path, render_thumbnail


def test_sets_env_when_unset(tmp_path, monkeypatch):
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "")  # so that it is put back at the end
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH")
    apply_browsers_path(tmp_path / "pw")
    assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == str(tmp_path / "pw")


def test_keeps_user_env(tmp_path, monkeypatch):
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "custom")
    apply_browsers_path(tmp_path / "pw")
    assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == "custom"


def test_none_is_noop(monkeypatch):
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    apply_browsers_path(None)
    assert "PLAYWRIGHT_BROWSERS_PATH" not in os.environ


def test_services_thumbnail_carries_browsers_path(tmp_path, monkeypatch):
    from bscode_studio import cli

    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    monkeypatch.setenv("AUTHOR_ORDER", '["fake"]')
    svc = cli.build_services(Settings(_env_file=None, BSCODE_DATA_DIR=str(tmp_path)))
    assert isinstance(svc.thumbnail, partial)
    assert svc.thumbnail.func is render_thumbnail
    assert svc.thumbnail.keywords["browsers_path"] == tmp_path / "ms-playwright"
