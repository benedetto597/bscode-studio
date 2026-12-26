"""Author backed by the local `claude` CLI (flat-rate plan)."""

from __future__ import annotations

import base64
import json
import subprocess
from typing import Any

from bscode_studio.authoring.base import (
    DEFAULT_BRAND_COLORS,
    AuthorError,
    lyrics_prompt,
    parse_storyboard,
    scene_prompt,
    storyboard_prompt,
    strip_code_fences,
    terminal_art_prompt,
    visuals_prompt,
)
from bscode_studio.ideas.models import Idea
from bscode_studio.lyrics.code import LyricsCode, lyrics_code_schema
from bscode_studio.storyboard.schema import Beat, Storyboard, storyboard_json_schema
from bscode_studio.terminal_art.brief import ArtBrief, brief_schema
from bscode_studio.visuals.brief import VisualPlan, visual_plan_schema

SCENE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"code": {"type": "string"}},
    "required": ["code"],
}


def _image_message(prompt: str, image: bytes) -> str:
    source = {
        "type": "base64",
        "media_type": "image/jpeg",
        "data": base64.b64encode(image).decode("ascii"),
    }
    content = [{"type": "image", "source": source}, {"type": "text", "text": prompt}]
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

    def _argv(self, prompt: str, schema: dict[str, Any]) -> list[str]:
        return [
            self.bin,
            "-p",
            prompt,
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

    def _call(self, prompt: str, schema: dict[str, Any], image: bytes | None = None) -> Any:
        """``image`` (JPEG) travels inside the message, so no file tool is ever enabled."""
        argv, extra = self._argv(prompt, schema), {}
        if image is not None:
            argv[2:3] = ["--input-format", "stream-json", "--verbose"]
            argv[argv.index("--output-format") + 1] = "stream-json"
            extra["input"] = _image_message(prompt, image)
        try:
            proc = self.runner(
                argv,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",  # a stray non-UTF-8 byte must not escape as UnicodeDecodeError
                timeout=self.timeout,
                **extra,
            )
        except subprocess.TimeoutExpired as exc:
            raise AuthorError(f"claude timed out after {self.timeout}s") from exc
        except OSError as exc:
            raise AuthorError(f"could not run claude: {exc}") from exc
        if proc.returncode != 0:
            tail = (proc.stderr or "").strip()[-500:]
            raise AuthorError(f"claude exited with code {proc.returncode}: {tail}")
        try:
            stdout = proc.stdout if image is None else proc.stdout.strip().splitlines()[-1]
            envelope = json.loads(stdout)
        except (TypeError, ValueError, IndexError) as exc:
            raise AuthorError(f"claude stdout is not JSON: {exc}") from exc
        if not isinstance(envelope, dict):
            raise AuthorError("claude envelope is not an object")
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
        self, sb: Storyboard, beats: list[Beat], error: str | None = None
    ) -> VisualPlan:
        payload = self._call(visuals_prompt(sb, beats, error), visual_plan_schema())
        return VisualPlan.model_validate(payload)
