from __future__ import annotations

import logging
import sys
import types

import pytest
from sqlalchemy import select
from typer.testing import CliRunner

from bscode_studio import cli
from bscode_studio.config import get_settings
from bscode_studio.db.models import LocalIdea
from bscode_studio.db.session import make_engine, session_factory
from tests.conftest import fake_render

runner = CliRunner()


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("AUTHOR_ORDER", '["fake"]')
    monkeypatch.setenv("MIN_FREE_DISK_GB", "0")
    get_settings.cache_clear()
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for h in list(root.handlers):
        if h not in before:
            root.removeHandler(h)
            h.close()


def _ideas():
    s = get_settings()
    sf = session_factory(make_engine(s.studio_db_path))
    with sf() as session:
        return list(session.scalars(select(LocalIdea)))


def test_idea_add_creates_local_idea():
    res = runner.invoke(
        cli.app, ["idea", "add", "--title", "Joins en SQL", "--keywords", "sql, joins"]
    )
    assert res.exit_code == 0, res.output
    rows = _ideas()
    assert len(rows) == 1
    assert rows[0].title_hint == "Joins en SQL"
    assert rows[0].id in res.output


def test_batch_prints_created_ids(monkeypatch):
    real = cli.build_services

    def patched(settings):
        svc = real(settings)
        svc.render = fake_render
        return svc

    monkeypatch.setattr(cli, "build_services", patched)
    runner.invoke(cli.app, ["idea", "add", "--title", "Async", "--keywords", "python"])
    res = runner.invoke(cli.app, ["batch"])
    assert res.exit_code == 0, res.output
    last = res.output.strip().splitlines()[-1]
    assert len(last) == 36 and last.count("-") == 4  # draft uuid
    assert "no drafts" not in res.output


def test_serve_refuses_all_interfaces():
    res = runner.invoke(cli.app, ["serve", "--host", "0.0.0.0"])
    assert res.exit_code == 2
    assert "refusing" in res.output


def test_serve_without_panel_fails_clearly(monkeypatch):
    monkeypatch.setitem(sys.modules, "bscode_studio.web.app", None)  # forces ImportError
    res = runner.invoke(cli.app, ["serve"])
    assert res.exit_code == 1
    assert "panel not available" in res.output


def test_serve_recovers_before_starting_queue(monkeypatch):
    calls: list[str] = []

    class FakeQueue:
        def __init__(self, sf, media_dir=None):
            pass

        def recover(self):
            calls.append("recover")

        def start(self):
            calls.append("start")

        def stop(self):
            calls.append("stop")

    mod = types.ModuleType("bscode_studio.web.app")
    mod.create_app = lambda svc, queue: object()
    monkeypatch.setitem(sys.modules, "bscode_studio.web.app", mod)
    monkeypatch.setattr("bscode_studio.jobs.queue.JobQueue", FakeQueue)
    monkeypatch.setattr(
        "bscode_studio.jobs.publisher_loop.recover_publications",
        lambda svc: calls.append("recover_pubs"),
    )
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: calls.append("uvicorn"))
    res = runner.invoke(cli.app, ["serve"])
    assert res.exit_code == 0, res.output
    assert calls == ["recover", "recover_pubs", "start", "uvicorn", "stop"]


def test_handle_has_a_single_source(monkeypatch):
    monkeypatch.setenv("HANDLE", "@from_env")
    get_settings.cache_clear()
    svc = cli.build_services(get_settings())
    assert svc.settings.handle == "@from_env" and svc.brand.handle == "@from_env"
    monkeypatch.delenv("HANDLE")
    get_settings.cache_clear()
    svc = cli.build_services(get_settings())
    assert svc.settings.handle == svc.brand.handle == cli._load_brand().handle


def test_examples_sync_command(monkeypatch):
    calls = []

    class FakeExamples:
        def ensure(self):
            calls.append("ensure")

        def sync_index(self):
            calls.append("sync")
            return "abc123"

    svc = types.SimpleNamespace(examples=FakeExamples())
    monkeypatch.setattr(cli, "build_services", lambda s: svc)
    res = runner.invoke(cli.app, ["examples", "sync"])
    assert res.exit_code == 0, res.output
    assert calls == ["ensure", "sync"]
    assert "abc123" in res.output
