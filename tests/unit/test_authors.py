from __future__ import annotations

import copy
import json
import subprocess
import sys
from importlib import resources
from types import SimpleNamespace

import pytest

from bscode_studio.authoring.base import (
    DEFAULT_BRAND_COLORS,
    AuthorError,
    load_template,
    normalize_payload,
    render_prompt,
)
from bscode_studio.authoring.chain import ChainAuthor
from bscode_studio.authoring.claude_code import ClaudeCodeAuthor
from bscode_studio.authoring.fake import FakeAuthor
from bscode_studio.authoring.gemini import GeminiAuthor
from bscode_studio.ideas.models import Idea
from bscode_studio.storyboard.schema import Storyboard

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

SECRET = "AIza-super-secret-key"


def load_fixture() -> dict:
    text = (
        resources.files("bscode_studio.authoring")
        .joinpath("fake_storyboard.json")
        .read_text(encoding="utf-8")
    )
    return json.loads(text)


def envelope(**over) -> str:
    base = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": "",
        "structured_output": load_fixture(),
    }
    base.update(over)
    return json.dumps(base)


class FakeRunner:
    def __init__(self, stdout="", returncode=0, stderr="", exc=None):
        self.stdout, self.returncode, self.stderr, self.exc = stdout, returncode, stderr, exc
        self.calls: list[SimpleNamespace] = []

    def __call__(self, *args, **kwargs):
        self.calls.append(SimpleNamespace(args=args, kwargs=kwargs))
        if self.exc:
            raise self.exc
        return subprocess.CompletedProcess(args[0], self.returncode, self.stdout, self.stderr)


# --- Claude ---------------------------------------------------------------


def test_claude_author_builds_argv_and_parses_envelope():
    runner = FakeRunner(stdout=envelope())
    sb = ClaudeCodeAuthor("claude", runner=runner).write_storyboard(IDEA)
    argv = runner.calls[0].args[0]
    assert argv[:2] == ["claude", "-p"]
    assert "--json-schema" in argv and "--output-format" in argv
    assert argv[argv.index("--output-format") + 1] == "json"
    assert argv[argv.index("--tools") + 1] == ""
    for flag in ("--no-session-persistence", "--strict-mcp-config", "--disable-slash-commands"):
        assert flag in argv
    json.loads(argv[argv.index("--json-schema") + 1])  # valid JSON schema string
    assert runner.calls[0].kwargs["timeout"] == 300
    assert runner.calls[0].kwargs["encoding"] == "utf-8"
    assert sb.beats[0].kind == "title_card"


def test_what_is_published_never_reads_the_notes_of_this_computer():
    for pictures in ((), (b"\xff\xd8\xff",)):
        runner = FakeRunner(stdout=envelope(structured_output={"ok": True}))
        answer = ClaudeCodeAuthor("claude", runner=runner).answer(
            "hi", {"type": "object"}, pictures
        )
        argv = runner.calls[0].args[0]
        assert answer == {"ok": True} and argv[argv.index("--setting-sources") + 1] == ""


def test_claude_author_timeout_and_nonzero_raise_author_error():
    timeout = FakeRunner(exc=subprocess.TimeoutExpired(cmd="claude", timeout=300))
    with pytest.raises(AuthorError, match="timed out"):
        ClaudeCodeAuthor("claude", runner=timeout).write_storyboard(IDEA)
    nonzero = FakeRunner(returncode=1, stderr="boom")
    with pytest.raises(AuthorError, match="boom"):
        ClaudeCodeAuthor("claude", runner=nonzero).write_storyboard(IDEA)
    missing = FakeRunner(exc=FileNotFoundError("claude"))
    with pytest.raises(AuthorError):
        ClaudeCodeAuthor("claude", runner=missing).write_storyboard(IDEA)
    is_err = FakeRunner(stdout=envelope(is_error=True, result="rate limited"))
    with pytest.raises(AuthorError, match="rate limited"):
        ClaudeCodeAuthor("claude", runner=is_err).write_storyboard(IDEA)
    bad_sub = FakeRunner(stdout=envelope(subtype="error_max_turns"))
    with pytest.raises(AuthorError):
        ClaudeCodeAuthor("claude", runner=bad_sub).write_storyboard(IDEA)


