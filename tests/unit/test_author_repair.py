"""A storyboard that breaks the rules goes back to its author with the answer to correct."""

from __future__ import annotations

import json
import logging
import subprocess
from importlib import resources
from types import SimpleNamespace

import pytest

from bscode_studio.authoring.base import (
    MAX_ANSWER_CHARS,
    AuthorError,
    StoryboardRejected,
    parse_storyboard,
)
from bscode_studio.authoring.chain import ChainAuthor
from bscode_studio.authoring.claude_code import ClaudeCodeAuthor
from bscode_studio.ideas.models import Idea

IDEA = Idea(
    id="i1",
    created_at="2026-11-24T00:00:00Z",
    platform="youtube",
    content_line="two pointers",
    language="es",
    title_hint="Two pointers en Python",
    keywords=["two pointers", "python"],
    evidence=[],
    score=0.9,
    status="new",
    source="radar",
)
LONG_CHIP = "Parodia de divide y vence"  # 25 characters, the limit is 24


def payload(chip: str = "Divide y vence", **over) -> dict:
    text = (
        resources.files("bscode_studio.authoring")
        .joinpath("fake_storyboard.json")
        .read_text(encoding="utf-8")
    )
    data = json.loads(text)
    data["beats"][1].update(kind="keyword", params={"word": "Divide", "chips": [chip]})
    data.update(over)
    return data


def compact(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


class JsonAuthor:
    """Answers raw JSON, like the real authors: ``parse_storyboard`` is what rejects it."""

    def __init__(self, name: str, *answers) -> None:
        self.name, self.answers, self.errors = name, list(answers), []

    def write_storyboard(self, idea, note=None, error=None):
        self.errors.append(error)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return parse_storyboard(answer)


def test_the_good_payload_is_valid():
    assert parse_storyboard(payload()).beats[1].kind == "keyword"


def test_a_rejection_keeps_the_answer_apart_from_the_reason():
    with pytest.raises(StoryboardRejected) as ei:
        parse_storyboard(payload(LONG_CHIP))
    assert isinstance(ei.value, AuthorError)
    assert ei.value.answer["beats"][1]["params"]["chips"] == [LONG_CHIP]
    reason = str(ei.value)
    assert "ValidationError" in reason and "at most 24 characters" in reason
    assert len(reason) <= 2000 and "platform_texts" not in reason


def test_the_retry_receives_the_answer_it_has_to_correct():
    author = JsonAuthor("claude", payload(LONG_CHIP), payload())
    sb = ChainAuthor([author]).write_storyboard(IDEA)
    assert sb.beats[1].params["chips"] == ["Divide y vence"]
    first, second = author.errors
    assert first is None
    assert "at most 24 characters" in second
    assert compact(payload(LONG_CHIP)) in second


def test_a_rejected_storyboard_gets_a_third_attempt_with_the_latest_answer():
    """Beat limits hide the storyboard-wide rules, so the second answer can fail on another one."""
    short = payload()
    short["beats"] = [short["beats"][0], short["beats"][-1]]
    author = JsonAuthor("claude", payload(LONG_CHIP), short, payload())
    ChainAuthor([author]).write_storyboard(IDEA)
    assert len(author.errors) == 3
    assert compact(short) in author.errors[2]
    assert LONG_CHIP not in author.errors[2]


def test_three_rejections_move_on_to_the_next_author_from_scratch():
    bad = JsonAuthor("claude", *[payload(LONG_CHIP)] * 3)
    good = JsonAuthor("gemini", payload())
    chain = ChainAuthor([bad, good])
    chain.write_storyboard(IDEA)
    assert chain.last_used == "gemini"
    assert len(bad.errors) == 3 and good.errors == [None]


@pytest.mark.parametrize(
    "answers",
    [
        (AuthorError("claude exited with code 1"), AuthorError("claude exited with code 1")),
        (payload(LONG_CHIP), AuthorError("claude timed out after 300s")),
    ],
)
def test_other_failures_still_stop_after_two_attempts(answers):
    author = JsonAuthor("claude", *answers)
    with pytest.raises(AuthorError, match="all authors failed"):
        ChainAuthor([author]).write_storyboard(IDEA)
    assert len(author.errors) == 2


def test_the_final_error_does_not_carry_the_answer():
    author = JsonAuthor("claude", *[payload(LONG_CHIP)] * 3)
    with pytest.raises(AuthorError) as ei:
        ChainAuthor([author]).write_storyboard(IDEA)
    message = str(ei.value)
    assert message.startswith("all authors failed: claude: ")
    assert "at most 24 characters" in message
    assert "platform_texts" not in message and len(message) < 700


def test_a_huge_answer_is_left_out_of_the_retry():
    huge = payload(LONG_CHIP, summary_en="x" * (MAX_ANSWER_CHARS + 1))
    author = JsonAuthor("claude", huge, payload())
    ChainAuthor([author]).write_storyboard(IDEA)
    assert "at most 24 characters" in author.errors[1]
    assert "xxxxxxxxxx" not in author.errors[1] and len(author.errors[1]) < 3000


def test_the_longest_retry_fits_in_a_windows_command_line():
    """CreateProcess takes 32767 characters, so the prompt goes by stdin, never as an argument."""
    data = payload(LONG_CHIP)
    spare = MAX_ANSWER_CHARS - len(compact(data))
    assert spare > 0
    data["summary_en"] += "x" * spare
    author = JsonAuthor("claude", data, payload())
    ChainAuthor([author]).write_storyboard(IDEA)
    assert compact(data) in author.errors[1]
    sent = {}

    def runner(argv, **kwargs):
        sent.update(argv=argv, prompt=kwargs["input"])
        out = {"subtype": "success", "structured_output": payload()}
        return SimpleNamespace(returncode=0, stdout=json.dumps(out), stderr="")

    ClaudeCodeAuthor("claude", runner=runner).write_storyboard(IDEA, error=author.errors[1])
    assert compact(data) in sent["prompt"]
    assert len(subprocess.list2cmdline(sent["argv"])) < 29000


def test_every_rejected_attempt_is_logged_on_one_line(caplog):
    author = JsonAuthor("claude", payload(LONG_CHIP), payload())
    with caplog.at_level(logging.WARNING):
        ChainAuthor([author]).write_storyboard(IDEA)
    (record,) = [r for r in caplog.records if r.name == "bscode_studio.authoring.chain"]
    text = record.getMessage()
    assert "claude" in text and "at most 24 characters" in text
    assert "\n" not in text and "platform_texts" not in text and len(text) < 700


def test_the_claude_author_sends_its_previous_answer_in_the_prompt():
    prompts: list[str] = []
    answers = [payload(LONG_CHIP), payload()]

    def runner(_argv, **kwargs):
        prompts.append(kwargs["input"])
        out = {"subtype": "success", "is_error": False, "structured_output": answers.pop(0)}
        return SimpleNamespace(returncode=0, stdout=json.dumps(out), stderr="")

    ChainAuthor([ClaudeCodeAuthor("claude", runner=runner)]).write_storyboard(IDEA)
    assert LONG_CHIP not in prompts[0]
    assert compact(payload(LONG_CHIP)) in prompts[1]
