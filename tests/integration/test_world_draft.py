"""A draft whose video is one 3D world written by Claude: made, corrected, changed or replaced."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from test_ai_draft_pipeline import Author as PictureAuthor
from test_ai_draft_pipeline import Maker, Render, _draft

from bscode_studio.authoring.base import AuthorError
from bscode_studio.domain.enums import DraftState
from bscode_studio.jobs.queue import JobQueue
from bscode_studio.pipeline.ai_draft import create_ai_draft
from bscode_studio.pipeline.batch import author_existing, regenerate
from bscode_studio.pipeline.visual_edits import redo_visual, remove_visual, replace_visual
from bscode_studio.pipeline.visuals import visual_notes
from bscode_studio.visuals.spec import Engine, VisualError
from bscode_studio.visuals.store import load_visuals
from bscode_studio.web import app as web_app
from bscode_studio.world.make import WorldMaker
from bscode_studio.world.schema import World
from bscode_studio.world.stills import WorldStills
from bscode_studio.world.store import load_world

CLAUDE = frozenset({Engine.claude})
ALL = frozenset(Engine)
BASE = "http://127.0.0.1"


def a_world(beats, model="server") -> World:
    shots = [
        {"beat_id": b.id, "look": ["a"], "actions": [{"do": "glow", "who": "a"}]} for b in beats
    ]
    things = [{"id": "a", "model": model, "at": [0, 0]}]
    return World.model_validate({"things": things, "shots": shots})


class Author(PictureAuthor):
    """Writes a server; when it looks at the frames, a laptop (or whatever the test says)."""

    def __init__(self, first="server", better="laptop"):
        super().__init__()
        self.first, self.better, self.requests, self.seen = first, better, [], []

    def write_world(self, sb, beats, check, error=None, canvas=None):
        if self.first is None:
            raise AuthorError("claude timed out")
        world = a_world(beats, self.first)
        assert check(world) == []
        return world

    def review_world(self, sb, beats, world, sheet, check, problems, request=None, error=None):
        assert sheet.startswith(b"\xff\xd8")
        self.requests.append(request)
        self.seen.append(problems)
        if self.better == "fails":
            raise AuthorError("claude timed out")
        return a_world(beats, self.better) if self.better else None


class Photographer:
    """One flat picture per scene. ``problems``: what it finds wrong with each model."""

    def __init__(self, **problems):
        self.problems = problems

    def shoot(self, world, sb, folder):
        if self.problems.get(world.things[0].model) == "broken":
            raise RuntimeError("no graphics")
        scenes = {}
        for shot in world.shots:
            scenes[shot.beat_id] = Path(folder) / f"{shot.beat_id}.png"
            Image.new("RGB", (90, 160), "blue").save(scenes[shot.beat_id])
        sheet = Path(folder) / "sheet.jpg"
        Image.new("RGB", (90, 160), "blue").save(sheet)
        return WorldStills(sheet, scenes, self.problems.get(world.things[0].model, []))


@pytest.fixture
def studio(make_svc):
    def _make(author=None, photographer=None, engines=CLAUDE, maker=None, styles=None):
        svc = make_svc(
            author=author or Author(),
            visual_maker=maker or Maker(),
            world_maker=WorldMaker(photographer or Photographer()),
            render=Render(),
        )
        draft_id = create_ai_draft(svc, "a", "radar", engines, styles)
        author_existing(svc, draft_id, None)
        return svc, draft_id

    return _make


def _model(svc, draft_id) -> str:
    return load_world(svc.media_dir(draft_id)).things[0].model


def _engines(svc, draft_id) -> dict[str, str]:
    return {k: v.engine for k, v in load_visuals(svc.media_dir(draft_id)).items()}


# --- making it ----------------------------------------------------------------------------


def test_the_whole_video_is_the_world_and_he_corrects_it_after_looking(studio):
    svc, draft_id = studio(engines=ALL, styles={"claude": "maqueta_3d"})
    assert _draft(svc, draft_id).state == DraftState.awaiting_voice
    assert _model(svc, draft_id) == "laptop"
    assert {"b1", "b2", "b4"} <= set(_engines(svc, draft_id))
    assert set(_engines(svc, draft_id).values()) == {"claude"}
    assert svc.visual_maker.calls == []  # the other engines are only there in case it fails
    assert "3D world" in svc.author.notes[0]
    assert visual_notes(svc, draft_id) == {}


def test_a_world_that_is_already_good_stays(studio):
    assert _model(*studio(Author(better=None))) == "server"


@pytest.mark.parametrize(
    ("author", "problems"),
    [
        (Author(), {"laptop": ["a is 80% behind b"]}),  # the correction is worse
        (Author(), {"laptop": "broken"}),  # it cannot be drawn
        (Author(better="fails"), {}),  # Claude did not answer
    ],
)
def test_a_correction_that_does_not_help_is_dropped(studio, author, problems):
    svc, draft_id = studio(author, Photographer(**problems))
    assert _model(svc, draft_id) == "server"
    assert visual_notes(svc, draft_id) == {}


def test_what_was_measured_reaches_the_author(studio):
    author = Author()
    studio(author, Photographer(server=["scene b1: a is tiny on screen"]))
    assert author.seen == [["scene b1: a is tiny on screen"]]


def test_when_claude_fails_the_other_engines_draw(studio):
    svc, draft_id = studio(Author(first=None), engines=ALL)
    assert _draft(svc, draft_id).state == DraftState.awaiting_voice
    assert load_world(svc.media_dir(draft_id)) is None
    assert _engines(svc, draft_id) == dict.fromkeys(("b1", "b2", "b4"), "gemini")
    assert {e for _, e, _ in svc.visual_maker.calls} == {ALL - CLAUDE}
    assert not {"b1", "b2", "b4"} & set(visual_notes(svc, draft_id))


@pytest.mark.parametrize("author", [Author(first=None), Author()])
def test_without_another_engine_the_draft_comes_out_with_its_usual_scenes(studio, author):
    svc, draft_id = studio(author, Photographer(server="broken"))
    assert _draft(svc, draft_id).state == DraftState.awaiting_voice
    assert _engines(svc, draft_id) == {}
    assert set(visual_notes(svc, draft_id).values()) <= {
        "Claude no pudo escribir la maqueta.",
        "La maqueta no se pudo dibujar.",
    }
    assert visual_notes(svc, draft_id)


def test_a_new_script_gets_a_new_world(studio):
    svc, draft_id = studio()
    svc.author.better = "robot"
    regenerate(svc, draft_id, "")
    assert _model(svc, draft_id) == "robot"


# --- changing a scene ------------------------------------------------------------------------


def test_he_asks_for_a_change_in_his_words(studio):
    svc, draft_id = studio()
    svc.author.better = "robot"
    redo_visual(svc, draft_id, "b2", "  que sea\nun robot ")
    assert "in scene b2, que sea un robot." in svc.author.requests[-1]
    assert _model(svc, draft_id) == "robot"
    assert len(svc.render.calls) == 2


def test_without_words_he_gets_a_different_scene(studio):
    svc, draft_id = studio()
    redo_visual(svc, draft_id, "b2")
    assert "clearly different" in svc.author.requests[-1]


def test_a_failed_change_keeps_the_world_and_the_video(studio):
    svc, draft_id = studio()
    svc.author.better = "fails"
    with pytest.raises(VisualError):
        redo_visual(svc, draft_id, "b2", "un robot")
    assert _model(svc, draft_id) == "laptop" and len(svc.render.calls) == 1


def test_a_removed_scene_stays_out_when_another_one_changes(studio):
    svc, draft_id = studio()
    remove_visual(svc, draft_id, "b1")
    redo_visual(svc, draft_id, "b2")
    assert "b1" not in _engines(svc, draft_id)
    redo_visual(svc, draft_id, "b1")
    assert _engines(svc, draft_id)["b1"] == "claude"


def test_his_own_file_goes_over_the_world(studio, tmp_path):
    svc, draft_id = studio()
    photo = tmp_path / "f.png"
    Image.new("RGB", (400, 300), "white").save(photo)
    replace_visual(svc, draft_id, "b2", photo)
    assert _engines(svc, draft_id)["b2"] == "upload"
    redo_visual(svc, draft_id, "b4")
    assert _engines(svc, draft_id)["b2"] == "upload"  # the world did not take it back


def test_after_claude_failed_a_picture_is_changed_as_a_picture(studio):
    svc, draft_id = studio(Author(first=None), engines=ALL)
    svc.visual_maker.calls.clear()
    redo_visual(svc, draft_id, "b2", "un faro")
    assert svc.visual_maker.calls == [("b2", ALL - CLAUDE, True)]
    assert "un faro" in svc.author.errors[-1]


# --- the panel ---------------------------------------------------------------------------------


@pytest.fixture
def client(studio, monkeypatch):
    monkeypatch.setattr(web_app, "run_checks", lambda settings: [])
    svc, draft_id = studio()
    queue = JobQueue(svc.session_factory, media_dir=svc.settings.media_dir)  # never started
    app = web_app.create_app(svc, queue, io_queue=queue)
    return svc, draft_id, TestClient(app, base_url=BASE, headers={"Origin": BASE})


def test_the_card_says_who_made_it_and_takes_a_request(client):
    _, draft_id, web = client
    page = web.get(f"/drafts/{draft_id}").text
    card = page.split('id="ai-scenes"', 1)[1].split("</section>", 1)[0]
    assert "maqueta 3D" in card and ">Claude<" in card
    assert 'name="wish"' in card and "Cambiar" in card
    url = f"/drafts/{draft_id}/visuals/b2/redo"
    sent = web.post(url, data={"wish": "un robot"}, headers={"HX-Request": "true"})
    assert sent.status_code == 202


def test_claude_is_the_first_engine_and_comes_ticked(client):
    _, _, web = client
    boxes = re.findall(r'<input[^>]*name="engines"[^>]*>', web.get("/create/ai").text)
    assert ['value="claude"' in b and "checked" in b for b in boxes][0]
    assert len(boxes) == 3
