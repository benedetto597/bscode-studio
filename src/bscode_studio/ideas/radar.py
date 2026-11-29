"""Read-only access to the radar's `ideas` table (spec section 7).

The studio only SELECTs ideas and UPDATEs `ideas.status`. It never runs DDL and
never creates the database file; a missing file, missing table or locked DB
degrades to `[]` / no-op with a logged warning.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from bscode_studio.ideas.models import Idea, parse_json_list

log = logging.getLogger(__name__)

STATUSES = frozenset({"new", "selected", "used", "discarded"})

_COLUMNS = "id, created_at, platform, content_line, language, title_hint, keywords, evidence, score, status"  # noqa: E501


class RadarRepo:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def available(self) -> bool:
        return self.path.is_file()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        # mode=rw: never create the file as a side effect of a read.
        # The journal-mode switch retries about 1.4x the connect timeout when the DB is
        # locked, so 3.5 s here keeps a locked DB under ~5 s overall; busy_timeout is
        # then raised to the contract's 5000 ms for the real queries.
        conn = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=rw", uri=True, timeout=3.5)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            yield conn
        finally:
            conn.close()

    def fetch_new(self, lines: list[str]) -> list[Idea]:
        if not lines:
            return []
        if not self.available():
            log.warning("radar database not found at %s", self.path)
            return []
        marks = ",".join("?" for _ in lines)
        sql = (
            f"SELECT {_COLUMNS} FROM ideas "  # noqa: S608 - placeholders only
            f"WHERE status = 'new' AND content_line IN ({marks})"
        )
        try:
            with self._connect() as conn:
                rows = conn.execute(sql, lines).fetchall()
        except sqlite3.Error as exc:
            log.warning("radar read failed (%s): %s", self.path, exc)
            return []
        return [_to_idea(r) for r in rows]

    def set_status(self, idea_id: str, status: str) -> None:
        if status not in STATUSES:
            raise ValueError(f"invalid idea status: {status!r}")
        if not self.available():
            log.warning("radar database not found at %s; status not updated", self.path)
            return
        try:
            with self._connect() as conn:
                conn.execute("UPDATE ideas SET status = ? WHERE id = ?", (status, idea_id))
                conn.commit()
        except sqlite3.Error as exc:
            log.warning("radar status update failed (%s): %s", self.path, exc)


def _to_idea(row: tuple) -> Idea:
    id_, created_at, platform, line, language, title, keywords, evidence, score, status = row
    return Idea(
        id=id_,
        created_at=created_at,
        platform=platform,
        content_line=line,
        language=language,
        title_hint=title,
        keywords=[str(k) for k in parse_json_list(keywords)],
        evidence=parse_json_list(evidence),
        score=float(score or 0.0),
        status=status,
        source="radar",
    )
