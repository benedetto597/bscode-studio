"""Art section: what is programmed, what went out, what failed, and the line in Hoy."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select
from test_art_panel import batch, make_panel, panel, part, text  # noqa: F401 - fixtures

from bscode_studio.art import posts
from bscode_studio.art.build import clean_copies
from bscode_studio.art.calendar import Rhythm, load_rhythm
from bscode_studio.art.intake import original_path
from bscode_studio.backup.snapshot import copy_tree
from bscode_studio.db.models import ArtAsset, ArtPost, ArtPublication
from bscode_studio.doctor import run_checks
from bscode_studio.domain.enums import PubStatus
from tests.conftest import NOW

pytestmark = pytest.mark.render


def approved(panel, batch, caption="Una obra") -> str:  # noqa: F811
    post_id = panel.post(panel.photo(batch))
    posts.set_text(panel.svc, post_id, caption, [], {})
    posts.approve_post(panel.svc, post_id)
    return post_id


def change(panel, post_id: str, network: str | None = None, **values) -> str:  # noqa: F811
    """Write on the publications of a post; returns the id of the last one."""
    with panel.svc.session_factory() as s:
        for row in s.scalars(select(ArtPublication).where(ArtPublication.post_id == post_id)):
            if network in (None, row.network.value):
                for name, value in values.items():
                    setattr(row, name, value)
                found = row.id
        s.commit()
    return found


def published(panel, post_id: str, when=NOW, **values) -> None:  # noqa: F811
    change(
        panel,
        post_id,
        status=PubStatus.published,
        url=f"https://example.com/{post_id}",
        published_at=when,
        **values,
    )


def test_calendar_groups(panel, batch):  # noqa: F811
    waiting, out, bad = (approved(panel, batch, c) for c in ("Primera", "Segunda", "Tercera"))
    published(panel, out, notice="Instagram silenció una parte")
    failed = change(
        panel, bad, "facebook", status=PubStatus.failed, attempts=3, last_error="Meta dijo <no>"
    )
    with panel.svc.session_factory() as s:
        s.get(ArtPost, waiting).moved_from = NOW
        s.commit()
    html = panel.get("/art/marca_uno")
    programmed, done, errors = (
        part(html, f"art-{n}") for n in ("scheduled", "published", "failed")
    )
    assert f'href="/art/posts/{waiting}"' in programmed and "dom 29 nov, 19:00" in programmed
    assert "Se movió de fecha porque el PC estaba apagado" in text(programmed)
    assert f'href="https://example.com/{out}"' in done and "silenció una parte" in text(done)
    assert f'href="/art/posts/{bad}"' in errors and "Meta dijo &lt;no&gt;" in errors
    assert f'hx-post="/art/publications/{failed}/retry"' in errors
    for group, others in (
        (programmed, (out, bad)),
        (done, (waiting, bad)),
        (errors, (waiting, out)),
    ):
        assert not any(other in group for other in others)
    assert "art-failed" not in panel.get("/art/marca_ia")


def test_retry_puts_it_back_in_line(panel, batch):  # noqa: F811
    bad = approved(panel, batch)
    failed = change(panel, bad, "facebook", status=PubStatus.failed, attempts=3, last_error="No")
    url = f"/art/publications/{failed}/retry"
    assert url in panel.get(f"/art/posts/{bad}")
    assert panel.send(url).headers["HX-Refresh"] == "true"
    with panel.svc.session_factory() as s:
        row = s.get(ArtPublication, failed)
        assert (row.status, row.attempts, row.last_error) == (PubStatus.pending, 0, None)
    panel.send(url, status=422)  # it is no longer failed
    panel.send("/art/publications/no/retry", status=404)
    panel.svc.settings.art_accounts = {"marca_ia": "Página IA"}
    panel.send(url, status=404)


def test_change_rhythm(panel, batch):  # noqa: F811
    post_id = approved(panel, batch)
    with panel.svc.session_factory() as s:
        before = [p.scheduled_at for p in s.scalars(select(ArtPublication))]
    form = part(panel.get("/art/marca_uno"), "art-rhythm")
    assert form.count(" checked") == 3 and 'value="19:00"' in form
    panel.send("/art/marca_uno/rhythm", {"days": ["0", "4"], "time": "12:30"})
    folder = panel.svc.settings.data_dir
    assert load_rhythm(folder, "marca_uno") == Rhythm((0, 4), "12:30")
    assert load_rhythm(folder, "marca_ia") == Rhythm()
    with panel.svc.session_factory() as s:
        assert [p.scheduled_at for p in s.scalars(select(ArtPublication))] == before
    for wrong in ({"time": "12:30"}, {"days": ["9"], "time": "12:30"}, {"days": ["x"]}):
        panel.send("/art/marca_uno/rhythm", wrong, 422)
    panel.send("/art/marca_uno/rhythm", {"days": ["0"], "time": "25:00"}, 422)
    assert load_rhythm(folder, "marca_uno") == Rhythm((0, 4), "12:30")
    draft = panel.post(panel.photo(batch))
    assert "lun 30 nov, 12:30" in text(part(panel.get(f"/art/posts/{draft}"), "art-plan"))
    assert post_id


def test_today_line(make_panel, panel, batch):  # noqa: F811
    def line() -> str:
        return text(part(panel.get("/"), "art-line"))

    assert "marca_uno" in line() and "autorizar" in line()
    for _ in range(2):
        panel.post(panel.photo(batch))
    post_id = approved(panel, batch)
    assert "2 por revisar" in line() and "próxima dom 29 nov, 19:00" in line()
    change(panel, post_id, scheduled_at=NOW + timedelta(hours=2))
    assert "próxima hoy" in line()
    change(panel, post_id, status=PubStatus.failed, last_error="No")
    assert "1 con error" in line() and "próxima" not in line()
    assert "art-line" not in make_panel({}).get("/")


def test_terminal_filter_is_called_terminal(panel):  # noqa: F811
    panel.svc.settings.art_accounts = {}
    html = panel.get("/?tipo=arte")
    assert 'href="/?tipo=arte"' in html and "Terminal" in text(html) and "Arte" not in text(html)


def test_doctor_reports_art_accounts(panel):  # noqa: F811
    checks = {c.name: c for c in run_checks(panel.svc.settings)}
    check = checks["Arte: marca_uno"]
    assert not check.ok and not check.required and "Estado" in check.detail
    assert "Arte: marca_ia" in checks


def test_backup_includes_art_originals(panel, batch, tmp_path):  # noqa: F811
    asset_id = panel.photo(batch)
    with panel.svc.session_factory() as s:
        original = original_path(panel.svc, s.get(ArtAsset, asset_id))
    settings = panel.svc.settings
    done = copy_tree(settings.data_dir, settings.secrets_dir, tmp_path / "copy", None)
    assert original.relative_to(settings.data_dir).as_posix() in done.files


def test_prepared_copies_leave_after_30_days(panel, batch):  # noqa: F811
    old, recent, half = (approved(panel, batch) for _ in range(3))
    published(panel, old, NOW - timedelta(days=31))
    published(panel, recent, NOW - timedelta(days=29))
    published(panel, half, NOW - timedelta(days=31))
    change(panel, half, "facebook", status=PubStatus.failed)
    assert clean_copies(panel.svc, NOW) == 1
    folders = {i: posts.post_dir(panel.svc, panel.row(i)) for i in (old, recent, half)}
    assert not folders[old].exists()
    assert folders[recent].is_dir() and folders[half].is_dir()
    with panel.svc.session_factory() as s:
        assert all(original_path(panel.svc, a).is_file() for a in s.scalars(select(ArtAsset)))
    assert "los originales siguen guardados" in text(panel.get(f"/art/posts/{old}"))
    assert clean_copies(panel.svc, NOW) == 0
