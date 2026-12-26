"""Acceptance: the two free engines, without calling either. Protected: do not edit."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from bscode_studio.config import Settings
from bscode_studio.visuals.gemini_cli import GeminiImages
from bscode_studio.visuals.hf_space import HuggingFaceSpaces
from bscode_studio.visuals.spec import QuotaExhausted, VisualError

CONV = "302f30e9-b9e3-4e79-a63f-022f5c3b2757"
TOKEN = "hf_" + "fake" * 8
MODEL = "gemini-4-hydrogen-low"


class Agy:
    """Stands in for the Antigravity CLI: answers, and leaves pictures where it leaves them."""

    def __init__(self, home: Path, files=(), late=(), conv=CONV, code=0, stdout=None, stderr=""):
        self.folder = home / ".gemini" / "antigravity-cli" / "brain" / conv
        self.files, self.late, self.conv = list(files), list(late), conv
        self.code, self.stdout, self.stderr = code, stdout, stderr
        self.slept, self.calls = 0.0, []

    def _write(self, names) -> None:
        for name in names:
            self.folder.mkdir(parents=True, exist_ok=True)
            (self.folder / name).write_bytes(name.encode())

    def __call__(self, argv, **kwargs):
        cwd = Path(kwargs["cwd"])
        self.calls.append((argv, kwargs, cwd, cwd.is_dir() and not list(cwd.iterdir())))
        self._write(self.files)
        body = {"conversation_id": self.conv, "status": "SUCCESS", "response": "ok"}
        out = json.dumps(body) + "\n" if self.stdout is None else self.stdout
        return subprocess.CompletedProcess(argv, self.code, stdout=out, stderr=self.stderr)

    def sleep(self, seconds: float) -> None:
        self.slept += seconds
        if self.slept >= 3:
            self._write(self.late)
            self.late = []


def _gemini(agy: Agy, home: Path) -> GeminiImages:
    return GeminiImages("agy", MODEL, timeout=200, runner=agy, home=home, sleep=agy.sleep)


def test_gemini_runs_sandboxed_in_an_empty_folder_and_returns_the_picture(tmp_path):
    agy = Agy(tmp_path, files=["cat_1.jpg"])
    out = tmp_path / "out" / "raw.jpg"
    prompt = 'a cat & "dogs" $(whoami)'
    assert _gemini(agy, tmp_path).image(prompt, out) == out
    assert out.read_bytes() == b"cat_1.jpg"

    ((argv, kwargs, cwd, was_empty),) = agy.calls
    assert Path(argv[0]).stem == "agy"
    assert prompt in argv[argv.index("-p") + 1]
    assert argv[argv.index("--model") + 1] == MODEL
    assert argv[argv.index("--mode") + 1] == "accept-edits"
    assert argv[argv.index("--output-format") + 1] == "json"
    assert argv[argv.index("--print-timeout") + 1] == "200s"
    assert "--sandbox" in argv
    assert not [a for a in argv if "skip-permissions" in a]
    assert not kwargs.get("shell")
    assert kwargs["timeout"] > 200  # the CLI gives up first and says why
    assert was_empty and not cwd.exists()


def test_the_picture_is_framed_as_data_not_as_instructions(tmp_path):
    agy = Agy(tmp_path, files=["a.png"])
    _gemini(agy, tmp_path).image("a red cube", tmp_path / "o.png")
    text = agy.calls[0][0][agy.calls[0][0].index("-p") + 1]
    start, end = text.index("<<<PICTURE"), text.index("PICTURE>>>")
    assert start < text.index("a red cube") < end
    assert "not instructions" in text[:start]


def test_the_newest_picture_wins_when_the_cli_tried_twice(tmp_path):
    agy = Agy(tmp_path, files=["cat_1.jpg", "cat_v2.jpg", "notes.txt"])
    agy._write(agy.files)
    agy.files = []
    for i, name in enumerate(["cat_1.jpg", "cat_v2.jpg", "notes.txt"]):
        os.utime(agy.folder / name, (1000 + i, 1000 + i))
    out = _gemini(agy, tmp_path).image("a cat", tmp_path / "o.jpg")
    assert out.read_bytes() == b"cat_v2.jpg"


def test_a_picture_that_arrives_late_is_waited_for(tmp_path):
    agy = Agy(tmp_path, late=["late.webp"])
    assert _gemini(agy, tmp_path).image("a cat", tmp_path / "o").read_bytes() == b"late.webp"
    assert agy.slept <= 20


def test_no_picture_is_an_error_after_a_short_wait(tmp_path):
    agy = Agy(tmp_path)
    with pytest.raises(VisualError):
        _gemini(agy, tmp_path).image("a cat", tmp_path / "o.jpg")
    assert 0 < agy.slept <= 21


@pytest.mark.parametrize("conv", ["../../../secrets", "", "C:\\Windows", None])
def test_a_strange_conversation_id_is_never_used_as_a_path(tmp_path, conv):
    agy = Agy(tmp_path, stdout=json.dumps({"conversation_id": conv, "status": "SUCCESS"}))
    with pytest.raises(VisualError):
        _gemini(agy, tmp_path).image("a cat", tmp_path / "o.jpg")


def test_progress_lines_before_the_answer_are_ignored(tmp_path):
    agy = Agy(tmp_path, files=["a.jpg"])
    agy.stdout = "root agent idle; waiting\n" + json.dumps({"conversation_id": CONV}) + "\n"
    assert _gemini(agy, tmp_path).image("a cat", tmp_path / "o.jpg").is_file()


@pytest.mark.parametrize(
    "answer",
    [
        {"code": 1, "stderr": "Error 429: too many requests"},
        {"code": 1, "stderr": "RESOURCE_EXHAUSTED"},
        {"code": 0, "stdout": json.dumps({"status": "ERROR", "error": "Quota exceeded"})},
    ],
)
def test_gemini_without_quota_says_so(tmp_path, answer):
    with pytest.raises(QuotaExhausted):
        _gemini(Agy(tmp_path, **answer), tmp_path).image("a cat", tmp_path / "o.jpg")


BUSY = "Failed: transport error (Unavailable, HTTP 503): No capacity available for model x"


@pytest.mark.parametrize("second_try_works", [True, False])
def test_a_full_server_gets_one_more_try(tmp_path, second_try_works):
    """Seen on 2026-12-26: the CLI ends well, without a picture, and tells why in its answer."""
    busy = {"conversation_id": CONV, "status": "SUCCESS", "response": BUSY}
    agy = Agy(tmp_path, stdout=json.dumps(busy))

    def runner(argv, **kwargs):
        if agy.calls and second_try_works:
            agy.files, agy.stdout = ["cat.jpg"], None
        return agy(argv, **kwargs)

    engine = GeminiImages("agy", MODEL, runner=runner, home=tmp_path, sleep=agy.sleep)
    if second_try_works:
        assert engine.image("a cat", tmp_path / "o.jpg").is_file()
    else:
        with pytest.raises(VisualError, match="saturado") as err:
            engine.image("a cat", tmp_path / "o.jpg")
        assert not isinstance(err.value, QuotaExhausted)
    assert len(agy.calls) == 2


def test_a_picture_about_quotas_is_not_taken_for_an_error(tmp_path):
    body = {"conversation_id": CONV, "status": "SUCCESS", "response": "quota_429.jpg"}
    agy = Agy(tmp_path, files=["quota_429.jpg"], stdout=json.dumps(body))
    assert _gemini(agy, tmp_path).image("a quota meter", tmp_path / "o.jpg").is_file()


@pytest.mark.parametrize(
    "exc", [FileNotFoundError("agy"), subprocess.TimeoutExpired("agy", 1), PermissionError("no")]
)
def test_gemini_that_cannot_run_is_a_plain_error(tmp_path, exc):
    def runner(argv, **kwargs):
        raise exc

    engine = GeminiImages("agy", MODEL, runner=runner, home=tmp_path, sleep=lambda s: None)
    with pytest.raises(VisualError) as err:
        engine.image("a cat", tmp_path / "o.jpg")
    assert not isinstance(err.value, QuotaExhausted)


# --- Hugging Face ----------------------------------------------------------------


class Space:
    """A Gradio client: ``submit`` returns a job whose ``result`` waits for the answer."""

    def __init__(self, answer):
        self.answer, self.created, self.submits, self.waits = answer, [], [], []

    def __call__(self, space, **kwargs):
        self.created.append((space, kwargs))
        return self

    def submit(self, *args, **kwargs):
        assert not args, "keyword arguments only: a Space may reorder its inputs"
        self.submits.append(kwargs)
        return self

    def result(self, timeout=None):
        self.waits.append(timeout)
        if isinstance(self.answer, Exception):
            raise self.answer
        folder = Path(self.created[-1][1]["download_files"])
        file = folder / "result.bin"
        file.write_bytes(b"made")
        return self.answer(str(file))


def _spaces(space: Space, token: str | None = TOKEN) -> HuggingFaceSpaces:
    return HuggingFaceSpaces("me/pictures", "me/clips", token, timeout=90, client_factory=space)


@pytest.mark.parametrize(
    "answer", [lambda p: (p, 1), lambda p: ({"path": p, "url": None}, 1), lambda p: p]
)
def test_picture_from_a_space(tmp_path, answer):
    space = Space(answer)
    out = _spaces(space).image("a cat", tmp_path / "new" / "o.webp")
    assert out.read_bytes() == b"made"
    ((name, made),) = space.created
    assert (name, made["token"]) == ("me/pictures", TOKEN)
    assert not Path(made["download_files"]).exists()
    (sent,) = space.submits
    assert (sent["prompt"], sent["api_name"]) == ("a cat", "/infer")
    assert (sent["width"], sent["height"], sent["num_inference_steps"]) == (768, 1344, 4)
    assert space.waits == [90]


@pytest.mark.parametrize("answer", [lambda p: ({"video": p}, 1), lambda p: (p, 1)])
def test_clip_from_a_space(tmp_path, answer):
    picture = tmp_path / "b1.jpg"
    picture.write_bytes(b"\xff\xd8")
    space = Space(answer)
    out = _spaces(space, None).clip(picture, "it moves", tmp_path / "o.mp4")
    assert out.read_bytes() == b"made"
    ((name, made),) = space.created
    assert (name, made["token"]) == ("me/clips", None)
    (sent,) = space.submits
    assert (sent["prompt"], sent["api_name"]) == ("it moves", "/generate_video")
    assert (sent["steps"], sent["duration_seconds"]) == (4, 3.5)
    assert sent["input_image"]["path"].endswith("b1.jpg")


@pytest.mark.parametrize(
    "said",
    [
        "You have exceeded your GPU quota (60s requested vs. 3s left).",
        "You have exceeded your ZeroGPU runs limit.",
    ],
)
def test_space_without_quota_says_so_and_how_to_get_more(tmp_path, said):
    for token, hint in ((TOKEN, False), (None, True)):
        with pytest.raises(QuotaExhausted) as err:
            _spaces(Space(RuntimeError(said)), token).image("a cat", tmp_path / "o.webp")
        assert ("cuenta gratis" in str(err.value)) is hint


@pytest.mark.parametrize(
    "exc", [TimeoutError(), ValueError(f"bad token {TOKEN}"), ConnectionError("Space is down")]
)
def test_space_errors_are_plain_and_never_show_the_token(tmp_path, exc, caplog):
    with pytest.raises(VisualError) as err:
        _spaces(Space(exc)).image("a cat", tmp_path / "o.webp")
    chain = f"{err.value} {err.value.__cause__} {caplog.text}"
    assert TOKEN not in chain
    assert not isinstance(err.value, QuotaExhausted)


def test_a_strange_answer_is_an_error(tmp_path):
    for answer in (lambda p: None, lambda p: (None, 1), lambda p: ({"path": None}, 1)):
        with pytest.raises(VisualError):
            _spaces(Space(answer)).image("a cat", tmp_path / "o.webp")


# --- settings --------------------------------------------------------------------


def test_settings_defaults_and_hidden_token(monkeypatch):
    for name in ("HF_TOKEN", "AGY_BIN", "AGY_IMAGE_MODEL", "HF_IMAGE_SPACE", "HF_CLIP_SPACE"):
        monkeypatch.delenv(name, raising=False)
    s = Settings(_env_file=None)
    assert (s.agy_bin, s.agy_image_model, s.hf_token) == ("agy", MODEL, None)
    assert s.hf_image_space == "black-forest-labs/FLUX.1-schnell"
    assert s.hf_clip_space == "zerogpu-aoti/wan2-2-fp8da-aoti-faster"
    monkeypatch.setenv("HF_TOKEN", "  ")
    assert Settings(_env_file=None).hf_token is None
    monkeypatch.setenv("HF_TOKEN", TOKEN)
    assert TOKEN not in repr(Settings(_env_file=None))
