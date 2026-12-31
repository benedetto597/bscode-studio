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


# --- Meta publishers wiring ------------------------------------------------------------


def _write_meta_token(settings) -> None:
    from bscode_studio.publish.meta_auth import TOKEN_FILE
    from bscode_studio.publish.token_store import save_json_atomic

    settings.secrets_dir.mkdir(parents=True, exist_ok=True)
    save_json_atomic(
        settings.secrets_dir / TOKEN_FILE,
        {
            "page_id": "1",
            "page_name": "BSCode",
            "page_token": "fake-page-token",
            "ig_user_id": "2",
            "ig_username": "bscode.dev",
        },
    )


def test_meta_flags_off_keep_manual(monkeypatch):
    from bscode_studio.domain.enums import Platform
    from bscode_studio.publish.manual import ManualPublisher

    get_settings.cache_clear()
    settings = get_settings()
    _write_meta_token(settings)
    svc = cli.build_services(settings)
    assert isinstance(svc.publishers[Platform.instagram], ManualPublisher)
    assert isinstance(svc.publishers[Platform.facebook], ManualPublisher)


def test_meta_flags_on_with_token_use_api_publishers(monkeypatch):
    from bscode_studio.domain.enums import Platform
    from bscode_studio.publish.facebook import FacebookReelsPublisher
    from bscode_studio.publish.instagram import InstagramReelsPublisher

    monkeypatch.setenv("ENABLE_INSTAGRAM", "true")
    monkeypatch.setenv("ENABLE_FACEBOOK", "true")
    get_settings.cache_clear()
    settings = get_settings()
    _write_meta_token(settings)
    svc = cli.build_services(settings)
    assert isinstance(svc.publishers[Platform.instagram], InstagramReelsPublisher)
    assert isinstance(svc.publishers[Platform.facebook], FacebookReelsPublisher)


def test_meta_flags_on_without_token_fall_back_with_warning(monkeypatch, caplog):
    from bscode_studio.domain.enums import Platform
    from bscode_studio.publish.manual import ManualPublisher

    monkeypatch.setenv("ENABLE_INSTAGRAM", "true")
    monkeypatch.setenv("ENABLE_FACEBOOK", "true")
    get_settings.cache_clear()
    with caplog.at_level(logging.WARNING):
        svc = cli.build_services(get_settings())
    assert isinstance(svc.publishers[Platform.instagram], ManualPublisher)
    assert isinstance(svc.publishers[Platform.facebook], ManualPublisher)
    text = caplog.text
    assert "Instagram: ENABLE_INSTAGRAM=true pero Meta no está conectado" in text
    assert "Facebook: ENABLE_FACEBOOK=true pero Meta no está conectado" in text


def test_meta_client_factory_loads_token_per_call_and_maps_missing(monkeypatch):
    from bscode_studio.publish.base import PublishError

    get_settings.cache_clear()
    settings = get_settings()
    factory = cli._meta_client_factory(settings)
    with pytest.raises(PublishError) as exc:
        factory()
    assert exc.value.retryable is False
    assert "Meta no conectado" in str(exc.value)
    _write_meta_token(settings)  # connecting later needs no restart for the factory
    client, token = factory()
    assert token.page_name == "BSCode" and client is not None


def test_meta_revoked_token_falls_back_to_manual_with_warning(monkeypatch, caplog):
    from bscode_studio.domain.enums import Platform
    from bscode_studio.publish.manual import ManualPublisher
    from bscode_studio.publish.meta_auth import mark_meta_revoked

    monkeypatch.setenv("ENABLE_INSTAGRAM", "true")
    monkeypatch.setenv("ENABLE_FACEBOOK", "true")
    get_settings.cache_clear()
    settings = get_settings()
    _write_meta_token(settings)
    mark_meta_revoked(settings.secrets_dir)
    with caplog.at_level(logging.WARNING):
        svc = cli.build_services(settings)
    assert isinstance(svc.publishers[Platform.instagram], ManualPublisher)
    assert isinstance(svc.publishers[Platform.facebook], ManualPublisher)
    assert "reconecta" in caplog.text