def test_claude_author_strips_code_fences_if_result_is_text():
    text = "```json\n" + json.dumps(load_fixture()) + "\n```"
    runner = FakeRunner(stdout=envelope(structured_output=None, result=text))
    sb = ClaudeCodeAuthor("claude", runner=runner).write_storyboard(IDEA)
    assert sb.title_es


def test_claude_author_invalid_stdout_raises_author_error():
    with pytest.raises(AuthorError):
        ClaudeCodeAuthor("claude", runner=FakeRunner(stdout="not json")).write_storyboard(IDEA)


def test_claude_custom_scene_uses_code_schema_and_returns_code():
    code = '<div class="card"><p>Onda</p></div>'
    runner = FakeRunner(stdout=envelope(structured_output={"code": code}))
    beat = Storyboard.model_validate(load_fixture()).beats[1]
    out = ClaudeCodeAuthor("claude", runner=runner).write_custom_scene(beat, error="bad import")
    assert out == code.strip()
    argv = runner.calls[0].args[0]
    schema = json.loads(argv[argv.index("--json-schema") + 1])
    assert schema["required"] == ["code"]
    prompt = runner.calls[0].kwargs["input"]
    assert "bad import" in prompt and "HTML fragment" in prompt


def test_claude_author_decodes_with_replacement():
    runner = FakeRunner(stdout=envelope())
    ClaudeCodeAuthor("claude", runner=runner).write_storyboard(IDEA)
    assert runner.calls[0].kwargs["errors"] == "replace"


def test_claude_author_survives_non_utf8_output_from_a_real_process():
    script = "import sys; sys.stderr.buffer.write(b'\xff\xfe boom'); sys.exit(3)"

    def runner(argv, **kwargs):
        return subprocess.run([sys.executable, "-c", script], **kwargs)

    with pytest.raises(AuthorError, match="boom"):
        ClaudeCodeAuthor("claude", runner=runner).write_storyboard(IDEA)


def test_claude_custom_scene_prompt_uses_brand_colors():
    code = "def build(scene, duration):\n    scene.wait(duration)\n"
    runner = FakeRunner(stdout=envelope(structured_output={"code": code}))
    beat = Storyboard.model_validate(load_fixture()).beats[1]
    author = ClaudeCodeAuthor("claude", runner=runner, brand_colors="accent #ABCDEF")
    author.write_custom_scene(beat)
    assert "accent #ABCDEF" in runner.calls[0].kwargs["input"]


def test_claude_custom_scene_prompt_defaults_to_default_brand_colors():
    code = "def build(scene, duration):\n    scene.wait(duration)\n"
    runner = FakeRunner(stdout=envelope(structured_output={"code": code}))
    beat = Storyboard.model_validate(load_fixture()).beats[1]
    ClaudeCodeAuthor("claude", runner=runner).write_custom_scene(beat)
    assert DEFAULT_BRAND_COLORS in runner.calls[0].kwargs["input"]


# --- Gemini ---------------------------------------------------------------


class FakeGeminiClient:
    def __init__(self, texts, fail_first=False):
        self.texts, self.fail_first, self.calls = list(texts), fail_first, []
        self.models = self

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail_first and len(self.calls) == 1:
            raise ValueError("schema not supported")
        return SimpleNamespace(text=self.texts.pop(0))


def test_gemini_author_passes_schema_and_model():
    client = FakeGeminiClient([json.dumps(load_fixture())])
    sb = GeminiAuthor(SECRET, "gemini-x", client=client).write_storyboard(IDEA)
    call = client.calls[0]
    assert call["model"] == "gemini-x"
    assert call["config"]["response_mime_type"] == "application/json"
    assert "properties" in call["config"]["response_json_schema"]
    assert "two pointers" in call["contents"].lower()
    assert sb.beats[-1].kind == "cta"


