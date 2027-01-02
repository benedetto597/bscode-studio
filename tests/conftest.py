from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

import pytest

from bscode_studio.config import Settings, get_settings

# A script that borrows these helpers outside pytest must not reach the real studio: the
# fixture below does not run there, and the default folder is the one of the panel.
_SCRATCH = Path(tempfile.gettempdir()) / "bscode-studio-tests"
os.environ["BSCODE_DATA_DIR"] = str(_SCRATCH / "data")
os.environ["BSCODE_SECRETS_DIR"] = str(_SCRATCH / "secrets")


@pytest.fixture(autouse=True)
def _isolated_settings(tmp_path, monkeypatch):
    """Point settings at a temp dir and reset the settings cache around each test.

    The developer's real ``.env`` (e.g. ENABLE_INSTAGRAM=true) must never leak into tests:
    pydantic-settings reads ``model_config["env_file"]`` on each instantiation.
    """
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("BSCODE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("BSCODE_SECRETS_DIR", str(tmp_path / "secrets"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _no_log_handlers_left():
    """Any command run in a test installs handlers tied to that test's captured output."""
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for handler in list(root.handlers):
        if handler not in before:
            root.removeHandler(handler)
            handler.close()


# --- pipeline fixtures (Task 16) --------------------------------------------------------

import json  # noqa: E402
import sqlite3  # noqa: E402
from datetime import UTC, datetime  # noqa: E402
from pathlib import Path  # noqa: E402

from bscode_studio.authoring.fake import FakeAuthor  # noqa: E402
from bscode_studio.db.session import make_engine, migrate, session_factory  # noqa: E402
from bscode_studio.domain.enums import Platform, PubStatus  # noqa: E402
from bscode_studio.ideas.radar import RadarRepo  # noqa: E402
from bscode_studio.pipeline.services import Services  # noqa: E402
from bscode_studio.publish.base import PublishResult  # noqa: E402
from bscode_studio.publish.manual import ManualPublisher  # noqa: E402

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)

RADAR_DDL = """
CREATE TABLE IF NOT EXISTS ideas (
    id TEXT PRIMARY KEY, created_at TEXT, platform TEXT, content_line TEXT, language TEXT,
    title_hint TEXT, keywords TEXT, evidence TEXT, score REAL, status TEXT
)
"""


def make_radar(path: Path, ideas: dict[str, list[str]]) -> RadarRepo:
    conn = sqlite3.connect(path)
    conn.execute(RADAR_DDL)
    for i, (idea_id, kws) in enumerate(ideas.items()):
        conn.execute(
            "INSERT INTO ideas VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                idea_id,
                "2026-11-24T00:00:00Z",
                "github",
                "educacion",
                "es",
                f"title {idea_id}",
                json.dumps(kws),
                "[]",
                90.0 - i,
                "new",
            ),
        )
    conn.commit()
    conn.close()
    return RadarRepo(path)


def radar_status(radar: RadarRepo, idea_id: str) -> str:
    conn = sqlite3.connect(radar.path)
    try:
        return conn.execute("SELECT status FROM ideas WHERE id=?", (idea_id,)).fetchone()[0]
    finally:
        conn.close()


class FakeYouTube:
    platform = Platform.youtube
    mode = "api"
    native_schedule = True

    def can_resume(self, external_id):
        return False

    def __init__(self) -> None:
        self.submits: list = []
        self.checks: list[str] = []
        self.outcomes: list = []  # PublishResult or Exception, consumed per submit
        self.check_result = PublishResult(PubStatus.scheduled, "vid1", "https://y/vid1")

    def submit(self, ctx):
        self.submits.append(ctx)
        if self.outcomes:
            out = self.outcomes.pop(0)
            if isinstance(out, Exception):
                raise out
            return out
        return PublishResult(PubStatus.scheduled, "vid1", "https://y/vid1")

    def check(self, external_id):
        self.checks.append(external_id)
        return self.check_result


class FakeExamples:
    def __init__(self, clone_dir: Path) -> None:
        self.clone_dir = clone_dir
        self.published: list[str] = []
        self.fail: Exception | None = None

    def ensure(self) -> None:
        self.clone_dir.mkdir(parents=True, exist_ok=True)

    def publish(self, folder: Path, message: str):
        if self.fail:
            raise self.fail
        self.published.append(message)
        rel = folder.relative_to(self.clone_dir).as_posix()
        return "sha123", f"https://github.com/x/examples/tree/main/{rel}"


def fake_render(sb, durations, out, preset, custom_code, brand_dir, **kwargs):
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(b"\x00")
    return out


@pytest.fixture
def make_svc(tmp_path):
    engines = []

    def _make(ideas: dict[str, list[str]] | None = None, **overrides) -> Services:
        settings = Settings(_env_file=None, drafts_per_batch=2, min_free_disk_gb=0)
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        engine = make_engine(settings.studio_db_path)
        migrate(engine)
        engines.append(engine)
        radar = make_radar(
            settings.radar_db_path,
            ideas if ideas is not None else {"a": ["sql", "joins"], "b": ["python", "async"]},
        )
        publishers = {
            Platform.youtube: FakeYouTube(),
            Platform.instagram: ManualPublisher(Platform.instagram),
            Platform.facebook: ManualPublisher(Platform.facebook),
            Platform.tiktok: ManualPublisher(Platform.tiktok),
        }
        kwargs = dict(
            settings=settings,
            session_factory=session_factory(engine),
            author=FakeAuthor(),
            radar=radar,
            publishers=publishers,
            examples=FakeExamples(settings.examples_clone_dir),
            render=fake_render,
            clock=lambda: NOW,
        )
        kwargs.update(overrides)
        return Services(**kwargs)

    yield _make
    for e in engines:
        e.dispose()
