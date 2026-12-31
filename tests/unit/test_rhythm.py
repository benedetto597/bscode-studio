"""A valid storyboard that is dull goes back once; a draft is never lost over taste."""

from __future__ import annotations

import json
import re
from importlib import resources
from typing import get_args

import pytest

from bscode_studio.authoring.base import (
    AuthorError,
    load_template,
    parse_storyboard,
    render_prompt,
)
from bscode_studio.authoring.chain import ChainAuthor
from bscode_studio.authoring.rhythm import DRAWN_KINDS, dull_points
from bscode_studio.storyboard.art import PIECES
from bscode_studio.storyboard.drawn import Action
from bscode_studio.storyboard.schema import PARAM_MODELS, Storyboard

CHART = {"series": [{"label": "Lista", "shape": "linear"}]}
VERSUS = {"left": {"title": "Antes", "art": "ram"}, "right": {"title": "Después", "art": "ram"}}


def board(**kinds: dict) -> Storyboard:
    """The sample storyboard with some beats changed: ``b2=("chart", {...})``."""
    folder = resources.files("bscode_studio.authoring")
    data = json.loads(folder.joinpath("fake_storyboard.json").read_text(encoding="utf-8"))
    for beat in data["beats"]:
        if beat["id"] in kinds:
            beat["kind"], beat["params"] = kinds[beat["id"]]
    return parse_storyboard(data)


DULL = board()
LIVELY = board(b2=("chart", CHART), b4=("versus", VERSUS))


class Scripted:
    def __init__(self, name: str, *answers) -> None:
        self.name, self.answers, self.errors = name, list(answers), []

    def write_storyboard(self, idea, note=None, error=None):
        self.errors.append(error)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def write(*authors: Scripted) -> tuple[Storyboard, ChainAuthor]:
    chain = ChainAuthor(list(authors), taste=dull_points)
    return chain.write_storyboard(None), chain


def test_what_is_dull():
    assert dull_points(LIVELY) == []
    assert "only 0 drawn beats" in dull_points(DULL)[0]
    twice = board(b2=("chart", CHART), b3=("chart", CHART))
    assert dull_points(twice) == ["b3 repeats the kind of the beat before it (chart)"]
    flows = board(b4=("concept_flow", {"boxes": ["a"]}))
    assert any("more than one concept_flow" in p for p in dull_points(flows))


def test_a_lively_storyboard_is_used_at_once():
    author = Scripted("claude", LIVELY)
    assert write(author)[0] is LIVELY
    assert author.errors == [None]


def test_a_dull_one_goes_back_once_with_the_reasons_and_its_own_answer():
    author = Scripted("claude", DULL, LIVELY)
    sb, chain = write(author)
    assert sb is LIVELY and chain.last_used == "claude"
    assert "only 0 drawn beats" in author.errors[1] and DULL.title_es in author.errors[1]


def test_the_second_answer_is_used_whatever_its_taste():
    other = board(b3=("chart", CHART))
    assert write(Scripted("claude", DULL, other))[0] is other


def test_if_the_retry_fails_the_dull_one_is_used_and_nobody_else_is_asked():
    boom = AuthorError("sin cuota")
    first, second = Scripted("claude", DULL, boom, boom), Scripted("gemini", LIVELY)
    sb, chain = write(first, second)
    assert sb is DULL and chain.last_used == "claude"
    assert second.errors == []


def test_without_a_dull_one_a_failure_is_still_a_failure():
    with pytest.raises(AuthorError):
        write(Scripted("claude", *[AuthorError("no")] * 3))


def test_the_author_is_told_about_every_kind_and_every_piece():
    prompt = render_prompt(load_template("storyboard.md"))
    for kind in PARAM_MODELS:
        if kind != "footage":
            assert f"`{kind}`" in prompt
    pieces = prompt[prompt.index("- Pieces, by theme") : prompt.index("- `scene`")]
    listed = set(re.findall(r"[a-z0-9-]+", pieces))
    assert set(PIECES) <= listed
    for action in get_args(Action):
        assert re.search(rf"\b{action} \(", prompt), action
    assert set(DRAWN_KINDS) <= set(PARAM_MODELS)


def test_the_example_in_the_prompt_is_valid():
    line = next(ln for ln in load_template("storyboard.md").splitlines() if "Example for" in ln)
    PARAM_MODELS["scene"].model_validate_json(line[line.index('{"rows"') :])