def test_gemini_retries_without_schema_when_sdk_rejects_it():
    client = FakeGeminiClient([json.dumps(load_fixture())], fail_first=True)
    GeminiAuthor(SECRET, "m", client=client).write_storyboard(IDEA)
    assert len(client.calls) == 2
    assert client.calls[1]["config"] == {"response_mime_type": "application/json"}


def test_gemini_errors_never_leak_api_key():
    class Boom(FakeGeminiClient):
        def generate_content(self, **kwargs):
            raise RuntimeError(f"bad key {SECRET}")

    with pytest.raises(AuthorError) as ei:
        GeminiAuthor(SECRET, "m", client=Boom([])).write_storyboard(IDEA)
    assert SECRET not in str(ei.value)


def test_gemini_invalid_json_raises_author_error():
    client = FakeGeminiClient(["not json"])
    with pytest.raises(AuthorError):
        GeminiAuthor(SECRET, "m", client=client).write_storyboard(IDEA)


def test_gemini_custom_scene_prompt_uses_brand_colors():
    client = FakeGeminiClient([json.dumps({"code": "def build(scene, duration):\n    pass"})])
    beat = Storyboard.model_validate(load_fixture()).beats[1]
    GeminiAuthor(SECRET, "m", client=client, brand_colors="accent #ABCDEF").write_custom_scene(beat)
    assert "accent #ABCDEF" in client.calls[0]["contents"]


# --- Fake -----------------------------------------------------------------


def test_fake_author_returns_fixture_and_minimal_scene():
    a = FakeAuthor()
    sb = a.write_storyboard(IDEA)
    assert isinstance(sb, Storyboard)
    code = a.write_custom_scene(sb.beats[0])
    from bscode_studio.render.html.sanitize import sanitize_fragment

    assert sanitize_fragment(code)  # the fake scene is a valid, safe fragment


# --- Chain ----------------------------------------------------------------


class ScriptedAuthor:
    def __init__(self, name, script):
        self.name, self.script, self.calls = name, list(script), []

    def write_storyboard(self, idea, note=None, error=None):
        self.calls.append(SimpleNamespace(idea=idea, note=note, error=error))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return Storyboard.model_validate(item)

    def write_custom_scene(self, beat, error=None):
        self.calls.append(SimpleNamespace(beat=beat, error=error))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def invalid_payload() -> dict:
    p = load_fixture()
    p["beats"] = p["beats"][:2]
    return p


def invalid_error() -> Exception:
    try:
        Storyboard.model_validate(invalid_payload())
    except Exception as exc:  # pydantic ValidationError
        return exc
    raise AssertionError("payload should be invalid")


def test_chain_falls_back_after_two_invalid_attempts():
    bad = ScriptedAuthor("claude", [invalid_error(), invalid_error()])
    good = ScriptedAuthor("gemini", [load_fixture()])
    chain = ChainAuthor([bad, good])
    assert chain.write_storyboard(IDEA, note="n").title_es
    assert chain.last_used == "gemini"
    assert bad.calls[0].error is None
    assert bad.calls[1].error and len(bad.calls[1].error) <= 2000
    assert bad.calls[1].note == "n"


def test_chain_second_attempt_can_succeed_on_same_author():
    a = ScriptedAuthor("claude", [AuthorError("timeout"), load_fixture()])
    b = ScriptedAuthor("gemini", [])
    chain = ChainAuthor([a, b])
    chain.write_storyboard(IDEA)
    assert chain.last_used == "claude" and "timeout" in a.calls[1].error


def test_chain_raises_when_all_fail():
    a = ScriptedAuthor("claude", [AuthorError("x1"), AuthorError("x2")])
    b = ScriptedAuthor("gemini", [AuthorError("y1"), json.JSONDecodeError("bad", "", 0)])
    with pytest.raises(AuthorError) as ei:
        ChainAuthor([a, b]).write_storyboard(IDEA)
    msg = str(ei.value)
    assert "claude" in msg and "x2" in msg and "gemini" in msg


