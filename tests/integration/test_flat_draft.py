"""Drafts with a flat mural: the whole video, or some scenes of a mixed one."""

from __future__ import annotations

import pytest
from test_styles_pipeline import Director, _look
from test_world_draft import CLAUDE, Photographer, _engines, studio  # noqa: F401

from bscode_studio.authoring.base import AuthorError, world_prompt, world_review_prompt
from bscode_studio.flat.schema import Mural
from bscode_studio.pipeline import worlds
from bscode_studio.pipeline.restyle import restyle
from bscode_studio.pipeline.visual_edits import redo_visual
from bscode_studio.pipeline.visuals import visual_notes
from bscode_studio.render.engine import RenderPreset, _sceneries
from bscode_studio.storyboard.schema import Storyboard
from bscode_studio.visuals.direct import Direction
from bscode_studio.visuals.spec import VisualError
from bscode_studio.visuals.store import load_visuals
from bscode_studio.world.canvas import PAPER, SPACE
from bscode_studio.world.store import load_world, save_world

FLAT, MIXED = {"claude": "ilustracion_2d"}, {"claude": "mixto"}
BOX = {"shape": "rect", "size": [3, 2], "at": [0, 1]}


def a_mural(beats, tone="blue") -> Mural:
    shots = [
        {"beat_id": b.id, "look": ["a"], "actions": [{"do": "glow", "who": "a"}]} for b in beats
    ]
    return Mural.model_validate(
        {"things": [{"id": "a", "parts": [BOX], "tone": tone}], "shots": shots}
    )


class Illustrator(Director):
    """Also draws murals: blue, and white once it looks at the frames. ``cannot``: which canvas
    it fails at."""

    def __init__(self, style="mixto", flat=("b2",), drawn=(), cannot=()):
        super().__init__(style, flat)
        self.drawn, self.cannot, self.asked = drawn, cannot, []

    def choose_look(self, sb, beats, styles, looks, error=None, hints=""):
        answer = super().choose_look(sb, beats, styles, looks)
        scenes = [
            {"beat_id": s.beat_id, "look": "2d" if s.beat_id in self.drawn else s.look}
            for s in answer.scenes
        ]
        return Direction.model_validate({"style": answer.style, "scenes": scenes})

    def write_world(self, sb, beats, check, error=None, canvas=SPACE):
        self.asked.append((canvas.look, [b.id for b in beats]))
        if canvas.look in self.cannot:
            raise AuthorError("claude timed out")
        if canvas is SPACE:
            return super().write_world(sb, beats, check)
        mural = a_mural(beats)
        assert check(mural) == []
        return mural

    def review_world(self, sb, beats, world, sheet, check, problems, request=None, error=None):
        if not isinstance(world, Mural):
            return super().review_world(sb, beats, world, sheet, check, problems, request)
        self.requests.append(request)
        return a_mural(beats, "white")


class Camera(Photographer):
    """Also for murals, whose things have no model."""

    def shoot(self, world, sb, folder):
        if isinstance(world, Mural):
            return _FLAT.shoot(world.model_copy(update={"things": [_NoModel()]}), sb, folder)
        return super().shoot(world, sb, folder)


class _NoModel:
    model = "mural"


_FLAT = Photographer()


@pytest.fixture
def illustrated(studio):  # noqa: F811
    def _make(styles=FLAT, **author):
        return studio(Illustrator(**author), Camera(), styles=styles)

    return _make


def _styles(svc, draft_id) -> dict[str, str]:
    return {k: v.style for k, v in load_visuals(svc.media_dir(draft_id)).items()}


def _sb(svc, draft_id) -> Storyboard:
    from test_ai_draft_pipeline import _draft

    from bscode_studio.pipeline.services import load_storyboard

    return load_storyboard(_draft(svc, draft_id).storyboard_json)


# --- the whole video ----------------------------------------------------------------------


def test_the_whole_video_is_a_mural_corrected_after_looking(illustrated):
    svc, draft_id = illustrated()
    mdir = svc.media_dir(draft_id)
    assert load_world(mdir, PAPER).things[0].tone == "white"
    assert load_world(mdir) is None  # there is no 3D world
    assert set(_styles(svc, draft_id).values()) == {"2d"}
    assert set(_engines(svc, draft_id).values()) == {"claude"}
    assert _look(svc, draft_id) == ("ilustracion_2d", "")
    assert svc.author.asked == [("2d", list(_styles(svc, draft_id)))]


def test_a_mural_that_fails_leaves_the_usual_scenes_and_says_why(illustrated):
    svc, draft_id = illustrated(cannot=("2d",))
    assert load_visuals(svc.media_dir(draft_id)) == {}
    assert set(visual_notes(svc, draft_id).values()) == {"Claude no pudo escribir la ilustración."}


