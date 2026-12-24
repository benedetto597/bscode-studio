"""Run an example in isolation and report whether it works."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath, PureWindowsPath

from bscode_studio.domain.enums import ExampleValidation
from bscode_studio.storyboard.schema import ExampleBlock

LOG_LIMIT = 4000
TIMEOUT_S = 30
_ENV_KEYS = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP")


def _truncate(text: str) -> str:
    return text if len(text) <= LOG_LIMIT else text[:LOG_LIMIT] + "\n...[truncated]"


def _safe_rel(path: str) -> bool:
    win, posix = PureWindowsPath(path), PurePosixPath(path)
    if not path or win.drive or win.root or posix.is_absolute():
        return False
    return ".." not in win.parts and ".." not in posix.parts


def _scrubbed_env() -> dict[str, str]:
    return {k: os.environ[k] for k in _ENV_KEYS if k in os.environ}


def _materialize(ex: ExampleBlock, root: Path) -> set[str] | None:
    names: set[str] = set()
    for f in ex.files:
        if not _safe_rel(f.path):
            return None
        target = root / f.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f.content, encoding="utf-8")
        names.add(PurePosixPath(f.path.replace("\\", "/")).as_posix())
    return names


def _validate_python(ex: ExampleBlock) -> tuple[ExampleValidation, str]:
    cmd = ex.run_command.strip()
    if not cmd.startswith("python "):
        return ExampleValidation.failed, "unsupported run command"
    entry = cmd[len("python ") :].split()[0] if cmd[len("python ") :].split() else ""
    entry_norm = entry.replace("\\", "/")
    if not entry or not _safe_rel(entry):
        return ExampleValidation.failed, f"unsafe or missing entry file: {entry!r}"
    with tempfile.TemporaryDirectory(prefix="bscode-ex-") as tmp:
        names = _materialize(ex, Path(tmp))
        if names is None:
            return ExampleValidation.failed, "unsafe file path in example"
        if PurePosixPath(entry_norm).as_posix() not in names:
            return ExampleValidation.failed, f"entry file not in example files: {entry}"
        try:
            proc = subprocess.run(
                # -I without its -P: the example may import the modules that come with it
                [sys.executable, "-E", "-s", entry_norm],
                cwd=tmp,
                env=_scrubbed_env(),
                capture_output=True,
                text=True,
                errors="replace",
                timeout=TIMEOUT_S,
            )
        except subprocess.TimeoutExpired:
            return ExampleValidation.failed, f"timeout after {TIMEOUT_S}s"
    log = _truncate((proc.stdout or "") + (proc.stderr or ""))
    status = ExampleValidation.passed if proc.returncode == 0 else ExampleValidation.failed
    return status, log


def _validate_sql(ex: ExampleBlock) -> tuple[ExampleValidation, str]:
    ran = 0
    for f in ex.files:
        if not f.path.lower().endswith(".sql"):
            continue
        conn = sqlite3.connect(":memory:")
        try:
            conn.executescript(f.content)
        except sqlite3.Error as exc:
            return ExampleValidation.failed, _truncate(f"{f.path}: {exc}")
        finally:
            conn.close()
        ran += 1
    if not ran:
        return ExampleValidation.failed, "no .sql files in example"
    return ExampleValidation.passed, f"{ran} sql file(s) executed"


def validate_example(ex: ExampleBlock) -> tuple[ExampleValidation, str]:
    """Return (status, log). Python runs isolated with a 30 s timeout; SQL runs in-memory."""
    if ex.language == "python":
        return _validate_python(ex)
    if ex.language == "sql":
        return _validate_sql(ex)
    return ExampleValidation.unverified, "language not auto-validated"
