"""Author backed by the local `claude` CLI (flat-rate plan)."""

from __future__ import annotations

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
)
from bscode_studio.ideas.models import Idea
from bscode_studio.lyrics.code import LyricsCode, lyrics_code_schema
from bscode_studio.storyboard.schema import Beat, Storyboard, storyboard_json_schema

SCENE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"code": {"type": "string"}},
    "required": ["code"],
}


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

    def _call(self, prompt: str, schema: dict[str, Any]) -> Any:
        try:
            proc = self.runner(
                self._argv(prompt, schema),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",  # a stray non-UTF-8 byte must not escape as UnicodeDecodeError
                timeout=self.timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise AuthorError(f"claude timed out after {self.timeout}s") from exc
        except OSError as exc:
            raise AuthorError(f"could not run claude: {exc}") from exc
        if proc.returncode != 0:
            tail = (proc.stderr or "").strip()[-500:]
            raise AuthorError(f"claude exited with code {proc.returncode}: {tail}")
        try:
            envelope = json.loads(proc.stdout)
        except (TypeError, ValueError) as exc:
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
