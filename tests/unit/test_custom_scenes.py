"""resolve_custom_scenes and the worker environment (no Manim involved)."""

from __future__ import annotations

import json
from importlib import resources

import pytest

from bscode_studio.authoring.base import AuthorError
from bscode_studio.pipeline.custom_scenes import resolve_custom_scenes
from bscode_studio.render.engine import build_worker_env
from bscode_studio.storyboard.schema import KeywordParams, Storyboard

GOOD = '<div class="card" style="padding: 24px">Una onda</div>'
BAD = '<div onclick="steal()">x</div>'


def make_storyboard() -> Storyboard:
    text = (
        resources.files("bscode_studio.authoring")
        .joinpath("fake_storyboard.json")
        .read_text(encoding="utf-8")
    )
    data = json.loads(text)
    beat = {
        "id": "b-custom",
        "kind": "custom",
        "params": {"description": "a wave"},
        "narration_es": "una onda.",
        "narration_en": "a wave.",
        "on_screen_text": "Una onda",
        "est_seconds": 4,
    }
    data["beats"].insert(2, beat)
    return Storyboard.model_validate(data)


class ScriptedAuthor:
    name = "scripted"

    def __init__(self, codes: list[str]):
        self.codes = list(codes)
        self.errors: list[str | None] = []

    def write_storyboard(self, idea, note=None, error=None):  # pragma: no cover
        raise NotImplementedError

    def write_custom_scene(self, beat, error=None) -> str:
        self.errors.append(error)
        return self.codes.pop(0)


def test_accepted_on_first_try():
    sb = make_storyboard()
    author = ScriptedAuthor([GOOD])
    seen: list[str] = []
    out_sb, codes = resolve_custom_scenes(sb, author, lambda b, c: seen.append(c))
    assert codes == {"b-custom": GOOD}
    assert seen == [GOOD]
    assert out_sb.beats == sb.beats
    assert author.errors == [None]


def test_unsafe_fragment_feeds_reason_back_then_succeeds():
    author = ScriptedAuthor([BAD, GOOD])
    rendered: list[str] = []
    _, codes = resolve_custom_scenes(make_storyboard(), author, lambda b, c: rendered.append(c))
    assert codes == {"b-custom": GOOD}
    assert rendered == [GOOD]  # the refused fragment never reached the test render
    assert author.errors[0] is None
    assert "onclick" in (author.errors[1] or "")


def test_two_render_failures_fall_back_to_keyword():
    sb = make_storyboard()
    author = ScriptedAuthor([GOOD, GOOD])

    def failing(beat, code: str) -> None:
        raise RuntimeError("boom in render")

    out_sb, codes = resolve_custom_scenes(sb, author, failing)
    assert codes == {}
    beat = next(b for b in out_sb.beats if b.id == "b-custom")
    assert beat.kind == "keyword"
    assert isinstance(beat.typed_params, KeywordParams)
    assert beat.typed_params.word == "onda"
    assert beat.typed_params.chips == ["Una onda"]
    assert beat.est_seconds == 4
    assert "boom in render" in (author.errors[1] or "")


def test_author_error_counts_as_failed_attempt():
    class Broken(ScriptedAuthor):
        def write_custom_scene(self, beat, error=None) -> str:
            raise AuthorError("no scene")

    out_sb, codes = resolve_custom_scenes(make_storyboard(), Broken([]), lambda b, c: None)
    assert codes == {}
    assert next(b for b in out_sb.beats if b.id == "b-custom").kind == "keyword"


def test_worker_env_is_scrubbed(monkeypatch):
    parent = {
        "PATH": "/bin",
        "SystemRoot": "C:/Windows",
        "TEMP": "t",
        "GEMINI_API_KEY": "secret",
        "GITHUB_TOKEN": "secret",
        "BSCODE_SECRETS_DIR": "s",
        "PYTHONPATH": "x",
    }
    env = build_worker_env(parent)
    assert env["PYTHONIOENCODING"] == "utf-8"
    assert env["TEMP"] == "t"
    assert env["SYSTEMROOT"] == "C:/Windows"
    assert {k.upper() for k in env} <= {
        "PATH",
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "HOME",
        "USERPROFILE",
        "LOCALAPPDATA",
        "APPDATA",
        "PYTHONIOENCODING",
    }
    assert "secret" not in env.values()


def test_worker_env_prepends_winget_links(tmp_path):
    links = tmp_path / "Microsoft" / "WinGet" / "Links"
    links.mkdir(parents=True)
    env = build_worker_env({"PATH": "/bin", "LOCALAPPDATA": str(tmp_path)})
    assert env["PATH"].split(";" if ";" in env["PATH"] else ":")[0] == str(links)


@pytest.mark.parametrize("name", ["test", "preview", "final"])
def test_presets(name):
    from bscode_studio.render.engine import RenderPreset

    p = getattr(RenderPreset, name)
    expected = {
        "test": (270, 480, 10, 120),
        "preview": (540, 960, 15, 600),
        "final": (1080, 1920, 30, 1800),
    }
    assert (p.width, p.height, p.fps, p.timeout) == expected[name]


def _exec_sandboxed(code: str) -> dict:
    from bscode_studio.render.kinds import custom

    proxies = custom._build_proxies()
    ns = custom.build_namespace(proxies)
    ns["__builtins__"] = custom.build_builtins(proxies)
    exec(compile(code, "<t>", "exec"), ns)
    return ns


def test_retry_feedback_includes_render_log_tail():
    from bscode_studio.render.engine import RenderError

    author = ScriptedAuthor([GOOD, GOOD])

    def failing(beat, code: str) -> None:
        raise RenderError("worker exited", "Traceback ... NameError: bogus_name")

    resolve_custom_scenes(make_storyboard(), author, failing)
    assert "NameError: bogus_name" in (author.errors[1] or "")


@pytest.fixture
def _restore_root_handlers():
    import logging

    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for h in list(root.handlers):
        if h not in before:
            root.removeHandler(h)
            h.close()


def test_draft_render_uses_stored_storyboard_only(_restore_root_handlers, monkeypatch, tmp_path):
    from contextlib import contextmanager
    from types import SimpleNamespace

    from typer.testing import CliRunner

    from bscode_studio import cli
    from bscode_studio.pipeline import batch

    sb = make_storyboard()
    draft = SimpleNamespace(storyboard_json=sb.model_dump_json())
    rendered = {}

    @contextmanager
    def session_ctx():
        yield SimpleNamespace(get=lambda model, pk: draft)

    def author_must_not_be_called(*a, **k):
        raise AssertionError("draft render must not call the author")

    def render(sb_, durations, out, preset, codes, brand_dir, **kwargs):
        rendered.update(sb=sb_, codes=codes)

    svc = SimpleNamespace(
        session_factory=session_ctx,
        author=SimpleNamespace(
            write_storyboard=author_must_not_be_called,
            write_custom_scene=author_must_not_be_called,
        ),
        media_dir=lambda d: tmp_path,
        render=render,
        preview_preset="p",
        final_preset="f",
        brand_dir=tmp_path,
    )
    monkeypatch.setattr(cli, "build_services", lambda settings: svc)
    monkeypatch.setattr(batch, "_store_authoring", author_must_not_be_called)
    res = CliRunner().invoke(cli.app, ["draft", "render", "d1"])
    assert res.exit_code == 0, res.output
    assert rendered["codes"] == {}
    assert all(b.kind != "custom" for b in rendered["sb"].beats)  # fell back to concept_flow
    assert draft.storyboard_json == sb.model_dump_json()
