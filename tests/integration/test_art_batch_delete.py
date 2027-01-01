"""Deleting a batch: all of it goes, nothing of the others, and never while it is going out."""

from __future__ import annotations

import html as html_lib
import re

import pytest
from sqlalchemy import func, select
from test_art_panel import batch, make_panel, panel, text  # noqa: F401 - fixtures
from test_art_plans import Claude, quick  # noqa: F401 - fixtures

from bscode_studio.art import posts
from bscode_studio.art.intake import batch_dir, create_batch
from bscode_studio.authoring.chain import ChainAuthor
from bscode_studio.db.models import (
    ArtAsset,
    ArtBatch,
    ArtPlan,
    ArtPost,
    ArtPostItem,
    ArtPublication,
    Job,
)
from bscode_studio.domain.enums import JobStatus, Platform, PubStatus
from tests.art_support import saved_plan

pytestmark = pytest.mark.render
TABLES = (ArtBatch, ArtAsset, ArtPlan, ArtPost, ArtPostItem, ArtPublication)


def rows(panel) -> dict[str, int]:  # noqa: F811
    with panel.svc.session_factory() as s:
        return {t.__tablename__: s.scalar(select(func.count()).select_from(t)) for t in TABLES}


def approved(panel, *pieces: str) -> str:  # noqa: F811
    post_id = panel.post(*pieces)
    posts.set_text(panel.svc, post_id, "Una obra", [], {})
    posts.approve_post(panel.svc, post_id)
    return post_id


def set_status(panel, post_id: str, network: Platform, status: PubStatus) -> None:  # noqa: F811
    with panel.svc.session_factory() as s:
        query = select(ArtPublication).where(ArtPublication.post_id == post_id)
        next(p for p in s.scalars(query) if p.network is network).status = status
        s.commit()


def question(html: str, batch: str) -> str:  # noqa: F811
    """What the delete button of that batch asks."""
    button = next(
        b
        for b in re.findall(r"<button[^>]*>", html, re.DOTALL)
        if f'hx-post="/art/batches/{batch}/delete"' in b
    )
    assert "data-confirm-danger" in button
    return html_lib.unescape(re.search(r'data-confirm="([^"]+)"', button).group(1))


def test_everything_of_the_batch_goes_and_the_others_stay(panel, batch):  # noqa: F811
    other = create_batch(panel.svc, "marca_uno", "otra")
    kept = approved(panel, panel.photo(other))
    before = rows(panel)
    approved(panel, panel.photo(batch), panel.photo(batch))
    panel.post(panel.video(batch))
    saved_plan(panel.svc, batch, [])
    answer = panel.send(f"/art/batches/{batch}/delete")
    assert answer.headers["HX-Redirect"] == "/art/marca_uno"
    assert rows(panel) == before | {"art_batches": 1}
    assert not batch_dir(panel.svc, batch).exists() and batch_dir(panel.svc, other).is_dir()
    assert panel.row(kept) is not None
    panel.get(f"/art/batches/{batch}", 404)
    panel.send(f"/art/batches/{batch}/delete", status=404)
    assert f"/art/batches/{batch}" not in panel.get("/art/marca_uno")


def test_what_was_published_does_not_stop_it(panel, batch):  # noqa: F811
    post_id = approved(panel, panel.photo(batch))
    set_status(panel, post_id, Platform.instagram, PubStatus.published)
    set_status(panel, post_id, Platform.facebook, PubStatus.failed)
    ask = question(panel.get(f"/art/batches/{batch}"), batch)
    assert "Lo ya publicado sigue en Instagram y Facebook" in ask
    panel.send(f"/art/batches/{batch}/delete")
    assert set(rows(panel).values()) == {0}


def test_it_waits_for_what_is_going_out(panel, batch):  # noqa: F811
    post_id = approved(panel, panel.photo(batch))
    set_status(panel, post_id, Platform.facebook, PubStatus.publishing)
    before = rows(panel)
    answer = panel.send(f"/art/batches/{batch}/delete", status=422)
    assert "Se está publicando ahora: elimina el lote cuando termine" in text(answer.text)
    assert rows(panel) == before and batch_dir(panel.svc, batch).is_dir()


@pytest.mark.parametrize("when", ["before", "during"])
def test_the_jobs_of_a_deleted_batch_leave_nothing(panel, batch, quick, when):  # noqa: F811
    panel.photo(batch)
    panel.video(batch)
    author = Claude()
    panel.svc.author = ChainAuthor([author])
    url = f"/art/batches/{batch}"
    panel.send(f"{url}/proposals")
    if when == "before":
        panel.send(f"{url}/posts", {"mode": "each"})
        panel.send(f"{url}/delete")
    else:
        author.before = lambda: panel.send(f"{url}/delete")
    panel.work()
    with panel.svc.session_factory() as s:
        assert {j.status for j in s.scalars(select(Job))} == {JobStatus.done}
    assert set(rows(panel).values()) == {0} and not batch_dir(panel.svc, batch).exists()


def test_deleting_while_the_copies_are_made_leaves_nothing(panel, batch, monkeypatch):  # noqa: F811
    from bscode_studio.art import posts as module

    real = module.fit_photo

    def slow(*args, **kwargs):
        if batch_dir(panel.svc, batch).is_dir():
            panel.send(f"/art/batches/{batch}/delete")
        return real(*args, **kwargs)

    monkeypatch.setattr(module, "fit_photo", slow)
    panel.photo(batch)
    panel.send(f"/art/batches/{batch}/posts", {"mode": "each"})
    panel.work()
    assert set(rows(panel).values()) == {0} and not batch_dir(panel.svc, batch).exists()


def test_the_question_says_what_goes(panel, batch):  # noqa: F811
    url = f"/art/batches/{batch}"
    first = panel.photo(batch)
    for html in (panel.get(url), panel.get("/art/marca_uno")):
        ask = question(html, batch)
        assert ask == (
            "¿Eliminar «retrato, acuarela 23x30»? Se borra 1 pieza del panel. No se puede deshacer."
        )
    approved(panel, first)
    panel.post(panel.photo(batch))
    assert question(panel.get(url), batch) == (
        "¿Eliminar «retrato, acuarela 23x30»? Se borran 2 piezas y 2 publicaciones del panel;"
        " 1 está programada y ya no saldrá. No se puede deshacer."
    )


def test_an_empty_batch_can_go_too(panel):  # noqa: F811
    empty = create_batch(panel.svc, "marca_uno", "")
    ask = question(panel.get(f"/art/batches/{empty}"), empty)
    assert ask.startswith("¿Eliminar «Lote del ") and "No se puede deshacer" in ask
    panel.send(f"/art/batches/{empty}/delete")
    assert rows(panel)["art_batches"] == 0
