"""The style of the pictures and of the clips of a draft, from the choice to the saved scenes."""

from __future__ import annotations

from test_ai_draft_pipeline import BOTH, GEMINI, HF, Author
from test_ai_draft_pipeline import studio as studio  # the fixture

from bscode_studio.pipeline.ai_draft import create_ai_draft
from bscode_studio.pipeline.batch import author_existing, regenerate
from bscode_studio.pipeline.choice import choice_of, look_in
from bscode_studio.pipeline.visual_edits import redo_visual
from bscode_studio.visuals.brief import VisualPlan
from bscode_studio.visuals.spec import Engine


class Artist(Author):
    def __init__(self, style="papel", move="ambiente"):
        super().__init__()
        self.style, self.move, self.offered = style, move, []

    def describe_visuals(self, sb, beats, error=None, styles=(), moves=(), hints=""):
        self.errors.append(error)
        self.offered.append((tuple(styles), tuple(moves)))
        words = ("tall", "small", "round")
        scenes = [
            {"beat_id": b.id, "subject": f"a wooden {w} drawer half open", "motion": "it closes"}
            for w, b in zip(words, beats, strict=False)
        ]
        return VisualPlan.model_validate({"scenes": scenes, "style": self.style, "move": self.move})


def _new(svc, engines, idea="a", styles=None) -> str:
    draft_id = create_ai_draft(svc, idea, "radar", engines, styles)
    author_existing(svc, draft_id, None)
    return draft_id


def _looks(maker) -> set[tuple[str, str]]:
    return {(b.style, b.move) for b in maker.briefs}


def _look(svc, draft_id) -> tuple[str, str]:
    with svc.session_factory() as s:
        look = look_in(s, draft_id)
    return look.scenes, look.clips


def test_the_chosen_styles_reach_the_engines(studio):
    svc, maker, _ = studio(author=Artist())
    draft_id = _new(svc, BOTH, styles={"gemini": "isometrico", "huggingface": "camara"})
    assert _looks(maker) == {("isometrico", "camara")}
    assert svc.author.offered == [(("isometrico",), ("camara",))]
    assert _look(svc, draft_id) == ("isometrico", "camara")


def test_automatic_is_chosen_with_the_pictures_and_kept(studio):
    svc, maker, _ = studio(author=Artist("papel", "ambiente"))
    draft_id = _new(svc, BOTH)
    choice = choice_of(svc, draft_id)
    assert choice.used == {Engine.gemini: "papel", Engine.huggingface: "ambiente"}
    svc.author.style, svc.author.move = "plana", "accion"
    regenerate(svc, draft_id, "otra")
    redo_visual(svc, draft_id, "b1")
    assert _looks(maker) == {("papel", "ambiente")}


def test_automatic_leaves_out_the_styles_of_the_last_videos(studio):
    svc, _, _ = studio(author=Artist("papel", "ambiente"))
    _new(svc, BOTH, "a")
    _new(svc, BOTH, "b")
    styles, moves = svc.author.offered[-1]
    assert "papel" not in styles and "ambiente" not in moves


def test_hugging_face_alone_draws_the_usual_object(studio):
    svc, maker, _ = studio(author=Artist("papel", "camara"))
    draft_id = _new(svc, HF)
    assert _looks(maker) == {("objeto_3d", "camara")}
    assert _look(svc, draft_id) == ("objeto_3d", "camara")


def test_gemini_alone_has_no_movement(studio):
    svc, _, _ = studio(author=Artist("papel", "camara"))
    draft_id = _new(svc, GEMINI)
    assert _look(svc, draft_id) == ("papel", "")
    assert choice_of(svc, draft_id).used == {Engine.gemini: "papel"}


def test_a_draft_from_before_keeps_its_pictures_as_they_were(studio):
    from ai_support import mark_ai

    svc, maker, _ = studio(author=Artist("papel", "camara"))
    draft_id = _new(svc, BOTH)
    mark_ai(svc, draft_id, "gemini", "huggingface")
    maker.briefs.clear()
    redo_visual(svc, draft_id, "b1")
    assert _looks(maker) == {("objeto_3d", "accion")}
