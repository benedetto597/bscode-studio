# bscode-studio MVP Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Phase 1 of the spec. One idea becomes a 30–45 s Manim Short narrated by Edgar. He approves it from his phone, it is uploaded and scheduled on YouTube, and IG/FB/TikTok get a manual publish package. Each video has a validated example pushed to `bscode-examples`.

**Architecture:** A Python package (`src/bscode_studio`) runs two processes: `batch` (Task Scheduler, 02:00) and `serve` (FastAPI panel + serial job queue + publisher loop). Media and DBs live outside git in `BSCODE_DATA_DIR`. The render, voice, captions, metadata, examples and publish modules are each pure or thin wrappers around one external tool (Manim, ffmpeg, faster-whisper, Playwright, git/gh, Google API). The pipeline modules orchestrate them.

**Tech Stack:** Python 3.13, Typer, FastAPI + Jinja2 + HTMX, SQLAlchemy 2 + Alembic, Pydantic v2 + pydantic-settings, Manim CE 0.22.x, ffmpeg, faster-whisper 1.2.x (ctranslate2 has a cp313 win_amd64 wheel, verified), Playwright, google-api-python-client + google-auth-oauthlib, google-genai, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-11-23-bscode-studio-design.md` (read it with this plan; section numbers below refer to it).

## Global Constraints

- Python `>=3.13`; dev on Windows 11 (PowerShell), CI on `ubuntu-latest`. Code, comments, README in English.
- License MIT; public repo `benedetto597/bscode-studio`. Every commit uses the repo-local noreply identity (already configured); never the global gmail.
- Free only. Gemini calls spend Cloud credits: they run only as a fallback, and the README says so.
- No secrets in code, tests, fixtures, logs or commits. `.env` (git-ignored) + `.env.example`; OAuth files only under `BSCODE_SECRETS_DIR`.
- Data dir default `%USERPROFILE%\Documents\Repositorios\bscode-data`; radar DB `$BSCODE_DATA_DIR/bscode.db` opened with `PRAGMA journal_mode=WAL` and `busy_timeout=5000`. The studio only SELECTs `ideas` and UPDATEs `ideas.status`.
- Video: final 1080×1920 @ 30 fps; preview 540×960 @ 15 fps; test 270×480 @ 10 fps. Manim frame: `frame_width=9`, `frame_height=16`. Safe area: nothing essential in the bottom 20 % or right 15 %.
- Voice: accept wav/m4a/mp3/webm/ogg, ≤ 50 MB, 5–180 s. Output: 48 kHz mono WAV, −14 LUFS integrated, −1.5 dBTP, high-pass 80 Hz, `afftdn`, silence trimmed at both ends.
- Whisper: faster-whisper `small`, `device="cpu"`, `compute_type="int8"`, `language="es"`, `word_timestamps=True`.
- Alignment confidence threshold: 0.8 per beat.
- Storyboard: 4–8 beats. The first is `title_card` with `est_seconds ≤ 3`, the last is `cta`. ES narration totals 75–115 words; `on_screen_text` ≤ 6 words. Kinds: `title_card`, `concept_flow`, `code_reveal`, `array_steps`, `cta`, `custom`.
- Custom scene: imports only `manim`, `math`, `numpy`, `random`. No `open`, `exec`, `eval`, `compile`, `__import__`, `os`, `sys`, `subprocess`, `socket`, `pathlib`, `shutil`, `importlib`, `builtins`, and no dunder attribute access. Test render ≤ 120 s. 2 attempts with the error fed back, then fallback to `concept_flow` built from `on_screen_text`.
- Authors: Claude Code first (timeout 300 s), Gemini fallback. Each author gets 2 attempts with an invalid-JSON/validation error before the next author is tried.
- Platform limits: YouTube title ≤ 100, description ≤ 5000, tags ≤ 500 chars total, category `27`, `selfDeclaredMadeForKids=false`. IG/FB/TikTok caption ≤ 2200; hashtags 3–5 (IG hard max 30). Lengths are measured with Python `len()`; the panel JS counter uses `[...s].length`, so both count code points.
- Captions on IG/FB/TikTok are bilingual: ES body, then EN body, then the repo link, the handle and the hashtags. Only the ES body is ever truncated.
- Timezone `America/Tegucigalpa` for display and defaults; everything is stored in UTC.
- Panel is served on `127.0.0.1:8765` and exposed to the tailnet only via `tailscale serve` HTTPS. The app refuses `0.0.0.0`/`::` unless `ALLOW_ALL_INTERFACES=true`. (Builder refinement of spec §8: binding to localhost behind `tailscale serve` is stricter than binding to the Tailscale IP and gives the HTTPS needed for `MediaRecorder`.)
- Publication retries: backoff 60 s, 600 s, 3600 s, then `failed`.
- One CPU-heavy job at a time (render, voice processing).
- Examples repo: `benedetto597/bscode-examples`, layout `<yyyy>/<slug>/`. Python examples run with a 30 s timeout; SQL runs in in-memory SQLite.

## Review Focus

1. **Phone uploads in odd shapes.** Examples: webm/opus from Chrome on the S23, m4a from the native recorder, a 0-byte or 2-second file, a file with a `.wav` name but other content. The expected result is a clear `VoiceInputError` shown in the panel, never a stack trace or a stuck `processing_voice`. Tests go in Task 9 and Task 18.
2. **Spanish text that doesn't match the speech literally.** Examples: accents, `¿¡`, code tokens (`O(n log n)`, `SQL`, `JSON`), numbers ("2026" spoken as words). These must lower confidence and flag the beat, not crash or produce zero-length beats. Tests go in Task 10.
3. **Laptop sleeps or restarts mid-work.** A job left `running`, a publication left `publishing`, or a scheduled time that passed while off. On startup, jobs are marked `failed` ("interrupted") and can be retried. `publishing` rows go to `failed` with a "check YouTube Studio before retrying" message, never an automatic re-upload. Past-due manual items are highlighted. Tests go in Task 16.
4. **Double tap on Approve from the phone.** This happens on a slow tailnet link or with two tabs open. It must create exactly one publication per (draft, platform) and never upload twice. Tests go in Task 16 and Task 18.
5. **Emoji and long texts in the panel editors.** Examples: a title over 100 code points, or emoji in the body. The server rejects over-limit fields with the same counts the JS shows. The rendered caption never exceeds 2200 and never loses the EN block or the link. Tests go in Task 13.

---

## File Structure

```
pyproject.toml  .env.example  .gitignore  LICENSE  README.md
.github/workflows/ci.yml  .github/workflows/nightly.yml
alembic.ini  migrations/env.py  migrations/versions/0001_initial.py
brand/brand.toml  brand/thumbnail.html.j2  brand/fonts/ (OFL fonts + OFL.txt)
scripts/register-tasks.ps1  scripts/tailscale-serve.ps1
docs/adr/0001..0004-*.md  docs/spikes/2026-11-24-cpu-and-cli.md
src/bscode_studio/
  __init__.py  cli.py  config.py  logging_setup.py  doctor.py  brand.py
  db/models.py  db/session.py
  domain/states.py
  ideas/models.py  ideas/radar.py  ideas/local.py  ideas/select.py
  storyboard/schema.py  storyboard/guard.py
  authoring/base.py  authoring/claude_code.py  authoring/gemini.py  authoring/fake.py
  authoring/chain.py  authoring/prompts/storyboard.md  authoring/prompts/custom_scene.md
  authoring/fake_storyboard.json
  render/kinds/{title_card,concept_flow,code_reveal,array_steps,cta,custom}.py
  render/registry.py  render/engine.py  render/worker.py  render/compose.py
  voice/clean.py  voice/transcribe.py  voice/align.py
  captions/ass.py  captions/srt.py
  thumbnail/render.py
  metadata/limits.py  metadata/build.py
  examples/validate.py  examples/repo.py  examples/secrets_scan.py
  publish/base.py  publish/manual.py  publish/youtube.py  publish/youtube_auth.py
  pipeline/batch.py  pipeline/voice_job.py  pipeline/custom_scenes.py
  jobs/queue.py  jobs/publisher_loop.py
  web/app.py  web/routes/{today,drafts,publications,status,ideas}.py
  web/templates/{base,today,draft,publications,status}.html  web/templates/partials/*.html
  web/static/{app.css,recorder.js,htmx.min.js}
tests/conftest.py  tests/fixtures/  tests/unit/...  tests/integration/...
```

Pytest markers: `render` (needs Manim + ffmpeg), `browser` (needs Playwright chromium), `slow` (downloads a whisper model). CI runs everything except `slow` on push; `nightly.yml` runs `slow`.

---

### Task 1: Scaffold, settings, logging redaction, CI

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `.env.example`, `LICENSE`, `src/bscode_studio/__init__.py`, `src/bscode_studio/config.py`, `src/bscode_studio/logging_setup.py`, `.github/workflows/ci.yml`, `tests/conftest.py`
- Test: `tests/unit/test_config.py`, `tests/unit/test_logging_setup.py`

**Interfaces:**
- Produces:
  - `Settings` (pydantic-settings, env prefix none, `.env` file) with fields:
    - `data_dir: Path` (env `BSCODE_DATA_DIR`) and `secrets_dir: Path` (env `BSCODE_SECRETS_DIR`, default `%APPDATA%/bscode-studio/secrets`)
    - `bind_host="127.0.0.1"`, `port=8765`, `allow_all_interfaces=False`
    - `drafts_per_batch=2`, `enabled_lines=["educacion"]`, `author_order=["claude","gemini"]`
    - `claude_bin="claude"`, `gemini_api_key: SecretStr|None`, `gemini_model: str|None`
    - `default_repo_url="https://github.com/benedetto597"`, `examples_repo="benedetto597/bscode-examples"`, `handle="@bscode9711"`
    - `git_author_name: str|None`, `git_author_email: str|None`, `gitleaks_path: Path|None`
    - `timezone="America/Tegucigalpa"`, `schedule_defaults={"youtube":"18:00","instagram":"19:00","facebook":"19:00","tiktok":"20:00"}`
    - `enable_youtube=False`, `manual_idea_boost=20.0`, `min_free_disk_gb=5`
    - derived properties: `radar_db_path`, `studio_db_path`, `media_dir`, `logs_dir`, `examples_clone_dir`
  - `get_settings() -> Settings` (cached).
  - `setup_logging(settings) -> None`.
  - `RedactingFilter(secrets: list[str])`.

- [ ] **Step 1: Write `pyproject.toml`.** Use hatchling with a src layout and the script `bscode-studio = "bscode_studio.cli:app"`.
  - Deps: fastapi, uvicorn[standard], jinja2, python-multipart, sqlalchemy>=2, alembic, pydantic>=2, pydantic-settings, typer, manim>=0.22,<0.23, faster-whisper>=1.2,<1.3, playwright, google-api-python-client, google-auth-oauthlib, google-genai, httpx, tzdata.
  - Extra `dev`: pytest, pytest-cov, ruff.
  - Configure ruff with `line-length=100` and target py313, and register the pytest markers.
  - `.gitignore` covers `.env`, `.venv/`, `media/`, `*.db`, `__pycache__/`, `.pytest_cache/`.
  - `.env.example` lists every Settings env var with placeholder values only.
- [ ] **Step 2: Create a venv and install.** Run `py -3.13 -m venv .venv; .venv\Scripts\pip install -e .[dev]`. Expected: installs without build errors (manim, ctranslate2 wheels).
- [ ] **Step 3: Write failing tests**

```python
def test_defaults_derive_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("BSCODE_DATA_DIR", str(tmp_path))
    s = Settings(_env_file=None)
    assert s.radar_db_path == tmp_path / "bscode.db"
    assert s.studio_db_path == tmp_path / "studio.db"
    assert s.media_dir == tmp_path / "media"
    assert s.bind_host == "127.0.0.1" and s.port == 8765

@pytest.mark.parametrize("host", ["0.0.0.0", "::"])
def test_refuses_all_interfaces_by_default(host):
    with pytest.raises(ValueError):
        Settings(_env_file=None, bind_host=host)
    assert Settings(_env_file=None, bind_host=host, allow_all_interfaces=True).bind_host == host

def test_redacting_filter_masks_known_secrets_and_patterns(caplog):
    f = RedactingFilter(secrets=["s3cr3t-value"])
    rec = logging.LogRecord("x", logging.INFO, "", 0,
        "tok=s3cr3t-value auth=Bearer abc.def.ghi key=AIzaSyA1234567890abcdefghijklmnopqrstu", None, None)
    f.filter(rec)
    msg = rec.getMessage()
    assert "s3cr3t-value" not in msg and "abc.def.ghi" not in msg and "AIza" not in msg
    assert "***" in msg
```

- [ ] **Step 4: Run** `pytest tests/unit -v`. Expected: FAIL (modules missing).
- [ ] **Step 5: Implement `config.py` and `logging_setup.py`.**
  - Patterns to mask:
    - `Bearer \S+`
    - `ya29\.[\w-]+`
    - `AIza[\w-]{35}`
    - `(?i)(token|secret|password|api[_-]?key)=\S+`
    - every non-empty `SecretStr` value in Settings
  - `setup_logging` adds a rotating file handler at `logs_dir/studio.log` (5 MB × 5) plus a console handler, both with the filter.
- [ ] **Step 6: Run** `pytest tests/unit -v`. Expected: PASS.
- [ ] **Step 7: Write `ci.yml`** (push/PR, ubuntu-latest, Python 3.13):
  - `apt-get install ffmpeg libcairo2-dev libpango1.0-dev pkg-config`
  - `pip install -e .[dev]`
  - `playwright install --with-deps chromium`
  - `ruff check .`, `ruff format --check .`, `pytest -m "not slow"`
  - gitleaks: download the pinned release binary v8.30.1 and run `gitleaks detect --no-banner`. Do not use the gitleaks GitHub Action.

  Add `LICENSE` (MIT, "Copyright (c) 2026 Edgar Benedetto").
- [ ] **Step 8: Commit** `git add -A; git commit -m "chore: scaffold package, settings, log redaction, CI"`

### Task 2: Spikes (CPU and CLI facts the plan depends on)

No TDD: this task measures and records results. **Files:** Create `docs/spikes/2026-11-24-cpu-and-cli.md`, `scripts/spikes/` (throwaway; deleted at the end of the task).

- [ ] **Step 1:** Ensure ffmpeg is installed (`winget install Gyan.FFmpeg`) and check that `ffmpeg -version` works in a new shell.
- [ ] **Step 2:** Render time.
  - Write a throwaway Manim scene: 5 beats of 9 s each, with `Text` and `Code` plus 5 boxes and arrows, at 1080×1920 @ 30 fps.
  - Time it with `-qh` and with a custom medium preset, and record wall time. Target ≤ 5 min.
  - If it misses, record which fallback from spec §13 is adopted (set the `final` preset values accordingly).
- [ ] **Step 3:** faster-whisper.
  - Transcribe a ~40 s Spanish recording that Edgar makes on the S23 with `small`/int8 and with `base`/int8. Record wall time and a word-timestamp sample.
  - Pick the default model; `small` unless it takes > 3 min per 45 s.
  - The recording is not committed.
- [ ] **Step 4:** Claude CLI.
  - Run `claude -p "<prompt>" --output-format json --json-schema <schema> --tools "" --no-session-persistence` with a toy schema.
  - Record the exact JSON envelope (which key holds the structured result) and confirm that disabling tools works with `--tools ""`.
  - Run the same command from a Task Scheduler one-shot task to confirm auth works without a console session.
- [ ] **Step 5:** Write the results into the spike doc, with the final values for `RenderPreset.final`, `WHISPER_MODEL`, and the claude argv/envelope. Later tasks read these values. Delete `scripts/spikes/`.
- [ ] **Step 6: Commit** `docs: record CPU and CLI spike results`

### Task 3: Database models, migrations, state machines

**Files:**
- Create: `db/models.py`, `db/session.py`, `domain/states.py`, `alembic.ini`, `migrations/env.py`, `migrations/versions/0001_initial.py`
- Test: `tests/unit/test_states.py`, `tests/integration/test_db.py`

**Interfaces:**
- Produces:
  - Enums (StrEnum):
    - `Platform{youtube,instagram,facebook,tiktok}`
    - `DraftState{authoring,awaiting_voice,processing_voice,ready_for_review,approved,rejected,failed}`
    - `PubStatus{pending,scheduled,publishing,published,rejected,failed,manual}`
    - `JobStatus{queued,running,done,failed}`
    - `ExampleValidation{passed,failed,unverified,skipped}`
  - ORM models `LocalIdea`, `Draft`, `PlatformText`, `Example`, `Publication`, `Job`, `Event`, with the columns of spec §6. `Publication` has `UniqueConstraint(draft_id, platform)`. `Draft.storyboard_json: str`, `Draft.alignment_json: str|None`.
  - `make_engine(path: Path) -> Engine`: SQLite with WAL and `busy_timeout=5000`, plus `foreign_keys=ON`.
  - `session_factory(engine) -> sessionmaker`.
  - `migrate(engine) -> None`: alembic upgrade head.
  - `InvalidTransition(Exception)`
  - `transition_draft(draft: Draft, to: DraftState) -> None`
  - `transition_pub(pub: Publication, to: PubStatus) -> None`
  - `resolve_draft_after_platform_decision(pubs: dict[Platform, PubStatus|None], enabled: set[Platform]) -> DraftState|None`
  - `can_regenerate(pubs: list[PubStatus]) -> bool`
  - `record_event(session, draft_id: str|None, type: str, payload: dict) -> None`

- [ ] **Step 1: Write failing tests**

```python
def test_happy_path_transitions():
    d = Draft(state=DraftState.authoring)
    for s in [DraftState.awaiting_voice, DraftState.processing_voice, DraftState.ready_for_review, DraftState.approved]:
        transition_draft(d, s)
    assert d.state == DraftState.approved

def test_forbidden_transition_raises():
    with pytest.raises(InvalidTransition):
        transition_draft(Draft(state=DraftState.authoring), DraftState.approved)

def test_any_state_can_fail_and_regenerate_returns_to_authoring():
    d = Draft(state=DraftState.ready_for_review)
    transition_draft(d, DraftState.authoring)  # regenerate
    transition_draft(d, DraftState.failed)

def test_draft_approved_when_all_resolved_and_one_approved():
    en = {Platform.youtube, Platform.instagram}
    assert resolve_draft_after_platform_decision({Platform.youtube: PubStatus.scheduled, Platform.instagram: None}, en) is None
    assert resolve_draft_after_platform_decision({Platform.youtube: PubStatus.scheduled, Platform.instagram: PubStatus.rejected}, en) == DraftState.approved
    assert resolve_draft_after_platform_decision({Platform.youtube: PubStatus.rejected, Platform.instagram: PubStatus.rejected}, en) == DraftState.rejected

def test_regenerate_blocked_once_scheduled_or_published():
    assert can_regenerate([PubStatus.manual, PubStatus.rejected])
    assert not can_regenerate([PubStatus.scheduled])
    assert not can_regenerate([PubStatus.publishing])
    assert not can_regenerate([PubStatus.published])
```

  Add `test_db.py` with three tests:
  - `migrate` on a temp file creates all tables;
  - a second `Publication` with the same `(draft_id, platform)` raises `IntegrityError`;
  - `PRAGMA journal_mode` returns `wal`.
- [ ] **Step 2: Run** `pytest tests/unit/test_states.py tests/integration/test_db.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** Write the transition tables as dicts in `domain/states.py`:
  - Draft: `authoring→{awaiting_voice}`, `awaiting_voice→{processing_voice,authoring,rejected}`, `processing_voice→{ready_for_review,awaiting_voice}`, `ready_for_review→{approved,rejected,authoring,processing_voice}`, plus `*→failed` and `failed→{authoring}`.
  - Pub: `pending→{scheduled,publishing,rejected,manual}`, `publishing→{scheduled,published,failed}`, `scheduled→{published,pending,failed}`, `failed→{pending}`, `manual→{published,pending}`.
  - Reschedule moves to `pending`. Write the migration by hand to match the models.
- [ ] **Step 4: Run** the same tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat: add db models, migrations and state machines`

### Task 4: Ideas (radar contract, local ideas, selection)

**Files:**
- Create: `ideas/models.py`, `ideas/radar.py`, `ideas/local.py`, `ideas/select.py`
- Test: `tests/unit/test_select.py`, `tests/integration/test_radar.py`

**Interfaces:**
- Consumes: `LocalIdea`, session (Task 3).
- Produces:
  - `@dataclass(frozen=True) Idea(id, created_at, platform, content_line, language, title_hint, keywords: list[str], evidence: list, score: float, status, source: Literal["radar","manual"])`
  - `RadarRepo(path: Path)`, with `.available() -> bool`, `.fetch_new(lines: list[str]) -> list[Idea]` and `.set_status(idea_id: str, status: str) -> None`. A missing file, missing table or locked DB returns `[]`, or makes `set_status` a no-op, and logs a warning.
  - `add_local_idea(session, title_hint, keywords, content_line="educacion", language="es") -> Idea`
  - `fetch_local_new(session, lines) -> list[Idea]`
  - `set_local_status(session, idea_id, status)`
  - `select_ideas(candidates: list[Idea], recent_keywords: list[set[str]], n: int, manual_boost: float) -> list[Idea]`
  - `count_usable(candidates, recent_keywords) -> int`, which counts candidates that pass the dedupe filter. The panel shows "idea queue low" when it is < 4.

- [ ] **Step 1: Write failing tests**

```python
def idea(id, score, kw, source="radar"):
    return Idea(id=id, created_at="2026-11-24T00:00:00Z", platform="youtube", content_line="educacion",
                language="es", title_hint=id, keywords=kw, evidence=[], score=score, status="new", source=source)

def test_orders_by_score_with_manual_boost():
    got = select_ideas([idea("a", 70, ["sql"]), idea("b", 60, ["etl"], "manual")], [], 2, 20.0)
    assert [i.id for i in got] == ["b", "a"]

def test_skips_ideas_overlapping_recent_keywords():
    # Jaccard >= 0.5 with any keyword set used in the last 30 days -> skipped
    got = select_ideas([idea("a", 90, ["sql", "joins"]), idea("b", 50, ["kafka"])], [{"sql", "joins", "index"}], 2, 0)
    assert [i.id for i in got] == ["b"]

def test_es_preferred_but_en_eligible():
    # radar `language` = audience language of the signal; MVP voice is always ES
    got = select_ideas([idea("en1", 80, ["rag"]), idea("es1", 75, ["etl"])], [], 1, 0)
    assert [i.id for i in got] == ["en1"]  # score wins; language is not a filter
    # the same topic arriving as es + en ideas collapses to one via keyword dedupe

def test_dedupes_within_same_batch():
    got = select_ideas([idea("a", 90, ["dfs"]), idea("b", 80, ["dfs"])], [], 2, 0)
    assert [i.id for i in got] == ["a"]
```

  `test_radar.py` uses a temp `bscode.db` created with the exact contract DDL (spec parent §7) and tests:
  - `fetch_new` parses the JSON `keywords`/`evidence` and filters by `status='new'` and line;
  - `set_status` updates exactly one row;
  - a missing file gives `available() is False` and `fetch_new == []`;
  - a DB locked by another connection holding `BEGIN EXCLUSIVE` makes `fetch_new` return `[]` within ~6 s without raising.
- [ ] **Step 2: Run** them and confirm FAIL. **Step 3: Implement.** `RadarRepo` uses stdlib `sqlite3` with `timeout=5`, sets the WAL pragma on connect, and never runs DDL. **Step 4: Run** them and confirm PASS.
- [ ] **Step 5: Commit** `feat: read radar contract and select ideas`

### Task 5: Storyboard schema and custom-scene guard

**Files:**
- Create: `storyboard/schema.py`, `storyboard/guard.py`, `src/bscode_studio/authoring/fake_storyboard.json`
- Test: `tests/unit/test_schema.py`, `tests/unit/test_guard.py`

**Interfaces:**
- Produces (Pydantic v2 models):
  - Per-kind params:
    - `TitleCardParams(text: str, emphasis: list[str]=[])`
    - `ConceptFlowParams(boxes: list[str] (1..5, each ≤ 18 chars), highlight: int|None)`
    - `CodeRevealParams(language: Literal["python","sql","javascript","java","bash"], code: str (≤ 18 lines, each ≤ 40 chars), highlight_lines: list[int]=[])`
    - `ArrayOp(op: Literal["highlight","swap","pointer","set"], i: int, j: int|None=None, label: str|None=None, value: int|None=None)` and `ArrayStepsParams(values: list[int] (3..10), ops: list[ArrayOp] (1..12); indices in range)`
    - `CtaParams(repo_label: str)`
    - `CustomParams(description: str, code: str|None=None)`
  - `Beat(id: str, kind: Kind, params: dict, narration_es: str, narration_en: str, on_screen_text: str, est_seconds: float)`. A model validator parses `params` into the per-kind model and exposes it as `beat.typed_params`.
  - `ExampleFile(path: str (relative, no `..`, no drive), content: str)`
  - `ExampleBlock(slug: str (^[a-z0-9-]{3,60}$), language: Literal["python","sql","other"], files: list[ExampleFile] (1..6), readme_en: str, summary_es: str, run_command: str)`
  - `PlatformTextDraft(title_es: str, title_en: str, body_es: str, body_en: str, hashtags: list[str])`
  - `Storyboard(title_es, title_en, hook_es, summary_en, keywords: list[str], audio_rights: Literal["original","library_only","none"]="none", repo_url: str|None, beats: list[Beat], example: ExampleBlock|None, platform_texts: dict[Platform, PlatformTextDraft])`
  - `storyboard_json_schema() -> dict` (for `--json-schema` and Gemini)
  - `estimate_seconds(text: str) -> float` = `max(1.5, words / 2.5)`
  - `es_word_count(sb) -> int`
  - `check_custom_scene(code: str) -> list[str]` (empty list = OK). The code must define `def build(scene, duration):`.

- [ ] **Step 1: Write failing tests.**
  - Load `fake_storyboard.json`; it validates and has 5 beats, ES words in [75,115], all 4 platforms.
  - Parametrized rejections, each built by mutating the fixture:
    - 3 beats or 9 beats
    - first beat not `title_card`, or `est_seconds` 3.5
    - last beat not `cta`
    - ES words 74 or 116
    - `on_screen_text` with 7 words
    - `code_reveal` with 19 lines or a 41-char line
    - `array_steps` with op index out of range
    - example path `../x.py` or `C:/x.py`
    - slug `Bad Slug`
    - missing `tiktok` in `platform_texts`
  - Guard tests:
    - accepted: `from manim import *\nimport numpy as np\ndef build(scene, duration):\n    scene.play(Write(Text("hi")), run_time=duration)`
    - rejected (non-empty result): `import os`, `from subprocess import run`, `open("x")`, `eval("1")`, `__import__("os")`, `().__class__.__bases__`, a missing `build`, and a `SyntaxError` (reported, not raised).
  - Also accepted: `import manim.utils.color`. Only the top-level package name is checked against the allowlist.
- [ ] **Step 2: Run**, FAIL. **Step 3: Implement.** The guard walks `ast` nodes:
  - `Import`/`ImportFrom`: the top-level name must be in the allowlist.
  - `Name`/`Call` to a blocked builtin is rejected.
  - Any `Attribute` whose `attr` starts and ends with `__` is rejected.
  - **Step 4: Run**, PASS.
- [ ] **Step 5: Commit** `feat: storyboard schema and custom scene guard`

### Task 6: Authors (Claude Code, Gemini, Fake, chain)

**Files:**
- Create: `authoring/base.py`, `authoring/claude_code.py`, `authoring/gemini.py`, `authoring/fake.py`, `authoring/chain.py`, `authoring/prompts/storyboard.md`, `authoring/prompts/custom_scene.md`
- Test: `tests/unit/test_authors.py`

**Interfaces:**
- Consumes: `Idea` (Task 4), `Storyboard`, `Beat`, `storyboard_json_schema` (Task 5).
- Produces:
  - `class AuthorError(Exception)`
  - `Author` Protocol: `name: str`; `write_storyboard(idea: Idea, note: str|None=None, error: str|None=None) -> Storyboard`; `write_custom_scene(beat: Beat, error: str|None=None) -> str`
  - `ClaudeCodeAuthor(bin: str, timeout: int=300, runner=subprocess.run)`
  - `GeminiAuthor(api_key: str, model: str, client=None)`
  - `FakeAuthor()`
  - `ChainAuthor(authors: list[Author], attempts: int=2)`. Its `.last_used: str` is recorded on the draft as `author_used`.
  - `render_prompt(template: str, **fields) -> str`

- [ ] **Step 1: Write failing tests**

```python
def test_claude_author_builds_argv_and_parses_envelope(fake_runner):
    a = ClaudeCodeAuthor("claude", runner=fake_runner(stdout=ENVELOPE_WITH_FIXTURE))  # envelope shape from spike doc
    sb = a.write_storyboard(IDEA)
    argv = fake_runner.calls[0].args[0]
    assert argv[:2] == ["claude", "-p"] and "--json-schema" in argv and "--output-format" in argv
    assert sb.beats[0].kind == "title_card"

def test_claude_author_timeout_and_nonzero_raise_author_error(fake_runner): ...
def test_claude_author_strips_code_fences_if_result_is_text(fake_runner): ...

def test_chain_falls_back_after_two_invalid_attempts():
    bad = ScriptedAuthor("claude", [ValidationErrorPayload, ValidationErrorPayload])
    good = ScriptedAuthor("gemini", [FIXTURE])
    chain = ChainAuthor([bad, good])
    assert chain.write_storyboard(IDEA).title_es and chain.last_used == "gemini"
    assert bad.calls[1].error  # second attempt received the validation error text

def test_chain_raises_when_all_fail(): ...
def test_gemini_author_passes_schema_and_model(): ...  # client mocked: generate_content(model=..., config with response_mime_type="application/json")
def test_prompt_contains_constraints():
    p = render_prompt(STORYBOARD_TEMPLATE, idea=IDEA, note="shorter hook", error=None)
    for s in ["75", "115", "title_card", "cta", "shorter hook", "bilingual"]: assert s in p
```

- [ ] **Step 2: Run**, FAIL. **Step 3: Implement.**
  - Use the argv and envelope recorded in the Task 2 spike doc.
  - Prompts state every Global Constraint for storyboards and use the brand voice:
    - Spanish, clear, senior-engineer tone, no hype;
    - the hook comes first;
    - the CTA points to the example code;
    - the `example` block holds runnable code matching what `code_reveal` shows;
    - captions are bilingual.
  - `GeminiAuthor` imports `google.genai` lazily.
  - **Step 4: Run**, PASS.
- [ ] **Step 5: Commit** `feat: pluggable authors with fallback chain`

### Task 7: Brand and Manim scene kinds

**Files:**
- Create: `brand/brand.toml`, `brand/fonts/*` (JetBrains Mono + Inter, OFL, with `OFL.txt`), `src/bscode_studio/brand.py`, `render/kinds/*.py`, `render/registry.py`
- Test: `tests/integration/test_kinds.py` (marker `render`)

**Interfaces:**
- Consumes: typed params (Task 5).
- Produces:
  - `Brand(bg, fg, accent, accent2, warn, font_sans, font_mono, handle)` and `load_brand(path: Path) -> Brand`. Defaults: bg `#0d1117`, fg `#e6edf3`, accent `#2f81f7`, accent2 `#3fb950`, warn `#f0883e`.
  - `KindBuilder = Callable[[Scene, BaseModel, float, Brand], None]`. It must consume exactly `duration` seconds of animation, using `scene.wait` for the remainder.
  - `KINDS: dict[str, KindBuilder]` (custom is handled in Task 8).
  - `register_fonts(brand_dir: Path) -> None` (manimpango).

- [ ] **Step 1: Write a failing test.** For each kind, render a one-beat scene with the `test` preset (270×480 @ 10 fps) and `duration=2.0`. Use a minimal `Scene` subclass that calls `KINDS[kind](self, params, 2.0, brand)`. Assert the output mp4 exists and that `ffprobe` duration is within 2.0 ± 0.15 s.
- [ ] **Step 2: Run** `pytest -m render tests/integration/test_kinds.py -v`. FAIL.
- [ ] **Step 3: Implement the five builders.**
  - Lay out within the safe area: content in x ∈ [−4.5, 2.4] and y ∈ [−4.8, 8] in Manim units on a 9×16 frame.
  - `code_reveal` uses Manim `Code` with the brand mono font, types lines with `AddTextLetterByLetter`, and highlights lines with a translucent rectangle.
  - `array_steps` maps each op to one animation step of equal share.
  - Animation time shares are proportional to the number of steps.
- [ ] **Step 4: Run**, PASS. **Step 5: Commit** `feat: brand and Manim scene kinds`

### Task 8: Render engine (subprocess worker, presets, custom scenes)

**Files:**
- Create: `render/engine.py`, `render/worker.py`, `render/kinds/custom.py`, `pipeline/custom_scenes.py`
- Test: `tests/integration/test_engine.py` (marker `render`), `tests/unit/test_custom_scenes.py`

**Interfaces:**
- Consumes: `Storyboard`, `KINDS`, `check_custom_scene`, `Author.write_custom_scene`.
- Produces:
  - `RenderPreset` with `test(270,480,10, timeout=120)`, `preview(540,960,15, timeout=600)` and `final(1080,1920,30, timeout=1800)`. The final values come from the spike doc.
  - `class RenderError(Exception)` carrying `.log_tail: str`.
  - `render_storyboard(sb: Storyboard, durations: list[float], out: Path, preset: RenderPreset, custom_code: dict[str,str], brand_dir: Path) -> Path`. It writes `job.json` next to `out`, runs `[sys.executable, "-m", "bscode_studio.render.worker", job.json]` with the preset timeout, and raises `RenderError` with the last 40 log lines.
  - `resolve_custom_scenes(sb, author: Author, test_render: Callable[[str], None]) -> tuple[Storyboard, dict[str,str]]`. It returns a storyboard where failed custom beats are replaced by `concept_flow(boxes=[on_screen_text])`, plus a map from beat id to accepted code.

- [ ] **Step 1: Write failing tests.**
  - Engine: the fake storyboard with durations `[2,2,2,2,2]` at the `test` preset gives an mp4 of 10 ± 0.3 s with resolution 270×480.
  - Engine: a custom beat whose code loops forever raises `RenderError` within the timeout. Use a test preset with `timeout=10`.
  - Unit (no Manim; `test_render` is a fake):
    - accepted on the first try;
    - the guard fails then succeeds, and the second call receives the guard violations as `error`;
    - two render failures lead to the fallback `concept_flow` with `boxes == [beat.on_screen_text]`.
- [ ] **Step 2: Run**, FAIL. **Step 3: Implement.** The worker uses `tempconfig({"pixel_width", "pixel_height", "frame_rate", "frame_width": 9, "frame_height": 16, "media_dir", "output_file", "background_color": brand.bg, "disable_caching": True})`. Custom code is re-checked with the guard inside the worker, then executed in a namespace holding only `manim.*`, `math`, `numpy as np` and `random`; it calls `build(scene, duration)`. **Step 4: Run**, PASS.
- [ ] **Step 5: Commit** `feat: subprocess render engine with guarded custom scenes`

### Task 9: Voice cleanup (ffmpeg)

**Files:**
- Create: `voice/clean.py`
- Test: `tests/integration/test_clean.py` (marker `render`; needs only ffmpeg)

**Interfaces:**
- Produces:
  - `class VoiceInputError(Exception)` with a user-facing message.
  - `probe(path: Path) -> AudioInfo(duration: float, codec: str, sample_rate: int)`
  - `clean_voice(src: Path, dst: Path) -> LoudnessReport(input_i: float, output_i: float, output_tp: float, duration: float)`
  - `measure_loudness(path: Path) -> float`

- [ ] **Step 1: Write failing tests.** Generate the fixtures with ffmpeg in a `tmp_path` fixture:
  - Accepted inputs: `sine=440` speech-like tones at −30 dBFS with pink noise, with 1 s of silence at each end, in two encodings:
    - wav at 44.1 kHz stereo;
    - webm/opus at 48 kHz.
  - Output checks:
    - 48 kHz mono WAV;
    - `measure_loudness(dst)` within −14 ± 1;
    - true peak ≤ −1.0;
    - duration shorter than the input by ≥ 1.5 s (silence trimmed).
  - Rejected inputs (`VoiceInputError`):
    - a 0-byte file;
    - a 2 s file (below the 5 s minimum);
    - a text file renamed `.wav`;
    - a 181 s file;
    - a file > 50 MB (fake the size via a monkeypatched `stat`).
- [ ] **Step 2: Run**, FAIL. **Step 3: Implement.**
  - Pass 1: `highpass=f=80,afftdn,silenceremove=start_periods=1:start_threshold=-50dB,areverse,silenceremove=start_periods=1:start_threshold=-50dB,areverse,loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json`.
  - Pass 2: the same chain, with `measured_*` values from pass 1's stderr JSON and `linear=true`, plus `-ar 48000 -ac 1`.
  - All ffmpeg calls go through one `run_ffmpeg(args) -> str` helper that raises a typed error with a stderr tail.
  - **Step 4: Run**, PASS.
- [ ] **Step 5: Commit** `feat: voice cleanup and loudness normalization`

### Task 10: Transcription and alignment

**Files:**
- Create: `voice/transcribe.py`, `voice/align.py`
- Test: `tests/unit/test_align.py`, `tests/integration/test_transcribe.py` (marker `slow`)

**Interfaces:**
- Produces:
  - `Word(text: str, start: float, end: float, prob: float)`
  - `transcribe(path: Path, model_size: str = WHISPER_MODEL, language: str = "es") -> list[Word]` (model cached per size)
  - `normalize(token: str) -> str`
  - `BeatTiming(start: float, end: float, confidence: float, words: list[Word])`
  - `align(beat_texts: list[str], words: list[Word], total: float) -> list[BeatTiming]`
  - `nudge(timings: list[BeatTiming], boundary: int, delta: float, min_beat: float = 1.0) -> list[BeatTiming]`
  - `LOW_CONFIDENCE = 0.8`

- [ ] **Step 1: Write failing tests.** Use synthetic `Word` lists; the helper `words("hola mundo ...", start=0, step=0.4)` builds them.
  - An exact match gives confidence 1.0 on all beats. Boundaries equal the first word of each beat, the first start is 0 and the last end is `total`. Timings are contiguous: `t[i].end == t[i+1].start`.
  - `normalize("¿Árbol,") == "arbol"`, `normalize("O(n") == "on"`, `normalize("SQL.") == "sql"`.
  - An ad-lib inserted mid-beat keeps the beat's confidence ≥ 0.8, and the ad-lib words belong to that beat.
  - Beat 2 spoken as "dos mil veintiséis" while the script says "2026" gives that beat confidence < 0.8. The beat still gets a positive duration, interpolated from its neighbours.
  - A completely missing beat (zero matches) gets a duration proportional to its word count between its neighbours, never 0.
  - `nudge(t, 0, +0.5)` moves the boundary between beat 0 and beat 1. A nudge that would make a beat shorter than 1.0 s is clamped.
- [ ] **Step 2: Run**, FAIL. **Step 3: Implement `align`:**

```
script = [(beat_idx, normalize(tok)) for each beat, each token]  (drop empty)
spoken = [normalize(w.text) for w in words]
sm = difflib.SequenceMatcher(a=[s for _, s in script], b=spoken, autojunk=False)
map script index -> spoken index from sm.get_matching_blocks()
beat start = start of first matched spoken word of the beat; confidence = matched/len(beat tokens)
unmatched beats: interpolate start between previous and next known starts, weighted by token counts
force t[0].start = 0, t[-1].end = total, end_i = start_{i+1}; assign each spoken word to the beat whose span contains its start
```

  `transcribe` uses `WhisperModel(model_size, device="cpu", compute_type="int8")` and `model.transcribe(path, language, word_timestamps=True, vad_filter=True)`.
- [ ] **Step 4: Run** `pytest tests/unit/test_align.py -v`, PASS. The slow test generates a 6 s Spanish clip with `espeak-ng -v es` at test time (skipped when espeak-ng is absent; `nightly.yml` apt-installs it), transcribes it with the `tiny` model, and asserts ≥ 3 words with increasing timestamps. No real voice recordings are committed.
- [ ] **Step 5: Commit** `feat: whisper transcription and script alignment`

### Task 11: Captions (ASS burn-in, SRT/VTT)

**Files:**
- Create: `captions/ass.py`, `captions/srt.py`
- Test: `tests/unit/test_captions.py`

**Interfaces:**
- Consumes: `Word`, `BeatTiming`, `Brand`.
- Produces:
  - `group_words(words: list[Word], max_words=5, min_words=2, gap=0.6) -> list[list[Word]]`. It breaks on punctuation, on gaps > 0.6 s, or at 5 words.
  - `build_ass(words: list[Word], brand: Brand, width=1080, height=1920) -> str`. Uses karaoke `\k` tags, font `brand.font_sans`, `MarginV=540`, alignment 2.
  - `words_to_srt(words: list[Word]) -> str`
  - `beats_to_srt(texts: list[str], timings: list[BeatTiming]) -> str`
  - `srt_to_vtt(srt: str) -> str`

- [ ] **Step 1: Write failing tests.**
  - Timestamp formatting: `00:00:01,250` in SRT and `00:00:01.250` in VTT.
  - Grouping: 12 continuous words give groups of sizes [5,5,2]. A gap of 0.7 s forces a break, and so does a word ending in `.`.
  - The ASS output contains `PlayResX: 1080`, `PlayResY: 1920` and the brand font, and each Dialogue line's `\k` durations sum (in centiseconds) to the group's span ± 2.
  - `beats_to_srt` produces cue `i` with exactly `timings[i]` bounds.
  - VTT starts with `WEBVTT`.
- [ ] **Step 2–4:** run (FAIL), implement, run (PASS). **Step 5: Commit** `feat: caption generation`

### Task 12: Final compose and thumbnail

**Files:**
- Create: `render/compose.py`, `thumbnail/render.py`, `brand/thumbnail.html.j2`
- Test: `tests/integration/test_compose.py` (marker `render`), `tests/integration/test_thumbnail.py` (marker `browser`)

**Interfaces:**
- Produces:
  - `compose_final(video: Path, voice: Path, ass: Path, out: Path, music: Path|None = None) -> Path`. Runs with `cwd=out.parent` and refers to `ass` by file name only, so Windows drive colons never reach the `ass=` filter. Output: H.264 `yuv420p`, `-r 30`, AAC 48 kHz 192k, `-movflags +faststart`. Duration is that of the voice. Music, when given, is mixed at `volume=-20dB`.
  - `grab_frame(video: Path, t: float, out: Path) -> Path`
  - `render_thumbnail(title: str, frame: Path, out: Path, brand: Brand, brand_dir: Path) -> Path` produces a 1080×1920 PNG.

- [ ] **Step 1: Write failing tests.**
  - Compose a 3 s `testsrc` video with a 3 s cleaned tone and a 2-cue ASS. Expect 1080×1920, h264, aac, duration 3 ± 0.1. The run must also work when the temp path contains a space and a drive letter (on Windows; skipped on Linux).
  - Thumbnail: the PNG exists, and its IHDR header (read with `struct` from bytes 16–24) gives 1080×1920. A title of 120 chars is clamped with CSS line-clamp; this is not asserted visually, only that no exception is raised.
- [ ] **Step 2–4:** FAIL → implement (Playwright sync API, `page.set_viewport_size({"width":1080,"height":1920})`, template rendered with Jinja, frame embedded as `file://` URI) → PASS.
- [ ] **Step 5: Commit** `feat: final compose and thumbnail`

### Task 13: Metadata builders

**Files:**
- Create: `metadata/limits.py`, `metadata/build.py`
- Test: `tests/unit/test_metadata.py`

**Interfaces:**
- Consumes: `PlatformTextDraft`, `Platform`.
- Produces:
  - `LIMITS: dict[Platform, dict[str,int]]` with the values from Global Constraints.
  - `DISCLOSURE = "Voz sintética (IA) · AI-generated voice"`
  - `validate_field(platform, field, value) -> None`, which raises `ValueError` with the count and the limit.
  - `YouTubeMeta(title_es, description_es, title_en, description_en, tags: list[str], category_id="27")`
  - `build_youtube(t: PlatformTextDraft, repo_url: str, handle: str, synthetic: bool) -> YouTubeMeta`
  - `build_caption(platform: Platform, t: PlatformTextDraft, repo_url: str, handle: str, synthetic: bool) -> str`

- [ ] **Step 1: Write failing tests**

```python
def test_caption_layout_and_order():
    c = build_caption(Platform.instagram, T, "https://github.com/x/y", "@bscode9711", False)
    es, en, link = c.index(T.body_es[:20]), c.index(T.body_en[:20]), c.index("https://github.com/x/y")
    assert es < en < link and c.count("#") <= 5

def test_long_es_body_is_truncated_never_en_or_link():
    t = T.model_copy(update={"body_es": "á" * 5000})
    c = build_caption(Platform.tiktok, t, URL, H, False)
    assert len(c) <= 2200 and T.body_en in c and URL in c and "…" in c

def test_emoji_counted_as_code_points():
    with pytest.raises(ValueError):
        validate_field(Platform.youtube, "title", "🚀" * 101)
    validate_field(Platform.youtube, "title", "🚀" * 100)

def test_youtube_meta():
    m = build_youtube(T, URL, H, synthetic=True)
    assert len(m.title_es) <= 100 and m.title_es.endswith("#Shorts")
    assert URL in m.description_es and URL in m.description_en and DISCLOSURE in m.description_es
    assert sum(len(x) for x in m.tags) <= 500 and m.category_id == "27"

def test_shorts_tag_dropped_if_title_too_long():
    m = build_youtube(T.model_copy(update={"title_es": "x" * 99}), URL, H, False)
    assert len(m.title_es) <= 100
```

- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit** `feat: per-platform metadata builders`

### Task 14: Examples (validate, write, secret scan, publish)

**Files:**
- Create: `examples/validate.py`, `examples/repo.py`, `examples/secrets_scan.py`
- Test: `tests/unit/test_examples_validate.py`, `tests/integration/test_examples_repo.py`

**Interfaces:**
- Consumes: `ExampleBlock`, `ExampleValidation`, Settings.
- Produces:
  - `validate_example(ex: ExampleBlock) -> tuple[ExampleValidation, str]` (status, log).
  - `write_example(ex: ExampleBlock, clone_dir: Path, year: int) -> Path`. Returns the folder `clone_dir/<year>/<slug>`; a collision appends `-2`, `-3`.
  - `regenerate_index(clone_dir: Path) -> None` writes the root `README.md` table (year, slug, title, link), newest first.
  - `scan_secrets(folder: Path, gitleaks: Path|None) -> list[str]`. Uses regexes (AWS key, Google key, private key header, `password=`, `PWD=`, bearer tokens) plus gitleaks `detect --no-git -s folder` when available.
  - `ExamplesRepo(clone_dir: Path, repo: str, author_name: str|None, author_email: str|None, runner=subprocess.run)` with:
    - `.ensure() -> None`: `gh repo view`; if it is missing, `gh repo create <repo> --public --license mit --description "Runnable examples from BSCode videos"`, then clone; set the local git identity when given.
    - `.publish(folder: Path, message: str) -> tuple[str, str]` (sha, url). Runs pull --rebase, add, commit, push. The URL is `https://github.com/<repo>/tree/main/<yyyy>/<slug>`.
  - `class ExamplePublishError(Exception)`

- [ ] **Step 1: Write failing tests.**
  - Validate cases:
    - a Python example printing "ok" passes;
    - `raise SystemExit(1)` fails, with the stderr in the log;
    - `while True: pass` fails with "timeout" in under 35 s;
    - a SQL example (`CREATE TABLE t(a); INSERT INTO t VALUES (1); SELECT * FROM t;`) passes, and invalid SQL fails;
    - `language="other"` gives `unverified`;
    - a `run_command` that does not start with `python ` gives `failed` with the message "unsupported run command".
  - Python runs use `[sys.executable, "-I", file]` with `cwd=tmpdir` and `timeout=30`.
  - Write/index: the folder layout is correct, the collision suffix is applied, and the index lists entries newest first.
  - Secret scan: a file with `AKIA` + 16 chars or `-----BEGIN PRIVATE KEY-----` is flagged, and clean files are not.
  - Repo (integration):
    - Use a local bare repo as "origin" and a fake `gh` runner. `publish` creates a commit authored with the given identity and pushes it to the bare repo.
    - A push failure raises `ExamplePublishError`.
    - A secret hit raises `ExamplePublishError` before any commit.
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit** `feat: per-video examples repo`

### Task 15: Publishers (protocol, manual, YouTube + auth)

**Files:**
- Create: `publish/base.py`, `publish/manual.py`, `publish/youtube.py`, `publish/youtube_auth.py`
- Test: `tests/unit/test_youtube_publisher.py`, `tests/unit/test_manual_publisher.py`

**Interfaces:**
- Consumes: `YouTubeMeta`, `Platform`, `PubStatus`.
- Produces:
  - `PublishContext(draft_id: str, video: Path, thumbnail: Path|None, captions: dict[str, Path], youtube: YouTubeMeta|None, caption_text: str|None, scheduled_at: datetime, synthetic: bool)`
  - `PublishResult(status: PubStatus, external_id: str|None, url: str|None, locked_private: bool=False, quota_units: int=0)`
  - `Publisher` Protocol: `platform: Platform`; `mode: Literal["api","manual"]`; `submit(ctx) -> PublishResult`; `check(external_id: str) -> PublishResult`
  - `ManualPublisher(platform)`. `submit` returns `PublishResult(status=manual)`.
  - `YouTubePublisher(service_factory: Callable[[], Resource])`
  - `QUOTA = {"videos.insert": 1600, "captions.insert": 400, "thumbnails.set": 50, "videos.list": 1}` (verify in Task 20)
  - `run_youtube_auth(secrets_dir: Path) -> None`
  - `load_youtube_service(secrets_dir: Path) -> Resource`, which raises `AuthMissing` with instructions.

- [ ] **Step 1: Write failing tests.** Build a mocked `service_factory` from `MagicMock` with chained `.videos().insert(...).next_chunk()`.
  - The insert body has:
    - `status.privacyStatus == "private"` and `status.publishAt == "2026-11-25T00:00:00Z"` (from a UTC datetime);
    - `selfDeclaredMadeForKids is False` and `containsSyntheticMedia == synthetic`;
    - `snippet.categoryId == "27"`, `snippet.defaultLanguage == "es"`, `snippet.defaultAudioLanguage == "es"`;
    - `localizations["en"]` with the EN title/description;
    - `part` including `snippet,status,localizations`.
  - `MediaFileUpload` is called with `resumable=True` and `mimetype="video/mp4"`.
  - `captions().insert` is called twice (`es` "Español", `en` "English").
  - A `thumbnails().set` that raises `HttpError` still returns success. Quota is summed: 1600 + 800 + 50 + 1.
  - If the follow-up `videos().list(part="status")` shows no `publishAt`, the result has `locked_private=True` and status `scheduled`. This heuristic is confirmed in Task 20.
  - `check()` maps `status.privacyStatus == "public"` to `published`.
  - Manual: `submit` returns `manual` with no network.
- [ ] **Step 2–4:** FAIL → implement → PASS.
  - Auth uses scopes `youtube.upload` and `youtube.force-ssl`, the client file `youtube_client_secret.json` and the token file `youtube_token.json` in `secrets_dir`.
  - `InstalledAppFlow.run_local_server(port=0)`.
  - Credentials refresh automatically and the refreshed token is re-saved.
- [ ] **Step 5: Commit** `feat: YouTube and manual publishers`

### Task 16: Pipelines, job queue, publisher loop

**Files:**
- Create: `pipeline/batch.py`, `pipeline/voice_job.py`, `jobs/queue.py`, `jobs/publisher_loop.py`
- Test: `tests/integration/test_batch.py`, `tests/integration/test_voice_job.py` (marker `render`), `tests/unit/test_queue.py`, `tests/unit/test_publisher_loop.py`

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `Services(settings, session_factory, author: Author, radar: RadarRepo, render=render_storyboard, transcribe=transcribe, publishers: dict[Platform, Publisher], examples: ExamplesRepo)`, a dependency bundle injected everywhere. Tests replace members.
  - `run_batch(svc: Services, now: datetime) -> list[str]`, which returns the new draft ids.
  - `regenerate(svc, draft_id: str, note: str) -> None`
  - `process_voice(svc, draft_id: str, upload: Path) -> None`
  - `rerender_with_timings(svc, draft_id: str, timings: list[BeatTiming]) -> None`
  - `approve(svc, draft_id: str, platform: Platform, scheduled_at: datetime) -> Publication`
  - `reject_platform(svc, draft_id, platform) -> None`
  - `reschedule(svc, publication_id: str, scheduled_at: datetime) -> None`
  - `JobQueue(session_factory)` with `.submit(kind: str, draft_id: str, fn: Callable[[], None]) -> str`, `.start()`, `.stop()` and `.recover() -> int`. It runs a single daemon worker thread.
  - `publisher_tick(svc, now: datetime) -> None`
  - `recover_publications(svc) -> int`
  - `cleanup_media(svc, now: datetime, keep_days: int = 14) -> int`. For drafts whose every publication is `published` or `rejected` and older than 14 days, it deletes everything in `media/<id>/` except `final.mp4`, `thumb.png` and `storyboard.json`. `run_batch` calls it at the end.

- [ ] **Step 1: Write failing tests.**
  - Cleanup: a 15-day-old published draft keeps only the three files; a 13-day-old one and a draft with a `scheduled` publication are untouched.
  - Batch (FakeAuthor, fake render that writes a 1-byte file, temp DBs):
    - 2 ideas create 2 drafts in `awaiting_voice` with 4 `platform_texts` rows each, and the radar statuses become `selected`;
    - re-running creates nothing new (idempotent per idea);
    - an author failure creates a `failed` draft with an error and the batch continues to the next idea;
    - free disk below the minimum (monkeypatched `shutil.disk_usage`) skips the preview and logs it;
    - an example validation failure still reaches `awaiting_voice`, with `Example.validation == failed`.
  - `voice_job` (real ffmpeg, test preset, `transcribe` stubbed to return `words` matching the fixture script):
    - the draft reaches `ready_for_review`;
    - `media/<id>/` contains `voice_clean.wav`, `alignment.json`, `final.mp4`, `captions.es.srt`, `captions.en.srt`, `captions.es.vtt`, `captions.en.vtt`, `burn.ass` and `thumb.png` (thumbnail stubbed if the browser marker is unavailable);
    - a `VoiceInputError` returns the draft to `awaiting_voice` with `error` set.
  - Approve:
    - calling `approve` twice for the same platform returns the same publication, `submit` is called once, and there is no `IntegrityError`;
    - YouTube ends up `scheduled` with `external_id`;
    - the first approval of a draft publishes the example before calling any `submit` (`examples.publish` called once across all platforms), and `repo_url` is set to the folder URL before metadata is rendered;
    - an example publish failure blocks it: the publication goes `failed` with an "example push failed" message, and `submit` is not called;
    - a skipped example does not block;
    - when the last enabled platform is resolved, the draft becomes `approved`; when the first publication becomes `published`, the radar status becomes `used`;
    - rejecting every platform makes the draft `rejected` and the radar status `new`.
  - Queue: two submitted jobs run serially, which you verify with timestamps that do not overlap. After `recover()`, a job left `running` is `failed` with "interrupted".
  - Publisher loop:
    - a `scheduled` YouTube item whose `check` returns public becomes `published`;
    - a `publishing` item older than 30 min becomes `failed` with "check YouTube Studio before retrying", and it is never resubmitted;
    - a failed submit retries at +60 s, +600 s and +3600 s, then becomes `failed`.
- [ ] **Step 2: Run**, FAIL.
- [ ] **Step 3: Implement.**
  - Approve does an atomic claim: `UPDATE publications SET status='publishing' WHERE id=? AND status='pending'` and proceeds only when `rowcount == 1`.
  - YouTube is submitted at approve time; IG/FB/TikTok get `ManualPublisher` in the MVP.
  - All CPU work inside `process_voice` and `rerender_with_timings` runs through `JobQueue`.
- [ ] **Step 4: Run**, PASS. **Step 5: Commit** `feat: batch and voice pipelines, job queue, publisher loop`

### Task 17: CLI, doctor, Windows scripts

**Files:**
- Create: `cli.py`, `doctor.py`, `scripts/register-tasks.ps1`, `scripts/tailscale-serve.ps1`
- Test: `tests/unit/test_cli.py`, `tests/unit/test_doctor.py`

**Interfaces:**
- Consumes: `Services`, `run_batch`, `create_app` (Task 18; `serve` imports it lazily).
- Produces:
  - Typer commands:
    - `batch`
    - `serve`
    - `idea add --title --keywords "a,b" [--line] [--lang]`
    - `draft render <id> [--preset preview|final]`
    - `auth youtube`
    - `doctor`
  - `build_services(settings) -> Services`
  - `Check(name: str, ok: bool, detail: str)` and `run_checks(settings) -> list[Check]`. Checks:
    - ffmpeg and ffprobe;
    - manim import;
    - fonts present;
    - data dir writable;
    - radar DB (a warning only);
    - YouTube token;
    - `gh auth status`;
    - claude binary;
    - `tailscale ip -4`;
    - free disk.

- [ ] **Step 1: Write failing tests.**
  - With Typer `CliRunner` and a temp data dir: `idea add` creates a LocalIdea.
  - `batch` with FakeAuthor (env `BSCODE_AUTHOR_ORDER=fake`) prints the created ids.
  - `doctor` exits non-zero when ffmpeg is missing (`shutil.which` monkeypatched) and prints each check.
  - `serve --host 0.0.0.0` without the flag exits non-zero with a clear message.
- [ ] **Step 2–4:** FAIL → implement → PASS. Add `fake` to the allowed `author_order` values.
- [ ] **Step 5: Write the scripts.**
  - `register-tasks.ps1`: `Register-ScheduledTask` "BSCode Studio Batch", a daily 02:00 trigger, settings `-WakeToRun -StartWhenAvailable`, action `<repo>\.venv\Scripts\bscode-studio.exe batch`.
  - "BSCode Studio Panel": an `-AtLogOn` trigger running `serve`, under the current user, with no stored password. It is idempotent (`-Force`).
  - `tailscale-serve.ps1`: `tailscale serve --bg --https=443 http://127.0.0.1:8765`, then print the `https://<machine>.<tailnet>.ts.net` URL.
  - Verify both by running them once locally: `Get-ScheduledTask "BSCode Studio*"` lists 2 tasks, and `tailscale serve status` shows the proxy.
- [ ] **Step 6: Commit** `feat: CLI, doctor and Windows task scripts`

### Task 18: Approval panel

Use the `frontend-design:frontend-design` skill for the visual direction before writing templates. The panel is mobile-first, one-handed and uses the dark brand palette.

**Files:**
- Create: `web/app.py`, `web/routes/*.py`, `web/templates/**`, `web/static/app.css`, `web/static/recorder.js`, `web/static/htmx.min.js` (vendored 2.x, 0BSD)
- Test: `tests/integration/test_web.py`

**Interfaces:**
- Consumes: `Services`, pipeline functions (Task 16), `LIMITS`/`validate_field` (Task 13), `nudge` (Task 10).
- Produces: `create_app(svc: Services) -> FastAPI`. Routes:
  - `GET /` (Today)
  - `GET /drafts/{id}`
  - `GET /drafts/{id}/media/{name}` (whitelisted names from Task 16 only)
  - `POST /drafts/{id}/voice` (multipart `file`) → 202 + job partial
  - `GET /jobs/{id}` (HTMX partial, polls every 2 s while running)
  - `POST /drafts/{id}/texts/{platform}`
  - `POST /drafts/{id}/beats/{boundary}/nudge` (`delta` ∈ {−0.25, +0.25})
  - `POST /drafts/{id}/platforms/{platform}/approve` (`scheduled_at` local datetime)
  - `POST /drafts/{id}/platforms/{platform}/reject`
  - `POST /publications/{id}/reschedule`
  - `POST /drafts/{id}/regenerate` (`note`)
  - `POST /drafts/{id}/reject`
  - `POST /drafts/{id}/duplicate`
  - `POST /drafts/{id}/example/skip`
  - `GET /publications`
  - `POST /publications/{id}/mark-published` (`url`)
  - `GET /publications/{id}/package` (zip with final.mp4, thumb.png, caption.txt)
  - `GET /status`
  - `POST /ideas`

- [ ] **Step 1: Write failing tests** (TestClient, temp services, FakeAuthor, stubbed jobs):
  - Today lists drafts grouped by state, and shows "idea queue low" when `count_usable < 4`.
  - The draft page shows:
    - one teleprompter text with all `narration_es` joined;
    - the per-beat confidence, with a `low` CSS class under 0.8;
    - four platform tabs;
    - character counters carrying the limits.
  - Uploads:
    - a voice upload returns 202 and enqueues exactly one job;
    - a 0-byte upload returns 422 with the `VoiceInputError` message, and the draft stays in `awaiting_voice`.
  - `media/../../studio.db` returns 404, and so does an unknown media name.
  - Editing texts:
    - posting a 101-code-point emoji title returns 422 with "101/100";
    - a valid edit sets `edited_by_user=True`.
  - Approving and scheduling:
    - two concurrent approve POSTs (threads) produce one publication;
    - `scheduled_at` "2026-11-25T18:00" (local) is stored as `2026-11-26T00:00:00Z`.
  - Regenerate after scheduling returns 409 and offers duplicate.
  - `/status` shows the doctor checks and today's quota units.
- [ ] **Step 2: Run**, FAIL. **Step 3: Implement.**
  - `recorder.js` works in two modes:
    - When `window.isSecureContext && navigator.mediaDevices?.getUserMedia` is available, it records with `MediaRecorder` (`audio/webm;codecs=opus`) and uploads with `fetch`, showing a progress state.
    - Otherwise it shows `<input type="file" accept="audio/*" capture>`.
  - The teleprompter auto-scrolls at 2.5 words/s, with a pause on tap.
  - Character counters use `[...value].length`.
- [ ] **Step 4: Run**, PASS. Manual check: open the panel on the S23 through `tailscale serve`, record a 10 s take, and see the job progress. Record the result in the spike doc (spec §13.4).
- [ ] **Step 5: Commit** `feat: mobile approval panel`

### Task 19: README, ADRs, diagram

**Files:** Create `README.md`, `docs/adr/0001-hybrid-authoring.md`, `0002-single-take-voice.md`, `0003-windows-task-scheduler.md`, `0004-manim-only-mvp.md`

- [ ] **Step 1: Write the four ADRs** (Context / Decision / Alternatives / Consequences) from spec §4.
- [ ] **Step 2: Write the README** (English):
  - pitch and demo GIF placeholder;
  - a Mermaid architecture diagram (spec §5);
  - a daily workflow for Edgar;
  - setup:
    - Python 3.13 venv;
    - `winget install Gyan.FFmpeg`;
    - `playwright install chromium`;
    - `.env` from `.env.example`;
    - YouTube: create a Google Cloud project, enable the YouTube Data API v3, create a Desktop OAuth client, set the consent screen to "In production", run `bscode-studio auth youtube`, then request the API compliance audit;
    - `scripts/tailscale-serve.ps1` and `scripts/register-tasks.ps1`;
  - CLI reference;
  - testing (markers);
  - cost notes (Gemini credits only as fallback);
  - the radar contract (link to parent §7: WAL, status updates);
  - license;
  - "Resumen en español".
- [ ] **Step 3: Verify** that `ruff check .` and `pytest -m "not slow"` are green, and that every command in the README exists (`bscode-studio --help` lists them).
- [ ] **Step 4: Commit** `docs: README with architecture and ADRs`

### Task 20: Acceptance on real accounts (with Edgar)

No new code unless a defect appears; fixes go TDD into the owning task's tests. Edgar performs every sign-in, consent and console step himself.

- [x] **Step 1:** Edgar creates the GitHub repo `benedetto597/bscode-studio` (public); push `main`, then confirm CI is green on GitHub.
- [x] **Step 2:** Edgar creates the Google Cloud project and the OAuth client, puts the client JSON in `BSCODE_SECRETS_DIR`, and runs `bscode-studio auth youtube` (consent in his browser). Then run `bscode-studio doctor`: all checks are OK except the radar warning, if the radar DB is not there yet.
- [x] **Step 3:** Add one manual idea from the phone (`POST /ideas` form), run `bscode-studio batch`, and confirm a draft with a preview appears in the panel on the S23.
- [x] **Step 4:** Edgar records the take on the S23. Confirm the final render, captions, thumbnail and example validation `passed`, and that the total wall time is recorded.
- [x] **Step 5:** Edgar approves YouTube for a time 1 h ahead, and approves IG/FB/TikTok (manual). Verify:
  - the example folder is live on GitHub at the linked URL;
  - the video exists in YouTube Studio, scheduled or "locked private";
  - the actual `status` JSON is recorded. Update the locked-private heuristic and `QUOTA` values in `publish/youtube.py`, with tests, if they differ.
  - the manual package zip downloads on the phone.
- [x] **Step 6:** Write the timings (record + review + approve) into the spike doc and check them against the ≤ 1 h target. Update the README "Known limitations" (audit status, manual platforms).
- [x] **Step 7: Commit** `docs: record MVP acceptance results`

Done 2026-11-30: first Short approved from the S23 panel and scheduled on YouTube (not locked private); bscode-examples created.

---

## Self-review notes

Spec coverage:
- §5 is covered by Tasks 1, 3, 16 and 17; §6 by Task 3.
- §7 by Tasks 4–14 (7.1→4, 7.2→5/6/8, 7.3→16, 7.4→9/10/18, 7.5→8/11/12, 7.6→12, 7.7→13/14, 7.8→13/15).
- §8 by Task 18, §9 by Tasks 15/16, §10 by Tasks 1/16/17, §11 across all tasks, §13 by Tasks 2/18/20.
- Not in this plan: phase 2 (IG/FB/TikTok adapters) and phase 3. They get their own plans after MVP acceptance.
