from __future__ import annotations

import logging
from datetime import UTC, datetime

import pytest
import respx
from sqlalchemy import select
from typer.testing import CliRunner

from bscode_studio import cli
from bscode_studio.config import get_settings
from bscode_studio.db.models import SocialMetric
from bscode_studio.db.session import make_engine, session_factory
from tests.metrics_support import FakeInstagram, graph_error, ig_token, mock_instagram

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


def _rows() -> list[SocialMetric]:
    engine = make_engine(get_settings().studio_db_path)
    with session_factory(engine)() as session:
        rows = list(session.scalars(select(SocialMetric)))
    engine.dispose()
    return rows


def _connect(fake: FakeInstagram, key: str = "bscode") -> None:
    # The CLI uses the real clock: keep the token young and unexpired.
    ig_token(
        get_settings().secrets_dir,
        key,
        fake.token,
        fake.user_id,
        expires_at=None,
        refreshed_at=datetime.now(UTC),
    )


def test_collect_with_nothing_connected():
    res = runner.invoke(cli.app, ["metrics", "collect"])
    assert res.exit_code == 0, res.output
    for key in ("bscode", "marca_uno", "marca_ia", "personal", "bscode_fb"):
        assert any(line.startswith(f"{key} ") for line in res.output.splitlines()), key
    assert "not_connected" in res.output


def test_collect_is_repeatable():
    fake = FakeInstagram()
    _connect(fake)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, fake)
        first = runner.invoke(cli.app, ["metrics", "collect", "--account", "bscode"])
        count = len(_rows())
        second = runner.invoke(cli.app, ["metrics", "collect", "--account", "bscode"])
    assert first.exit_code == 0 and second.exit_code == 0, second.output
    assert "bscode instagram ok" in second.output
    assert "marca_uno" not in second.output
    assert count == 3 and len(_rows()) == 3


def test_collect_failure_exits_1():
    fake = FakeInstagram()
    fake.reject = lambda kind, p: graph_error(2, 500)
    _connect(fake)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, fake)
        res = runner.invoke(cli.app, ["metrics", "collect"])
    assert res.exit_code == 1
    assert "bscode instagram error" in res.output


def test_collect_unknown_account_exits_2():
    res = runner.invoke(cli.app, ["metrics", "collect", "--account", "nadie"])
    assert res.exit_code == 2


def test_batch_collects_metrics_and_ends_with_its_own_output():
    fake = FakeInstagram()
    _connect(fake)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, fake)
        res = runner.invoke(cli.app, ["batch"])
    assert res.exit_code == 0, res.output
    assert res.output.strip().splitlines()[-1] == "no drafts created"
    assert len(_rows()) == 3


def test_batch_setup_failure_still_collects(monkeypatch):
    def broken(settings):
        raise RuntimeError("no author")

    monkeypatch.setattr(cli, "build_services", broken)
    fake = FakeInstagram()
    _connect(fake)
    with respx.mock(assert_all_called=False) as router:
        mock_instagram(router, fake)
        res = runner.invoke(cli.app, ["batch"])
    assert res.exit_code == 1 and "batch setup failed" in res.output
    assert len(_rows()) == 3


def test_a_broken_collection_never_changes_the_batch_result(monkeypatch):
    from bscode_studio.metrics import collect

    def boom(*args, **kwargs):
        raise RuntimeError("metrics broke")

    monkeypatch.setattr(collect, "collect_all", boom)
    res = runner.invoke(cli.app, ["batch"])
    assert res.exit_code == 0, res.output
    assert "no drafts created" in res.output
