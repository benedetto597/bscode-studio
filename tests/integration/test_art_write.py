"""Every way of making a post comes with its text and hashtags already written."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select
from test_art_panel import batch, make_panel, panel, part, text  # noqa: F401 - fixtures
from test_art_plans import TOGETHER, Claude, quick  # noqa: F401 - fixtures

from bscode_studio.art import posts, write
from bscode_studio.art.intake import batch_assets, create_batch
from bscode_studio.art.look import Look, Shot
from bscode_studio.authoring.base import AuthorError
from bscode_studio.authoring.chain import ChainAuthor
from bscode_studio.db.models import ArtPost
from bscode_studio.domain.enums import ArtState

pytestmark = pytest.mark.render
WRITING = "Escribiendo el texto"


class Writer(Claude):
    """Shares out batches like ``Claude`` and writes the text of one post."""

    def __init__(self) -> None:
        super().__init__()
        self.text = {"caption": "  De la línea al color  ", "hashtags": ["Retrato", "#arte"]}
        self.written: list[tuple[str, int]] = []

    def answer(self, prompt, schema, images=()):
        if "options" in schema["properties"]:
            return super().answer(prompt, schema, images)
        self.written.append((prompt, len(images)))
        if self.before:
            self.before()
        if self.text is None:
            raise AuthorError("sin cuota")
        shown = schema["properties"]["alts"]["items"]["properties"]["piece"]["enum"]
        return self.text | {"alts": [{"piece": n, "alt": f"Alt {n}"} for n in shown]}


@pytest.fixture
def claude(panel, quick, monkeypatch) -> Writer:  # noqa: F811
    def look(svc, assets):
        return Look([b"sheet"], [Shot(n, None, 0, 90) for n, _ in assets])

    monkeypatch.setattr(write, "batch_look", look)
    author = Writer()
    panel.svc.author = ChainAuthor([author])
    return author


@pytest.fixture
def full(panel, batch, claude) -> str:  # noqa: F811
    """Five clips and three photos."""
    for _ in range(5):
        panel.video(batch, 4.0)
    for _ in range(3):
        panel.photo(batch)
    return batch


def proposed(panel, batch: str) -> None:  # noqa: F811
    panel.send(f"/art/batches/{batch}/proposals")
    panel.work()


def make(panel, batch: str, mode: str, *numbers: int) -> list[ArtPost]:  # noqa: F811
    with panel.svc.session_factory() as s:
        ids = [a.id for a in batch_assets(s, batch)]
    data = {"mode": mode, "asset": [ids[n - 1] for n in numbers]}
    panel.send(f"/art/batches/{batch}/posts", data)
    return made(panel, batch)


def made(panel, batch: str) -> list[ArtPost]:  # noqa: F811
    with panel.svc.session_factory() as s:
        query = select(ArtPost).where(ArtPost.batch_id == batch).order_by(ArtPost.created_at)
        return list(s.scalars(query))


def alts(panel, post_id: str) -> list[str]:  # noqa: F811
    with panel.svc.session_factory() as s:
        return [i.alt_text for i, _ in posts.load_pieces(s, post_id)]


# --- what the proposal already wrote ------


def test_one_per_piece_uses_the_texts_of_the_proposal(panel, full, claude):  # noqa: F811
    proposed(panel, full)
    found = make(panel, full, "each")
    assert [p.caption for p in found] == [f"Pieza {n}" for n in range(1, 9)]
    assert all(p.hashtags == ["#arte"] and p.writing_at is None for p in found)
    assert alts(panel, found[5].id) == ["Alt 6"] and alts(panel, found[0].id) == [""]
    panel.work()
    assert claude.written == []  # nothing else to ask


def test_the_same_pieces_get_the_text_of_their_option(panel, full, claude):  # noqa: F811
    proposed(panel, full)
    (edit,) = make(panel, full, "edit", 1, 2, 4, 5)
    assert edit.caption == TOGETHER["posts"][0]["caption"] and edit.writing_at is None
    *_, join = make(panel, full, "one", 6, 7, 8)
    assert join.caption == TOGETHER["posts"][1]["caption"]
    assert alts(panel, join.id) == ["Alt 6", "Alt 7", "Alt 8"] and claude.written == []


# --- what has to be written ------


def test_other_pieces_get_their_own_text(panel, full, claude):  # noqa: F811
    proposed(panel, full)
    (join,) = make(panel, full, "one", 6, 7)
    assert join.writing_at is not None and join.caption == ""
    page = panel.get(f"/art/posts/{join.id}")
    for html in (part(page, "art-text"), panel.get(f"/art/posts/{join.id}/text")):
        assert WRITING in text(html) and "every 2s" in html and "<textarea" not in html
    panel.work()
    (join,) = made(panel, full)
    assert (join.caption, join.hashtags) == ("De la línea al color", ["#retrato", "#arte"])
    assert join.writing_at is None and join.state is ArtState.ready
    assert alts(panel, join.id) == ["Alt 6", "Alt 7"]
    ((prompt, sheets),) = claude.written
    assert "retrato, acuarela 23x30" in prompt and sheets == 1
    html = panel.get(f"/art/posts/{join.id}/text")
    assert "De la línea al color" in html and "#retrato" in html and "every 2s" not in html


def test_a_reel_of_photos_is_written_as_a_video(panel, full, claude):  # noqa: F811
    make(panel, full, "edit", 6, 7)
    panel.work()
    ((prompt, _),) = claude.written
    kind = next(line for line in prompt.splitlines() if line.startswith("Post kind:")).lower()
    assert "reel" in kind and "camera" in kind and "photo" in kind and "swipe" in kind
    (reel,) = made(panel, full)
    assert reel.caption == "De la línea al color" and alts(panel, reel.id) == ["Alt 6", "Alt 7"]


def test_an_edit_gets_its_text_before_its_song(panel, full, claude):  # noqa: F811
    (edit,) = make(panel, full, "edit", 1, 2, 3)
    panel.work()
    (edit,) = made(panel, full)
    assert edit.caption == "De la línea al color" and edit.state is ArtState.draft


def test_it_does_not_invent_what_the_note_does_not_say(panel, claude):  # noqa: F811
    plain = create_batch(panel.svc, "marca_uno", "Retrato de Ana")
    panel.photo(plain)
    panel.photo(plain)
    claude.text = {"caption": "Mírala. Óleo de 30x40.", "hashtags": ["oleo", "arte"]}
    make(panel, plain, "one", 1, 2)
    panel.work()
    (join,) = made(panel, plain)
    assert (join.caption, join.hashtags) == ("Mírala.", ["#arte"])


def test_without_claude_there_is_still_a_text(panel, full, claude):  # noqa: F811
    proposed(panel, full)
    claude.text = None
    make(panel, full, "one", 7, 8)
    panel.work()
    (join,) = made(panel, full)
    assert (join.caption, join.hashtags) == ("Pieza 7", ["#arte"])  # its first piece
    assert join.writing_at is None and join.state is ArtState.ready


@pytest.mark.parametrize(
    "note, caption",
    [("Retrato de Ana", "Retrato de Ana"), ("", "Un poco de lo que estoy creando 🎨")],
)
def test_without_claude_or_a_proposal_it_uses_the_note(panel, claude, note, caption):  # noqa: F811
    claude.text = None
    plain = create_batch(panel.svc, "marca_uno", note)
    panel.photo(plain)
    make(panel, plain, "each")
    panel.work()
    (only,) = made(panel, plain)
    assert (only.caption, only.hashtags) == (caption, ["#arte", "#art", "#artista"])


def test_what_he_writes_meanwhile_wins(panel, full, claude):  # noqa: F811
    (join,) = make(panel, full, "one", 6, 7)
    claude.before = lambda: posts.set_text(panel.svc, join.id, "Mi texto", ["#mio"], {})
    panel.work()
    (join,) = made(panel, full)
    assert (join.caption, join.hashtags, join.writing_at) == ("Mi texto", ["#mio"], None)


def test_a_writing_that_was_cut_short_lets_him_ask_again(panel, full, claude):  # noqa: F811
    (join,) = make(panel, full, "one", 6, 7)
    with panel.svc.session_factory() as s:  # the panel was restarted in the middle
        s.get(ArtPost, join.id).writing_at -= timedelta(minutes=10)
        s.commit()
    html = panel.get(f"/art/posts/{join.id}/text")
    assert "<textarea" in html and "every 2s" not in html and "Sugerir texto" in text(html)
    answer = panel.send(f"/art/posts/{join.id}/suggest").text
    assert WRITING in text(answer) and "every 2s" in answer
    panel.work()
    assert made(panel, full)[0].caption == "De la línea al color"
    html = panel.get(f"/art/posts/{join.id}/text")
    assert "Sugerir texto" not in text(html)  # only when there is nothing to lose
    refused = panel.send(f"/art/posts/{join.id}/suggest", status=422)
    assert "Esta publicación ya tiene texto" in text(refused.text)


def test_a_deleted_post_is_not_written(panel, full, claude):  # noqa: F811
    (join,) = make(panel, full, "one", 6, 7)
    claude.before = lambda: posts.delete_post(panel.svc, join.id)
    panel.work()
    assert made(panel, full) == []
    assert full in panel.get(f"/art/batches/{full}")
