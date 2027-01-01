"""One general question to Claude: several pictures, a fixed shape and a second chance."""

from __future__ import annotations

import base64
import json
import logging
from types import SimpleNamespace

import pytest

from bscode_studio.art.ask import ask_claude
from bscode_studio.authoring.base import AuthorError
from bscode_studio.authoring.chain import ChainAuthor
from bscode_studio.authoring.claude_code import ClaudeCodeAuthor
from bscode_studio.authoring.fake import FakeAuthor

SCHEMA = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}


class Runner:
    def __init__(self, payload):
        self.payload, self.calls = payload, []

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs["input"]))
        answer = {"type": "result", "subtype": "success", "structured_output": self.payload}
        answer["usage"] = {"input_tokens": 1200, "output_tokens": 34}
        return SimpleNamespace(returncode=0, stdout=json.dumps(answer) + "\n", stderr="")


class Claude:
    """An author that only answers questions, with what the test gives it."""

    name = "claude"

    def __init__(self, *answers):
        self.answers, self.seen = list(answers), []

    def answer(self, prompt, schema, images=()):
        self.seen.append((prompt, schema, list(images)))
        found = self.answers.pop(0)
        if isinstance(found, Exception):
            raise found
        return found


def test_several_pictures_travel_in_order_before_the_text():
    runner = Runner({"n": 3})
    author = ClaudeCodeAuthor("claude", runner=runner)
    assert author.answer("¿Cuántas?", SCHEMA, [b"one", b"two"]) == {"n": 3}
    argv, message = runner.calls[0]
    assert json.loads(argv[argv.index("--json-schema") + 1]) == SCHEMA
    *pictures, text = json.loads(message)["message"]["content"]
    assert [base64.b64decode(p["source"]["data"]) for p in pictures] == [b"one", b"two"]
    assert {p["source"]["media_type"] for p in pictures} == {"image/jpeg"}
    assert text == {"type": "text", "text": "¿Cuántas?"}


def test_without_pictures_it_is_plain_text():
    runner = Runner({"n": 0})
    ClaudeCodeAuthor("claude", runner=runner).answer("Hola", SCHEMA)
    argv, message = runner.calls[0]
    assert message == "Hola" and "stream-json" not in argv


def svc_with(author) -> SimpleNamespace:
    return SimpleNamespace(author=author)


def even(raw) -> int:
    if raw["n"] % 2:
        raise ValueError("n tiene que ser par")
    return raw["n"]


def prompt(error: str | None) -> str:
    return f"Dame un número. {error or ''}"


def test_a_good_answer_comes_parsed_and_its_cost_is_written_down(caplog):
    runner = Runner({"n": 4})
    svc = svc_with(ChainAuthor([ClaudeCodeAuthor("claude", runner=runner)]))
    with caplog.at_level(logging.INFO):
        assert ask_claude(svc, "proposal", prompt, SCHEMA, [b"x"], even) == 4
    line = next(r.getMessage() for r in caplog.records if "proposal" in r.getMessage())
    assert "1200" in line and "34" in line and " s" in line


def test_the_reason_goes_back_once_and_then_it_gives_up():
    claude = Claude({"n": 1}, {"n": 3}, {"n": 4})
    with pytest.raises(AuthorError, match="par"):
        ask_claude(svc_with(ChainAuthor([claude])), "edit", prompt, SCHEMA, [b"x"], even)
    first, second = claude.seen
    assert first[0] == "Dame un número. " and "n tiene que ser par" in second[0]
    assert first[1:] == second[1:] == (SCHEMA, [b"x"])


def test_the_second_answer_counts():
    claude = Claude(AuthorError("se cortó"), {"n": 2})
    assert ask_claude(svc_with(ChainAuthor([claude])), "edit", prompt, SCHEMA, [], even) == 2


def test_an_author_without_answer_is_skipped():
    """Gemini writes scripts too, but its weekly quota is never spent here."""
    claude = Claude({"n": 2})
    chain = ChainAuthor([FakeAuthor(), claude])
    assert ask_claude(svc_with(chain), "edit", prompt, SCHEMA, [], even) == 2


@pytest.mark.parametrize("author", [FakeAuthor(), ChainAuthor([FakeAuthor()]), ChainAuthor([])])
def test_nobody_to_ask(author):
    with pytest.raises(AuthorError):
        ask_claude(svc_with(author), "edit", prompt, SCHEMA, [], even)
