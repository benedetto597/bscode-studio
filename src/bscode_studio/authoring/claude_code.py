"""Author backed by the local `claude` CLI (flat-rate plan)."""

from __future__ import annotations

import base64
import json
import subprocess
from collections.abc import Callable, Sequence
from typing import Any

from bscode_studio.authoring.base import (
    DEFAULT_BRAND_COLORS,
    AuthorError,
    direction_prompt,
    lyrics_prompt,
    parse_storyboard,
    parse_world,
    picture_review_prompt,
    scene_prompt,
    storyboard_prompt,
    strip_code_fences,
    terminal_art_prompt,
    visuals_prompt,
    world_prompt,
    world_review_prompt,
)
from bscode_studio.ideas.models import Idea
from bscode_studio.lyrics.code import LyricsCode, lyrics_code_schema
from bscode_studio.storyboard.schema import Beat, Storyboard, storyboard_json_schema
from bscode_studio.terminal_art.brief import ArtBrief, brief_schema
from bscode_studio.visuals.brief import (
    PictureReview,
    VisualPlan,
    picture_review_schema,
    visual_plan_schema,
)
from bscode_studio.visuals.direct import Direction, direction_schema
from bscode_studio.visuals.meter import spend_tokens
from bscode_studio.world.canvas import SPACE, Canvas, canvas_of
from bscode_studio.world.schema import Scenery

WORLD_TIMEOUT = 900  # a whole world is a long answer
SCENE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"code": {"type": "string"}},
    "required": ["code"],
}


def _review_schema(canvas: Canvas) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {"good": {"type": "boolean"}, "world": canvas.schema()},
        "required": ["good"],
    }


def _normalize_images(image: bytes | Sequence[bytes] | None) -> list[bytes]:
    if image is None:
        return []
    if isinstance(image, (bytes, bytearray, memoryview)):
        return [bytes(image)]
    return [bytes(item) for item in image]


def _image_message(prompt: str, image: bytes | Sequence[bytes]) -> str:
    content: list[dict[str, Any]] = [
        {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/jpeg",
                "data": base64.b64encode(pic).decode("ascii"),
            },
        }
        for pic in _normalize_images(image)
    ]
    content.append({"type": "text", "text": prompt})
    return json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n"


