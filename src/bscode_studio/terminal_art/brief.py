"""What the author writes for a reference: two names for the script and the post texts.

The author never writes code. It sees one frame and returns words, which are checked here."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, field_validator, model_validator

from bscode_studio.terminal_art.script import ScriptNames, names_from

_TAG = re.compile(r"^[a-z0-9]{3,24}$")
_BANNED = re.compile(r"https?://|www\.|@|#", re.IGNORECASE)
LIMITS = {"title_es": 80, "title_en": 80, "body_es": 280, "body_en": 280}


class ArtBrief(BaseModel):
    func: str
    subject: str
    title_es: str
    title_en: str
    body_es: str
    body_en: str
    tag: str  # the topic hashtag, without "#"

    @field_validator("title_es", "title_en", "body_es", "body_en")
    @classmethod
    def _text(cls, v: str, info) -> str:
        v = " ".join(v.split())
        if not v or len(v) > LIMITS[info.field_name]:
            raise ValueError(f"{info.field_name} must have 1-{LIMITS[info.field_name]} characters")
        if _BANNED.search(v):
            raise ValueError(f"{info.field_name} must not contain links, handles or hashtags")
        return v

    @field_validator("tag")
    @classmethod
    def _hashtag(cls, v: str) -> str:
        v = v.lstrip("#").lower()
        if not _TAG.match(v):
            raise ValueError("tag must be 3-24 ASCII letters or digits, without spaces")
        return v

    @model_validator(mode="after")
    def _names(self) -> ArtBrief:
        names = ScriptNames(func=self.func, subject=self.subject)
        if names.func == names.subject:
            raise ValueError("func and subject must be different words")
        return self

    @property
    def names(self) -> ScriptNames:
        return ScriptNames(func=self.func, subject=self.subject)


def brief_schema() -> dict[str, Any]:
    fields = list(ArtBrief.model_fields)
    return {
        "type": "object",
        "properties": {name: {"type": "string"} for name in fields},
        "required": fields,
        "additionalProperties": False,
    }


def fallback_brief(hint: str) -> ArtBrief:
    """Good enough texts when no author is available: the draft must not depend on one."""
    names = names_from(hint)
    known = names.func != "escena"
    return ArtBrief(
        func=names.func,
        subject=names.subject,
        title_es=f"{names.func.capitalize()} en la terminal con Python"
        if known
        else "Arte en la terminal con Python",
        title_en="Terminal art with Python",
        body_es="Este programa de Python convierte la escena en caracteres y la anima en tu "
        "terminal. ¿Qué convierto después?",
        body_en="This Python program turns the scene into characters and plays it in your "
        "terminal. What should I convert next?",
        tag=names.func.replace("_", "") if known else "asciiart",
    )