def test_one_scene_of_the_mural_changes_as_he_asks(illustrated):
    svc, draft_id = illustrated()
    redo_visual(svc, draft_id, "b1", "que el buzón se abra")
    assert "in scene b1, que el buzón se abra" in svc.author.requests[-1]
    assert set(_styles(svc, draft_id).values()) == {"2d"}
    assert len(svc.author.asked) == 1  # it was changed, not written again


# --- a mixed one --------------------------------------------------------------------------


def test_a_mixed_video_has_both_canvases(illustrated):
    svc, draft_id = illustrated(MIXED, flat=(), drawn=("b2",))
    mdir = svc.media_dir(draft_id)
    styles = _styles(svc, draft_id)
    assert styles["b2"] == "2d" and styles["b1"] == "3d"
    assert [s.beat_id for s in load_world(mdir, PAPER).shots] == ["b2"]
    assert "b2" not in {s.beat_id for s in load_world(mdir).shots}
    views = _sceneries(_sb(svc, draft_id), mdir, RenderPreset.test)
    assert views["flat"]["beats"] == ["b2"] and "b2" not in views["world"]["beats"]
    assert views["flat"]["scale"] == RenderPreset.test.flat_scale


@pytest.mark.parametrize(("fails", "left"), [("2d", "3d"), ("3d", "2d")])
def test_if_one_canvas_fails_its_scenes_are_those_of_the_catalogue(illustrated, fails, left):
    svc, draft_id = illustrated(MIXED, flat=(), drawn=("b2",), cannot=(fails,))
    styles = _styles(svc, draft_id)
    assert set(styles.values()) == {left}
    notes = visual_notes(svc, draft_id)
    assert notes and set(notes).isdisjoint(styles)  # only what is missing has a reason
    assert _look(svc, draft_id)[0] == "mixto"


def test_a_scene_can_go_from_one_look_to_another(illustrated):
    svc, draft_id = illustrated(MIXED)
    mdir = svc.media_dir(draft_id)
    assert load_world(mdir, PAPER) is None
    redo_visual(svc, draft_id, "b2", "", "2d")  # the first scene of a new mural
    assert _styles(svc, draft_id)["b2"] == "2d" and svc.author.asked[-1] == ("2d", ["b2"])
    redo_visual(svc, draft_id, "b1", "", "2d")  # one more in the same mural
    assert "scene b1 has no shot yet" in svc.author.requests[-1]
    assert {s.beat_id for s in load_world(mdir, PAPER).shots} == {"b1", "b2"}
    redo_visual(svc, draft_id, "b1", "", "3d")
    assert _styles(svc, draft_id)["b1"] == "3d" and _styles(svc, draft_id)["b2"] == "2d"
    redo_visual(svc, draft_id, "b2", "", "catalog")
    assert "b2" not in _styles(svc, draft_id)


def test_the_three_looks_are_offered():
    assert worlds.LOOKS == ("3d", "2d", "catalog")


# --- changing the style -------------------------------------------------------------------


def test_another_style_leaves_nothing_of_the_one_before(illustrated):
    svc, draft_id = illustrated()
    mdir = svc.media_dir(draft_id)
    restyle(svc, draft_id, CLAUDE, {"claude": "maqueta_3d"})
    assert load_world(mdir, PAPER) is None and load_world(mdir) is not None
    assert set(_styles(svc, draft_id).values()) == {"3d"}
    svc.author.cannot = ("2d",)
    with pytest.raises(VisualError, match="ilustración"):
        restyle(svc, draft_id, CLAUDE, FLAT)
    assert load_world(mdir) is not None


# --- on disk and in words -----------------------------------------------------------------


def test_a_mural_survives_the_disk_and_a_broken_one_is_ignored(tmp_path, illustrated):
    svc, draft_id = illustrated()
    mural = load_world(svc.media_dir(draft_id), PAPER)
    save_world(tmp_path, mural)
    assert load_world(tmp_path, PAPER) == mural and load_world(tmp_path) is None
    (tmp_path / PAPER.file).write_text('{"things": []}', encoding="utf-8")
    assert load_world(tmp_path, PAPER) is None


def test_each_canvas_has_its_own_words(illustrated):
    svc, draft_id = illustrated()
    sb = _sb(svc, draft_id)
    beats = [b for b in sb.beats if b.id in _styles(svc, draft_id)]
    flat, solid = world_prompt(sb, beats, None, PAPER), world_prompt(sb, beats, None)
    assert "flat illustration" in flat and "Kit (" not in flat and "$" not in flat
    assert "Kit (" in solid
    mural = load_world(svc.media_dir(draft_id), PAPER)
    review = world_review_prompt(sb, beats, mural, ["a is tiny"], "que se abra", None)
    assert "one flat illustration" in review and "## The mural" in review
    assert "a is tiny" in review and "que se abra" in review
    assert "3D" not in review.split("## The mural")[0] and "Kit (" not in review
    assert "$" not in review and "Small example" not in review