class ClaudeCodeAuthor:
    name = "claude"

    def __init__(
        self,
        bin: str,
        timeout: int = 300,
        runner=subprocess.run,
        brand_colors: str = DEFAULT_BRAND_COLORS,
    ) -> None:
        self.bin = bin
        self.timeout = timeout
        self.runner = runner
        self.brand_colors = brand_colors

    def _argv(self, schema: dict[str, Any]) -> list[str]:
        """The prompt goes by stdin: Windows cuts a command line at 32767 characters."""
        return [
            self.bin,
            "-p",
            "--output-format",
            "json",
            "--json-schema",
            json.dumps(schema),
            "--tools",
            "",
            "--no-session-persistence",
            "--strict-mcp-config",
            "--disable-slash-commands",
        ]

    def _call(
        self,
        prompt: str,
        schema: dict[str, Any],
        image: bytes | Sequence[bytes] | None = None,
        timeout: int | None = None,
        *,
        alone: bool = False,
    ) -> Any:
        """``image`` (one or more JPEGs) travels inside the message, with no file tool enabled.

        ``alone`` leaves out the personal notes and settings of whoever owns this computer.
        """
        pictures = _normalize_images(image)
        argv, message = self._argv(schema), prompt
        if alone:
            argv += ["--setting-sources", ""]
        timeout = max(self.timeout, timeout or 0)
        if pictures:
            argv[2:2] = ["--input-format", "stream-json", "--verbose"]
            argv[argv.index("--output-format") + 1] = "stream-json"
            message = _image_message(prompt, pictures)
        try:
            proc = self.runner(
                argv,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",  # a stray non-UTF-8 byte must not escape as UnicodeDecodeError
                timeout=timeout,
                input=message,
            )
        except subprocess.TimeoutExpired as exc:
            raise AuthorError(f"claude timed out after {timeout}s") from exc
        except OSError as exc:
            raise AuthorError(f"could not run claude: {exc}") from exc
        if proc.returncode != 0:
            tail = (proc.stderr or "").strip()[-500:]
            raise AuthorError(f"claude exited with code {proc.returncode}: {tail}")
        try:
            stdout = proc.stdout.strip().splitlines()[-1] if pictures else proc.stdout
            envelope = json.loads(stdout)
        except (TypeError, ValueError, IndexError) as exc:
            raise AuthorError(f"claude stdout is not JSON: {exc}") from exc
        if not isinstance(envelope, dict):
            raise AuthorError("claude envelope is not an object")
        spend_tokens(envelope.get("usage"))
        if envelope.get("is_error") or envelope.get("subtype", "success") != "success":
            detail = str(envelope.get("result") or envelope.get("subtype") or "")[:500]
            raise AuthorError(f"claude reported an error: {detail}")
        payload = envelope.get("structured_output")
        if payload is None:
            result = envelope.get("result")
            if not isinstance(result, str) or not result.strip():
                raise AuthorError("claude envelope has no structured_output or result")
            try:
                payload = json.loads(strip_code_fences(result))
            except ValueError as exc:
                raise AuthorError(f"claude result is not valid JSON: {exc}") from exc
        return payload

    def write_storyboard(
        self, idea: Idea, note: str | None = None, error: str | None = None
    ) -> Storyboard:
        payload = self._call(storyboard_prompt(idea, note, error), storyboard_json_schema())
        return parse_storyboard(payload)

    def write_custom_scene(self, beat: Beat, error: str | None = None) -> str:
        payload = self._call(scene_prompt(beat, error, self.brand_colors), SCENE_SCHEMA)
        code = payload.get("code") if isinstance(payload, dict) else None
        if not isinstance(code, str) or not code.strip():
            raise AuthorError("claude returned no scene code")
        return strip_code_fences(code)

    def write_lyrics_code(
        self,
        artist: str,
        title: str,
        lines: list[str],
        languages: tuple[str, ...],
        error: str | None = None,
    ) -> LyricsCode:
        payload = self._call(
            lyrics_prompt(artist, title, lines, languages, error), lyrics_code_schema()
        )
        return LyricsCode.model_validate(payload)

    def describe_reference(
        self, image: bytes, hint: str = "", error: str | None = None
    ) -> ArtBrief:
        payload = self._call(terminal_art_prompt(hint, error), brief_schema(), image=image)
        return ArtBrief.model_validate(payload)

    def describe_visuals(
        self,
        sb: Storyboard,
        beats: list[Beat],
        error: str | None = None,
        styles: Sequence[str] = ("objeto_3d",),
        moves: Sequence[str] = ("accion",),
        hints: str = "",
    ) -> VisualPlan:
        prompt = visuals_prompt(sb, beats, error, styles, moves, hints)
        payload = self._call(prompt, visual_plan_schema(styles, moves))
        return VisualPlan.model_validate(payload)

    def choose_look(
        self,
        sb: Storyboard,
        beats: list[Beat],
        styles: Sequence[str],
        looks: Sequence[str],
        error: str | None = None,
        hints: str = "",
    ) -> Direction:
        prompt = direction_prompt(sb, beats, styles, looks, error, hints)
        payload = self._call(prompt, direction_schema(styles, looks))
        return Direction.model_validate(payload)

    def review_picture(
        self,
        image: bytes,
        subject: str,
        motion: str,
        narration: str,
        clip: bool,
        look: str = "objeto_3d",
        move: str = "accion",
    ) -> PictureReview:
        """``image``: a picture, or five moments of a clip side by side."""
        prompt = picture_review_prompt(subject, motion, narration, clip, look, move)
        payload = self._call(prompt, picture_review_schema(), image=image)
        return PictureReview.model_validate(payload)

    def write_world(
        self,
        sb: Storyboard,
        beats: list[Beat],
        check: Callable[[Scenery], list[str]],
        error: str | None = None,
        canvas: Canvas = SPACE,
    ) -> Scenery:
        payload = self._call(
            world_prompt(sb, beats, error, canvas), canvas.schema(), timeout=WORLD_TIMEOUT
        )
        return parse_world(payload, check, sb, beats, canvas)

    def review_world(
        self,
        sb: Storyboard,
        beats: list[Beat],
        world: Scenery,
        sheet: bytes,
        check: Callable[[Scenery], list[str]],
        problems: list[str],
        request: str | None = None,
        error: str | None = None,
    ) -> Scenery | None:
        """A better scenery after looking at its frames, or None when it is already good."""
        canvas = canvas_of(world)
        payload = self._call(
            world_review_prompt(sb, beats, world, problems, request, error),
            _review_schema(canvas),
            image=sheet,
            timeout=WORLD_TIMEOUT,
        )
        better = payload.get("world") if isinstance(payload, dict) else None
        if better is None:
            if request:
                raise AuthorError("claude did not change the world")
            return None
        return parse_world(better, check, sb, beats, canvas)

    def answer(self, prompt: str, schema: dict[str, Any], images: Sequence[bytes] = ()) -> Any:
        """Answer one structured question, optionally looking at JPEG ``images``.

        Its texts are published, so it only knows what ``prompt`` says.
        """
        return self._call(prompt, schema, image=images or None, alone=True)
