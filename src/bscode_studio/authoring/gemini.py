"""Gemini fallback author (spends Cloud credits: used only after Claude fails)."""

from __future__ import annotations

import json
from typing import Any

from bscode_studio.authoring.base import (
    DEFAULT_BRAND_COLORS,
    AuthorError,
    parse_storyboard,
    scene_prompt,
    storyboard_prompt,
    strip_code_fences,
)
from bscode_studio.ideas.models import Idea
from bscode_studio.storyboard.schema import Beat, Storyboard, storyboard_json_schema

SCENE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"code": {"type": "string"}},
    "required": ["code"],
}


class GeminiAuthor:
    name = "gemini"

    def __init__(
        self, api_key: str, model: str, client=None, brand_colors: str = DEFAULT_BRAND_COLORS
    ) -> None:
        self._api_key = api_key
        self.model = model
        self._client = client
        self.brand_colors = brand_colors

    def _get_client(self):
        if self._client is None:
            from google import genai  # lazy: tests and offline runs never import the SDK

            self._client = genai.Client(api_key=self._api_key)
        return self._client

    def _scrub(self, text: str) -> str:
        return text.replace(self._api_key, "***") if self._api_key else text

    def _generate(self, prompt: str, schema: dict[str, Any]) -> Any:
        try:
            client = self._get_client()
            try:
                response = client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                    config={
                        "response_mime_type": "application/json",
                        "response_json_schema": schema,
                    },
                )
            except Exception:
                # SDK rejected the schema before any response (R13): retry once without it.
                response = client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                    config={"response_mime_type": "application/json"},
                )
        except Exception as exc:
            raise AuthorError(
                self._scrub(f"gemini call failed: {type(exc).__name__}: {exc}")[:500]
            ) from None
        text = getattr(response, "text", None)
        if not isinstance(text, str) or not text.strip():
            raise AuthorError("gemini returned an empty response")
        try:
            return json.loads(strip_code_fences(text))
        except ValueError as exc:
            raise AuthorError(f"gemini response is not valid JSON: {exc}") from exc

    def write_storyboard(
        self, idea: Idea, note: str | None = None, error: str | None = None
    ) -> Storyboard:
        return parse_storyboard(
            self._generate(storyboard_prompt(idea, note, error), storyboard_json_schema())
        )

    def write_custom_scene(self, beat: Beat, error: str | None = None) -> str:
        payload = self._generate(scene_prompt(beat, error, self.brand_colors), SCENE_SCHEMA)
        code = payload.get("code") if isinstance(payload, dict) else None
        if not isinstance(code, str) or not code.strip():
            raise AuthorError("gemini returned no scene code")
        return strip_code_fences(code)
