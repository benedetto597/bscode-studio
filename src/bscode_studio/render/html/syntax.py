"""Pygments-based server-side tokenizer mapping code to BSCode brand CSS classes.

Emits plain ``CodeToken(text, cls)`` objects so Jinja autoescaping handles every
character safely (never builds raw HTML strings or ``Markup`` from source code).
"""

from __future__ import annotations

from dataclasses import dataclass

from pygments import lex
from pygments.lexers import get_lexer_by_name
from pygments.token import Comment, Keyword, Name, Number, String, _TokenType

LANG_EXTENSIONS: dict[str, str] = {
    "python": "py",
    "sql": "sql",
    "javascript": "js",
    "java": "java",
    "bash": "sh",
}

LANG_LABELS: dict[str, str] = {
    "python": "PY",
    "sql": "SQL",
    "javascript": "JS",
    "java": "JAVA",
    "bash": "BASH",
}


@dataclass(frozen=True)
class CodeToken:
    """One syntax-highlighted run within a single line of code."""

    text: str
    cls: str  # CSS class (b-kw, b-fn, b-str, b-num, b-com) or "" for default --fg


def token_class(ttype: _TokenType) -> str:
    """Map a Pygments token type to its brand-palette CSS class (spec §7)."""
    if ttype in Comment:
        return "b-com"
    if ttype in String:
        return "b-str"
    if ttype in Number:
        return "b-num"
    if ttype in Keyword:
        return "b-kw"
    if (
        ttype in Name.Function
        or ttype in Name.Builtin
        or ttype in Name.Class
        or ttype in Name.Decorator
    ):
        return "b-fn"
    return ""


def tokenize_lines(code: str, language: str) -> list[list[CodeToken]]:
    """Tokenize ``code`` with Pygments into per-line lists of ``CodeToken``."""
    source_lines = code.splitlines()
    if not source_lines:
        return []

    lexer = get_lexer_by_name(language, stripnl=False, ensurenl=False)
    rows: list[list[CodeToken]] = [[]]
    for ttype, value in lex(code, lexer):
        cls = token_class(ttype)
        parts = value.split("\n")
        for idx, part in enumerate(parts):
            if idx:
                rows.append([])
            if not part:
                continue
            row = rows[-1]
            if row and row[-1].cls == cls:
                row[-1] = CodeToken(row[-1].text + part, cls)
            else:
                row.append(CodeToken(part, cls))

    rows = rows[: len(source_lines)]
    while len(rows) < len(source_lines):
        rows.append([])
    return rows