def test_meta_instagram_without_ig_account_falls_back_but_facebook_stays_api(monkeypatch, caplog):
    from bscode_studio.domain.enums import Platform
    from bscode_studio.publish.facebook import FacebookReelsPublisher
    from bscode_studio.publish.manual import ManualPublisher
    from bscode_studio.publish.meta_auth import TOKEN_FILE
    from bscode_studio.publish.token_store import save_json_atomic

    monkeypatch.setenv("ENABLE_INSTAGRAM", "true")
    monkeypatch.setenv("ENABLE_FACEBOOK", "true")
    get_settings.cache_clear()
    settings = get_settings()
    settings.secrets_dir.mkdir(parents=True, exist_ok=True)
    save_json_atomic(
        settings.secrets_dir / TOKEN_FILE,
        {"page_id": "1", "page_name": "BSCode", "page_token": "T", "ig_user_id": None},
    )
    with caplog.at_level(logging.WARNING):
        svc = cli.build_services(settings)
    assert isinstance(svc.publishers[Platform.instagram], ManualPublisher)
    assert isinstance(svc.publishers[Platform.facebook], FacebookReelsPublisher)
    assert "Instagram Business" in caplog.text


# --- TikTok publisher wiring -------------------------------------------------


def _write_tiktok_token(settings) -> None:
    from bscode_studio.publish.tiktok_auth import TOKEN_FILE
    from bscode_studio.publish.token_store import save_json_atomic

    settings.secrets_dir.mkdir(parents=True, exist_ok=True)
    save_json_atomic(
        settings.secrets_dir / TOKEN_FILE,
        {
            "access_token": "fake-tt-access",
            "refresh_token": "fake-tt-refresh",
            "open_id": "fake-open-id",
            "scope": "user.info.basic,video.upload",
            "expires_at": "2027-01-01T00:00:00+00:00",
            "refresh_expires_at": "2028-01-01T00:00:00+00:00",
        },
    )


def test_tiktok_flag_off_keeps_manual():
    from bscode_studio.domain.enums import Platform
    from bscode_studio.publish.manual import ManualPublisher

    get_settings.cache_clear()
    settings = get_settings()
    _write_tiktok_token(settings)
    svc = cli.build_services(settings)
    assert isinstance(svc.publishers[Platform.tiktok], ManualPublisher)


def test_tiktok_flag_on_with_token_uses_api_publisher(monkeypatch):
    from bscode_studio.domain.enums import Platform
    from bscode_studio.publish.tiktok import TikTokInboxPublisher

    monkeypatch.setenv("ENABLE_TIKTOK", "true")
    get_settings.cache_clear()
    settings = get_settings()
    _write_tiktok_token(settings)
    svc = cli.build_services(settings)
    assert isinstance(svc.publishers[Platform.tiktok], TikTokInboxPublisher)


def test_tiktok_flag_on_without_token_falls_back_with_warning(monkeypatch, caplog):
    from bscode_studio.domain.enums import Platform
    from bscode_studio.publish.manual import ManualPublisher

    monkeypatch.setenv("ENABLE_TIKTOK", "true")
    get_settings.cache_clear()
    with caplog.at_level(logging.WARNING):
        svc = cli.build_services(get_settings())
    assert isinstance(svc.publishers[Platform.tiktok], ManualPublisher)
    assert "TikTok: ENABLE_TIKTOK=true pero TikTok no está conectado" in caplog.text


def test_tiktok_revoked_token_falls_back_to_manual_with_warning(monkeypatch, caplog):
    from bscode_studio.domain.enums import Platform
    from bscode_studio.publish.manual import ManualPublisher
    from bscode_studio.publish.tiktok_auth import mark_tiktok_revoked

    monkeypatch.setenv("ENABLE_TIKTOK", "true")
    get_settings.cache_clear()
    settings = get_settings()
    _write_tiktok_token(settings)
    mark_tiktok_revoked(settings.secrets_dir)
    with caplog.at_level(logging.WARNING):
        svc = cli.build_services(settings)
    assert isinstance(svc.publishers[Platform.tiktok], ManualPublisher)
    assert "reconecta" in caplog.text


