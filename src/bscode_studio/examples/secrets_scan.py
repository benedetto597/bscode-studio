"""Secret scan for example folders (regexes + optional gitleaks). Never returns secret values."""

from __future__ import annotations

import logging
import re
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)

_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("aws-access-key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("google-api-key", re.compile(r"AIza[\w-]{35}")),
    ("private-key", re.compile(r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    (
        "credential-assignment",
        re.compile(
            r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key)\b\s*[=:]\s*[\"'][^\"'\s]{8,}[\"']"
        ),
    ),
    ("bearer-token", re.compile(r"Bearer\s+[\w.-]{10,}")),
    ("github-token", re.compile(r"gh[pousr]_[A-Za-z0-9]{36}")),
]


def scan_secrets(folder: Path, gitleaks: Path | None) -> list[str]:
    hits: list[str] = []
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = path.relative_to(folder).as_posix()
        for name, rx in _RULES:
            if rx.search(text):
                hits.append(f"{rel}: {name}")
    if gitleaks is not None and Path(gitleaks).is_file():
        try:
            proc = subprocess.run(
                [str(gitleaks), "detect", "--no-git", "-s", str(folder), "--no-banner"],
                capture_output=True,
                text=True,
                errors="replace",
            )
        except OSError as exc:  # unusable binary: warn, the regex scan above still ran
            log.warning("gitleaks unavailable: %s", exc)
            return hits
        if proc.returncode != 0:
            hits.append("gitleaks: findings reported (run gitleaks locally for details)")
    return hits
