"""Logging configuration with secret redaction."""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler

from pydantic import SecretStr

from bscode_studio.config import Settings

MASK = "***"

_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"Bearer \S+"),
    re.compile(r"ya29\.[\w-]+"),
    re.compile(r"AIza[\w-]{30,}"),  # real keys are 39 chars; lenient lower bound on purpose
    re.compile(r"(?i)(token|secret|password|api[_-]?key)=\S+"),
    # OAuth redirect query values (authorization code, CSRF state, PKCE verifier).
    re.compile(r"(?i)\b(code|state|code_verifier)=[^&\s\"']+"),
]

# Libraries that log OAuth redirect URLs (with the authorization code) at INFO.
# httpx/httpcore log request URLs at INFO; Meta's token calls carry client_secret and code.
_QUIET_LOGGERS = (
    "google_auth_oauthlib",
    "oauthlib",
    "requests_oauthlib",
    "httpx",
    "httpcore",
)


def drop_closed_connections(record: logging.LogRecord) -> bool:
    """Drop asyncio's traceback for a browser that closed its connection (WinError 10054).

    Windows' event loop logs one per closed tab or sleeping phone, and they hide real errors.
    """
    if not record.exc_info or "_call_connection_lost" not in str(record.msg):
        return True
    return not isinstance(record.exc_info[1], ConnectionResetError | ConnectionAbortedError)


class RedactingFilter(logging.Filter):
    """Masks known secret values and common credential patterns in log records."""

    def __init__(self, secrets: list[str]) -> None:
        super().__init__()
        # Longest first so a secret containing another is masked entirely.
        self._secrets = sorted({s for s in secrets if s}, key=len, reverse=True)

    def redact(self, text: str) -> str:
        for secret in self._secrets:
            text = text.replace(secret, MASK)
        for pattern in _PATTERNS:
            text = pattern.sub(MASK, text)
        return text

    def _redact_arg(self, arg: object) -> object:
        if isinstance(arg, str):
            return self.redact(arg)
        if arg is None or isinstance(arg, bool | int | float):
            return arg
        text = str(arg)
        redacted = self.redact(text)
        return arg if redacted == text else redacted

    def filter(self, record: logging.LogRecord) -> bool:
        # Keep args structurally intact (same arity/type): uvicorn's AccessFormatter unpacks
        # record.args, so replacing it with None breaks every access line.
        record.msg = self.redact(str(record.msg))
        if isinstance(record.args, tuple):
            record.args = tuple(self._redact_arg(a) for a in record.args)
        elif isinstance(record.args, dict):
            record.args = {k: self._redact_arg(v) for k, v in record.args.items()}
        try:
            record.getMessage()
        except Exception:  # noqa: BLE001 - mismatched %-args: keep the record loggable
            record.msg = self.redact(f"{record.msg} {record.args!r}")
            record.args = None
        if record.exc_info and not record.exc_text:
            # Pre-render the traceback so Formatter reuses the redacted text.
            record.exc_text = self.redact(logging.Formatter().formatException(record.exc_info))
        elif record.exc_text:
            record.exc_text = self.redact(record.exc_text)
        return True


def _secret_values(settings: Settings) -> list[str]:
    values: list[str] = []
    for name in type(settings).model_fields:
        value = getattr(settings, name)
        if isinstance(value, SecretStr) and value.get_secret_value():
            values.append(value.get_secret_value())
    return values


def setup_logging(settings: Settings) -> None:
    settings.logs_dir.mkdir(parents=True, exist_ok=True)
    redactor = RedactingFilter(_secret_values(settings))
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")

    file_handler = RotatingFileHandler(
        settings.logs_dir / "studio.log",
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    console_handler = logging.StreamHandler()
    for handler in (file_handler, console_handler):
        handler.setFormatter(fmt)
        handler.addFilter(redactor)

    for name in _QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)

    logging.getLogger("asyncio").addFilter(drop_closed_connections)

    # uvicorn's access log has its own handlers and prints OAuth callback query strings.
    logging.getLogger("uvicorn.access").addFilter(redactor)

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(file_handler)
    root.addHandler(console_handler)