def test_refresh_publishers_switches_tiktok_to_api_without_restart(monkeypatch):
    from bscode_studio.domain.enums import Platform
    from bscode_studio.publish.manual import ManualPublisher
    from bscode_studio.publish.tiktok import TikTokInboxPublisher

    monkeypatch.setenv("ENABLE_TIKTOK", "true")
    get_settings.cache_clear()
    settings = get_settings()
    svc = cli.build_services(settings)
    assert isinstance(svc.publishers[Platform.tiktok], ManualPublisher)
    _write_tiktok_token(settings)  # what the OAuth callback does
    svc.refresh_publishers(Platform.tiktok)
    assert isinstance(svc.publishers[Platform.tiktok], TikTokInboxPublisher)


def test_draft_rerender_needs_one_target():
    res = runner.invoke(cli.app, ["draft", "rerender"])
    assert res.exit_code == 2
    res = runner.invoke(cli.app, ["draft", "rerender", "abc", "--all-open"])
    assert res.exit_code == 2


def test_draft_rerender_all_open_prints_each_result(monkeypatch):
    import bscode_studio.pipeline.rerender as rr

    monkeypatch.setattr(cli, "build_services", lambda s: object())
    monkeypatch.setattr(rr, "open_draft_ids", lambda svc: ["d1", "d2", "d3"])
    results = {"d1": "preview", "d2": "final"}

    def fake(svc, draft_id):
        if draft_id == "d3":
            raise RuntimeError("boom")
        return results[draft_id]

    monkeypatch.setattr(rr, "rerender_draft", fake)
    res = runner.invoke(cli.app, ["draft", "rerender", "--all-open"])
    assert res.exit_code == 1
    assert res.output.splitlines() == ["d1 preview", "d2 final", "d3 error: boom"]


def test_draft_lyrics_reports_a_render_error_without_a_traceback(monkeypatch):
    import bscode_studio.pipeline.lyrics as pl
    from bscode_studio.render.engine import RenderError

    def killed(svc, req):
        raise RenderError("render timeout after 600s")

    monkeypatch.setattr(cli, "build_services", lambda s: object())
    monkeypatch.setattr(pl, "import_lyrics", killed)
    res = runner.invoke(cli.app, ["draft", "lyrics", "--artist", "A", "--title", "T"])
    assert res.exit_code == 1
    assert "lyrics failed: render timeout after 600s" in res.output
    assert isinstance(res.exception, SystemExit)


# --- art loop --------------------------------------------------------------------------


def _serve(monkeypatch, tmp_path, accounts: str):
    """Run ``serve`` with a pretend web server; returns the threads and jobs it left working."""
    import threading

    seen: dict[str, list] = {"threads": [], "jobs": [], "prepared": []}

    class FakeQueue:
        def __init__(self, sf, media_dir=None):
            pass

        def recover(self):
            pass

        start = stop = recover

        def submit(self, kind, draft_id, fn):
            seen["jobs"].append((kind, draft_id))
            fn()

    mod = types.ModuleType("bscode_studio.web.app")
    mod.create_app = lambda svc, queue: object()
    monkeypatch.setitem(sys.modules, "bscode_studio.web.app", mod)
    monkeypatch.setattr("bscode_studio.jobs.queue.JobQueue", FakeQueue)
    monkeypatch.setattr("bscode_studio.jobs.publisher_loop.recover_publications", lambda svc: 0)
    monkeypatch.setattr("bscode_studio.art.runner.recover_art", lambda svc: ["p1", "p2"])
    monkeypatch.setattr(
        "bscode_studio.art.posts.prepare_post", lambda svc, i, **k: seen["prepared"].append(i)
    )
    monkeypatch.setattr(
        "uvicorn.run",
        lambda *a, **k: seen["threads"].extend(t.name for t in threading.enumerate()),
    )
    monkeypatch.setenv("ART_ACCOUNTS", accounts)
    get_settings.cache_clear()
    res = runner.invoke(cli.app, ["serve"])
    assert res.exit_code == 0, res.output
    return seen


def test_serve_starts_the_art_loop_only_with_accounts(monkeypatch, tmp_path):
    seen = _serve(monkeypatch, tmp_path, '{"marca_uno": "Marca Uno"}')
    assert "art-loop" in seen["threads"] and "publisher-loop" in seen["threads"]
    assert seen["jobs"] == [("art", None), ("art", None)] and seen["prepared"] == ["p1", "p2"]


def test_serve_without_art_accounts_is_as_before(monkeypatch, tmp_path):
    seen = _serve(monkeypatch, tmp_path, "{}")
    assert "publisher-loop" in seen["threads"] and seen["jobs"] == []
