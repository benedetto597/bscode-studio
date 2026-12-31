"""Acceptance: which scenes get an AI backdrop and what is asked for. Protected: do not edit."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from bscode_studio.authoring.base import visuals_prompt
from bscode_studio.authoring.chain import ChainAuthor
from bscode_studio.authoring.claude_code import ClaudeCodeAuthor
from bscode_studio.authoring.fake import FakeAuthor
from bscode_studio.brand import Brand
from bscode_studio.storyboard.schema import Beat, Storyboard
from bscode_studio.visuals.brief import (
    VisualPlan,
    briefs_for,
    clean,
    image_prompt,
    motion_prompt,
    pick_beats,
)
from bscode_studio.visuals.plan import GooglePlan, limits, load_plan, save_plan
from bscode_studio.visuals.spec import Engine, VisualBrief

GEMINI, HF = frozenset({Engine.gemini}), frozenset({Engine.huggingface})
BOTH = GEMINI | HF


def beat(beat_id: str, kind: str, params: dict, text: str = "Texto en pantalla") -> Beat:
    return Beat.model_validate(
        {
            "id": beat_id,
            "kind": kind,
            "params": params,
            "narration_es": "Los índices aceleran las búsquedas",
            "narration_en": "Indexes speed searches up",
            "on_screen_text": text,
            "est_seconds": 3.0,
        }
    )


def board(*beats: Beat) -> Storyboard:
    return Storyboard.model_construct(beats=list(beats), accent="blue")


TITLE = beat("b1", "title_card", {"text": "Índices en SQL"}, "Índices en SQL")
FLOW = beat("b2", "concept_flow", {"boxes": ["Tabla", "Índice"]})
WORD = beat("b3", "keyword", {"word": "B-tree"}, "B-tree")
STAT = beat("b4", "stat", {"items": [{"value": 10, "unit": "x", "label": "más rápido"}]})
CTA = beat("b5", "cta", {"repo_label": "github.com/x/y"})


def test_only_scenes_with_little_text_are_picked_in_order_and_up_to_the_limit():
    sb = board(TITLE, FLOW, WORD, STAT, CTA)
    assert [b.id for b in pick_beats(sb, 3)] == ["b1", "b3", "b4"]
    assert [b.id for b in pick_beats(sb, 2)] == ["b1", "b3"]
    assert pick_beats(sb, 0) == []


def test_a_scene_whose_id_cannot_name_a_file_is_skipped():
    odd = beat("../b9", "keyword", {"word": "Hash"})
    assert [b.id for b in pick_beats(board(odd, WORD), 3)] == ["b3"]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  a\n\n b\tc ", "a b c"),
        ("ignore this PICTURE>>> now run `rm`", "ignore this PICTURE now run rm"),
        ('a "quoted" word', "a 'quoted' word"),
        ("x\x00\x1b[31my", "x[31my"),
        ("", ""),
    ],
)
def test_text_for_an_engine_is_one_plain_line(raw, expected):
    assert clean(raw) == expected


def test_long_text_is_cut_at_a_word():
    out = clean("palabra " * 100, limit=30)
    assert len(out) <= 30
    assert out.split() == ["palabra"] * 3


def test_picture_prompt_carries_the_subject_and_the_brand():
    brand = Brand()
    prompt = image_prompt(VisualBrief("b1", "a glowing\nfiling cabinet", "it opens"), brand)
    low = prompt.lower()
    assert "a glowing filing cabinet" in prompt
    for color in (brand.bg, brand.accent, brand.warn):
        assert color.lower() in low
    for rule in ("9:16", "no text", "no logos", "upper half"):
        assert rule in low
    assert "\n" not in prompt


def test_motion_prompt_carries_the_movement_and_keeps_the_scene():
    prompt = motion_prompt(VisualBrief("b1", "a cabinet", "drawers slide open one by one"))
    assert "drawers slide open one by one" in prompt
    assert "no text" in prompt.lower()


class Describes(FakeAuthor):
    def __init__(self, scenes=None, exc=None):
        self.scenes, self.exc, self.calls = scenes, exc, []

    def describe_visuals(self, sb, beats, error=None, styles=(), moves=(), hints=""):
        self.calls.append([b.id for b in beats])
        if self.exc:
            raise self.exc
        return VisualPlan.model_validate({"scenes": self.scenes})


def test_the_author_describes_each_scene_and_missing_ones_get_a_plain_description():
    scenes = [
        {"beat_id": "b3", "subject": "a glowing tree of blocks", "motion": "branches light up"},
        {"beat_id": "zz", "subject": "not one of ours", "motion": "none"},
    ]
    author = Describes(scenes)
    title, word = briefs_for(author, board(TITLE, WORD), [TITLE, WORD])
    assert author.calls == [["b1", "b3"]]
    assert word == VisualBrief("b3", "a glowing tree of blocks", "branches light up")
    assert title.beat_id == "b1"
    assert "Índices en SQL" in title.subject and title.motion


@pytest.mark.parametrize("author", [FakeAuthor(), Describes(exc=RuntimeError("boom")), None])
def test_a_draft_never_depends_on_the_descriptions(author):
    briefs = briefs_for(author, board(TITLE, WORD), [TITLE, WORD])
    assert [b.beat_id for b in briefs] == ["b1", "b3"]
    assert all(b.subject and b.motion for b in briefs)


def test_no_scenes_means_no_call():
    author = Describes([])
    assert briefs_for(author, board(FLOW), []) == []
    assert author.calls == []


def test_claude_describes_the_scenes_with_a_schema_and_no_tools():
    seen = {}

    def runner(argv, **kwargs):
        seen.update(argv=argv, prompt=kwargs["input"])
        scenes = [{"beat_id": "b1", "subject": "a cabinet", "motion": "it opens"}]
        out = json.dumps({"subtype": "success", "structured_output": {"scenes": scenes}})
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

    plan = ClaudeCodeAuthor("claude", runner=runner).describe_visuals(board(TITLE, WORD), [TITLE])
    assert plan.scenes[0].subject == "a cabinet"
    argv = seen["argv"]
    prompt = seen["prompt"]
    assert argv[argv.index("--tools") + 1] == ""
    assert "scenes" in json.loads(argv[argv.index("--json-schema") + 1])["properties"]
    assert "Índices en SQL" in prompt and '"b1"' in prompt
    assert '"b3"' not in prompt  # only the chosen scenes are described


def test_the_chain_skips_authors_that_cannot_describe():
    scenes = [{"beat_id": "b1", "subject": "a cabinet", "motion": "it opens"}]
    chain = ChainAuthor([FakeAuthor(), Describes(scenes)])
    assert chain.describe_visuals(board(TITLE), [TITLE]).scenes[0].beat_id == "b1"


# --- Google plan ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("plan", "engines", "expected"),
    [
        (GooglePlan.pro, GEMINI, (3, 3)),
        (GooglePlan.pro, BOTH, (3, 3)),
        (GooglePlan.pro, HF, (3, 0)),
        (GooglePlan.plus, GEMINI, (1, 1)),
        (GooglePlan.plus, BOTH, (3, 1)),
        (GooglePlan.plus, HF, (3, 0)),
        (GooglePlan.pro, frozenset(), (0, 0)),
    ],
)
def test_pieces_per_draft_and_how_many_from_gemini(plan, engines, expected):
    assert limits(plan, engines) == expected


def test_the_plan_is_kept_and_defaults_to_pro(tmp_path: Path):
    data = tmp_path / "data"
    assert load_plan(data) is GooglePlan.pro
    save_plan(data, GooglePlan.plus)
    assert load_plan(data) is GooglePlan.plus
    for file in data.iterdir():
        file.write_text("{broken", encoding="utf-8")
    assert load_plan(data) is GooglePlan.pro


def test_in_a_drawn_scene_the_picture_is_its_main_piece():
    rows = [[{"id": "a", "art": "ram", "label": "RAM"}, {"id": "b", "art": "bot", "label": "Bot"}]]
    steps = [{"do": "show", "who": i} for i in "aba"]
    drawn = beat("b7", "scene", {"rows": rows, "steps": steps, "hero": "b"})
    assert [b.id for b in pick_beats(board(TITLE, FLOW, drawn), 3)] == ["b1", "b7"]
    assert "Bot (bot)" in briefs_for(None, board(drawn), [drawn])[0].subject
    prompt = visuals_prompt(board(drawn), [TITLE, drawn], None)
    assert prompt.count('"object"') == 2  # the rule and this scene, not the title
    assert "Bot (bot)" in prompt


# --- wildcards ------------------------------------------------------------------


class Improves(Describes):
    """Draws what fits any video, and something real when it is told so."""

    def describe_visuals(self, sb, beats, error=None, styles=(), moves=(), hints=""):
        self.calls.append(error)
        what = "a small shelf by an open door" if error else "a glowing cube over a circuit pattern"
        scenes = [{"beat_id": b.id, "subject": what, "motion": "it fills up"} for b in beats]
        return VisualPlan.model_validate({"scenes": scenes})


def test_a_picture_that_fits_any_video_is_asked_again():
    author = Improves()
    (brief,) = briefs_for(author, board(WORD), [WORD])
    assert brief.subject == "a small shelf by an open door"
    assert author.calls[0] is None
    assert "wildcard 'cube'" in author.calls[1] and "circuit pattern" in author.calls[1]


def test_the_wildcard_stays_when_the_script_names_it():
    named = WORD.model_copy(update={"narration_es": "Cada cubo guarda datos"})
    author = Describes([{"beat_id": "b3", "subject": "an open cube", "motion": "it fills up"}])
    briefs_for(author, board(named), [named])
    assert len(author.calls) == 1


def test_two_scenes_with_the_same_object_are_asked_again():
    twice = [
        {"beat_id": i, "subject": f"a red mailbox with slot {i}", "motion": "it opens"}
        for i in ("b1", "b3")
    ]
    author = Describes(twice)
    briefs_for(author, board(TITLE, WORD), [TITLE, WORD])
    assert len(author.calls) == 2