def test_chain_custom_scene_falls_back_and_rejects_empty():
    beat = Storyboard.model_validate(load_fixture()).beats[1]
    a = ScriptedAuthor("claude", ["", "   "])
    b = ScriptedAuthor("gemini", ["code"])
    chain = ChainAuthor([a, b])
    assert chain.write_custom_scene(beat, error="e") == "code"
    assert chain.last_used == "gemini"
    assert a.calls[0].error == "e"


# --- normalize_payload ----------------------------------------------------


def test_normalize_hashtags_strip_prefix_dedupe_truncate():
    raw = load_fixture()
    raw["platform_texts"]["youtube"]["hashtags"] = [
        " python",
        "#Python",
        "##algo ",
        "  # coding",
        "#a",
        "#b",
        "#c",
        "",
    ]
    before = copy.deepcopy(raw)
    out = normalize_payload(raw)
    assert out["platform_texts"]["youtube"]["hashtags"] == [
        "#python",
        "#algo",
        "#coding",
        "#a",
        "#b",
    ]
    assert raw == before  # input untouched
    assert Storyboard.model_validate(out)


def test_normalize_tolerates_missing_platform_texts():
    assert normalize_payload({"x": 1}) == {"x": 1}


# --- Prompts --------------------------------------------------------------


def test_prompt_contains_constraints():
    p = render_prompt(
        load_template("storyboard.md"), idea=IDEA, note="shorter hook", error="prev failure"
    )
    for s in [
        "75",
        "115",
        "title_card",
        "cta",
        "shorter hook",
        "bilingual",
        "prev failure",
        "Two pointers en Python",
        "two pointers, python",
        "18",
        "40",
        "hashtags",
        "code_reveal",
        "array_steps",
        "concept_flow",
        "custom",
    ]:
        assert s in p
    assert "$idea_" not in p and "$note" not in p and "${" not in p


def test_prompt_without_note_or_error_has_no_placeholders():
    p = render_prompt(load_template("storyboard.md"), idea=IDEA, note=None, error=None)
    assert "$" not in p.replace("$$", "")
    assert "None" not in p


def test_custom_scene_prompt_states_sanitizer_rules():
    from bscode_studio.render.html.sanitize import ATTRIBUTES, ELEMENTS, STYLE_PROPERTIES

    beat = Storyboard.model_validate(load_fixture()).beats[1]
    p = render_prompt(
        load_template("custom_scene.md"), beat=beat, error="oops", brand_colors="accent #58A6FF"
    )
    rules = p.split("# Contract", 1)[1]
    # The prompt lists exactly what the sanitizer accepts, so refusals stay rare.
    for name in [*ELEMENTS, *ATTRIBUTES.values(), *STYLE_PROPERTIES]:
        assert name in rules, name
    assert "manim" not in p.lower()
    assert "oops" in p and "#58A6FF" in p and "pill" in p
    assert f"{beat.est_seconds:g} seconds" in p


def test_claude_sees_the_reference_without_any_tool():
    from bscode_studio.terminal_art.brief import fallback_brief

    seen = {}

    def runner(argv, **kw):
        seen.update(argv=argv, **kw)
        done = {"type": "result", "subtype": "success"}
        done["structured_output"] = fallback_brief("Olas del mar").model_dump()
        out = json.dumps({"type": "system"}) + "\n" + json.dumps(done) + "\n"
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

    brief = ClaudeCodeAuthor("claude", runner=runner).describe_reference(b"\xff\xd8jpeg", "Olas")
    assert brief.func == "olas"
    argv = seen["argv"]
    assert argv[argv.index("--tools") + 1] == "" and "stream-json" in argv
    image, text = json.loads(seen["input"])["message"]["content"]
    assert image["source"]["media_type"] == "image/jpeg" and '"Olas"' in text["text"]
