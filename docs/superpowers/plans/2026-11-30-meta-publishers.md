# Meta Publishers (Instagram Reels + Facebook Reels) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the manual Instagram and Facebook packages with official Graph API publishers. Edgar connects Meta once from the panel. After that, approved IG/FB publications go out at their `scheduled_at` with the same safety rules as YouTube.

**Architecture:**
- A small Graph client with Meta error mapping, plus a Meta OAuth flow on `GET /auth/meta/start|callback` that stores a Page token and the IG user id in `BSCODE_SECRETS_DIR/meta_token.json`.
- Two `Publisher` adapters.
- Pipeline changes:
  - Publishers without native scheduling are submitted by the publisher loop when due, not on approve.
  - Adapters checkpoint their pre-publish handle (container / video id) so a crash resumes instead of duplicating.

**Tech Stack:** Python 3.13, httpx (already a dependency), FastAPI, SQLAlchemy, pytest + respx (new dev dependency).

**Spec:** `docs/superpowers/specs/2026-11-30-social-publishers-design.md` (§2–§7). TikTok is out of scope; it gets its own plan once the account exists.

## Global Constraints

- **Meta app:**
  - App "BSCode Studio" is in Development mode; Edgar is admin.
  - `META_APP_ID` goes in `.env` (placeholder only in `.env.example`). `META_APP_SECRET` is only ever in `.env`, typed `SecretStr`, never logged, never printed, never in tests (use fake values).
- **Callback:** the redirect URI is exactly the `META_REDIRECT_URI` setting (Edgar's value: `https://benedetto.tail40eac4.ts.net/auth/meta/callback`). The route path is exactly `/auth/meta/callback`; strict mode means byte-for-byte equality.
- **Requested scopes:** `instagram_basic,instagram_content_publish,pages_show_list,pages_read_engagement,pages_manage_posts,business_management`.
- **Accounts:**
  - Page named by `META_PAGE_NAME` (default `BSCode`), or `META_PAGE_ID` if set.
  - Its `instagram_business_account` is the IG account (bscode.dev).
- **Graph:**
  - Base URL `https://graph.facebook.com/{META_GRAPH_VERSION}`; uploads go to `https://rupload.facebook.com`.
  - The version is a setting; its default is confirmed in Task 4.
- **Contract unchanged:**
  - The `Publisher` protocol.
  - `PublishError(message, retryable)`.
  - Never re-submit a publication whose `external_id` is a published id.
  - Retry backoff 60/600/3600 s.
  - Warnings go to Events.
- **Captions:** `build_caption` output (≤ 2200 chars, 3–5 hashtags, ES then EN, link + handle `@bscodedev`). Synthetic-voice disclosure goes in the caption text, because Meta has no API flag for it.
- **Tests:** no network (httpx mocked with respx). Times are UTC-aware. Feature flags `ENABLE_INSTAGRAM`, `ENABLE_FACEBOOK` default `false`; when off or not connected, the platform keeps `ManualPublisher`.

## Review Focus

1. **Expired or revoked Meta token** (Graph error code 190). The publication fails non-retryable with "Reconecta Meta en el panel", the status page shows "desconectado", and there is no retry storm. Tested in Task 2 and Task 8.
2. **Crash after the container/video exists but before publish.** On restart the publication resumes from its checkpoint and publishes once, never twice. Tested in Task 5, Task 6 and Task 7.
3. **IG container never reaches FINISHED, or hits `ERROR`/`EXPIRED`.** Polling is bounded at 10 min. The publication fails with the Graph status message, retryable only if `IN_PROGRESS` timed out. Tested in Task 5.
4. **Approve far in the future.** Nothing is uploaded at approve time. The loop submits at `scheduled_at`, and a past-due item (laptop asleep) goes out on the next tick. Tested in Task 7.
5. **OAuth callback replay, or a mismatched or old `state`.** Returns 400 and writes no token. A `?error=access_denied` callback shows a Spanish message. Tested in Task 3.

---

### Task 1: Settings, token store, test tooling

**Files:**
- Modify: `src/bscode_studio/config.py`, `.env.example`, `pyproject.toml` (dev: `respx`), `src/bscode_studio/publish/youtube_auth.py` (use the shared store)
- Create: `src/bscode_studio/publish/token_store.py`
- Test: `tests/unit/test_config.py`, `tests/unit/test_token_store.py`

**Interfaces:**
- Produces:
  - Settings fields:
    - `enable_instagram: bool = False`, `enable_facebook: bool = False`
    - `meta_app_id: str | None`, `meta_app_secret: SecretStr | None`
    - `meta_redirect_uri: str | None`
    - `meta_graph_version: str = "v23.0"`
    - `meta_page_name: str = "BSCode"`, `meta_page_id: str | None`

    Blank values become None.
  - `save_json_atomic(path: Path, data: dict) -> None` (uuid temp file in the same dir, `os.replace`, 0o600 best-effort) and `load_json(path: Path) -> dict | None`, both in `token_store.py`. `youtube_auth._save_token` delegates to `save_json_atomic`.

- [ ] Step 1: Tests:
  - `test_meta_settings_defaults`: flags false, version "v23.0", page name "BSCode", blanks → None.
  - `test_meta_secret_is_secretstr_and_redacted`: the secret value is masked by `setup_logging`'s filter.
  - `test_save_json_atomic_keeps_old_file_on_failure`: patch `json.dumps` to raise; the old content is intact.
  - `test_load_json_missing_or_corrupt_returns_none`.
- [ ] Step 2: Run → FAIL. Step 3: Implement.
- [ ] Step 4: `.env.example` gets `META_APP_ID=your-meta-app-id`, `# META_APP_SECRET=` (comment only), `META_REDIRECT_URI=https://<machine>.<tailnet>.ts.net/auth/meta/callback`, the flags, and the page name.
- [ ] Step 5: Run the unit tests → PASS. Commit `feat: meta settings and shared token store`.

### Task 2: Graph client with error mapping

**Files:** Create `src/bscode_studio/publish/meta_graph.py`; Test `tests/unit/test_meta_graph.py`

**Interfaces:**
- Produces:
  - `class MetaAuthError(PublishError)`: always non-retryable; message "Reconecta Meta en el panel (token inválido o revocado)".
  - `GraphClient(version: str, token: str, http: httpx.Client | None = None, timeout: float = 60)`, with methods:
    - `get(path: str, **params) -> dict`
    - `post(path: str, data: dict | None = None, params: dict | None = None) -> dict`
    - `rupload(url: str, file: Path, offset: int = 0, extra_headers: dict | None = None) -> dict`
  - The token is sent as the `Authorization: Bearer` header, never in the query string. Error messages never contain the token or full URLs with query strings.

- [ ] Step 1: Tests (respx):
  - 200 → JSON.
  - Error `{"error":{"code":190}}` → `MetaAuthError`.
  - `{"error":{"code":4,"is_transient":true}}` → `PublishError` retryable.
  - Code 100 (invalid parameter) → non-retryable, and the message includes the Graph `message`.
  - HTTP 500/502/503 and 429 → retryable.
  - `httpx.ConnectError` / `ReadTimeout` → retryable.
  - Bearer header present, and `access_token` never appears in `str(exc)`.
  - `rupload` sends headers `Authorization: OAuth <token>`, `offset`, `file_size` and streams the file.
- [ ] Step 2: FAIL. Step 3: Implement. Retryable Graph codes: `{1, 2, 4, 17, 32, 341, 368, 613}` or `is_transient`.
- [ ] Step 4: PASS. Commit `feat: graph api client with error mapping`.

### Task 3: Meta OAuth flow + panel routes

**Files:**
- Create: `src/bscode_studio/publish/meta_auth.py`, `src/bscode_studio/web/routes/auth_meta.py`
- Modify: `src/bscode_studio/web/app.py` (include router), `web/templates/status.html`, `web/routes/status.py`
- Test: `tests/unit/test_meta_auth.py`, `tests/integration/test_web_auth_meta.py`

**Interfaces:**
- Consumes: `GraphClient`, `save_json_atomic`/`load_json`, Settings.
- Produces:
  - `@dataclass MetaToken(page_id: str, page_name: str, page_token: str, ig_user_id: str | None, ig_username: str | None, user_token_expires_at: datetime | None)`
  - `auth_url(settings, state: str) -> str`: `https://www.facebook.com/{version}/dialog/oauth?client_id=…&redirect_uri=…&state=…&scope=…&response_type=code`.
  - `exchange_code(settings, code: str, http: httpx.Client | None = None) -> MetaToken`, in four steps:
    1. `GET /oauth/access_token` (code → short-lived user token).
    2. `GET /oauth/access_token?grant_type=fb_exchange_token` (long-lived).
    3. `GET /me/accounts?fields=id,name,access_token`: select the page by `meta_page_id`, else by `meta_page_name`; no match → `AuthMissing("Página '<name>' no encontrada…")`.
    4. `GET /{page_id}?fields=instagram_business_account{id,username}`.
  - `save_meta_token(secrets_dir, token)` and `load_meta_token(secrets_dir) -> MetaToken`. The latter raises `AuthMissing` when the token is absent or corrupt.
  - `StateStore` (in-memory, single-use, 10 min TTL; `issue() -> str`, `consume(state) -> bool`).
  - Routes:
    - `GET /auth/meta/start` → 302 to `auth_url`. Requires `meta_app_id` and `meta_redirect_uri`, else 400 with a Spanish message.
    - `GET /auth/meta/callback` → validate state; exchange in the threadpool; save; 302 to `/status?meta=ok`.
- [ ] Step 1: Tests:
  - `auth_url` contains the exact `redirect_uri` (url-encoded) and the scope list.
  - `exchange_code` happy path (respx, 4 calls), saving `ig_user_id`.
  - Page not found → AuthMissing.
  - Callback with an unknown state → 400 and no file written.
  - Reused state → 400.
  - `?error=access_denied` → 400 with "Conexión con Meta cancelada".
  - Happy callback → token file exists, mode-independent check, and studio.log does not contain `page_token`/`code`.
  - The status page shows "Meta: conectado (BSCode · @bscode.dev)" or "Meta: no conectado" plus a "Conectar Meta" link.
  - Note: the callback is a GET, so the same-origin POST guard does not apply; TrustedHost already allows `*.ts.net`.
- [ ] Step 2: FAIL. Step 3: Implement. Step 4: PASS. Commit `feat: connect meta from the panel`.

### Task 4: Connect Meta and spike the endpoints (with Edgar; no publishing)

No TDD; this records facts. **Files:** Create `docs/spikes/2026-12-meta-graph.md`.

- [ ] Step 1: Edgar sets `META_APP_SECRET` and `META_REDIRECT_URI` in `.env` and restarts the panel. He opens `https://benedetto.tail40eac4.ts.net/auth/meta/start` and consents. The status page shows "conectado".
- [ ] Step 2: Using a throwaway script with the stored token, and **without publishing anything**:
  - **(a)** IG container for a 5 s test MP4 with `media_type=REELS, upload_type=resumable` → `rupload` → poll `status_code` until FINISHED. Record the field names and timings. Do not call `media_publish`; the container expires after 24 h.
  - **(b)** FB `video_reels?upload_phase=start` → `rupload` → **do not** call `finish`. Record the response shapes.
  - **(c)** Confirm the current Graph version; update the `meta_graph_version` default if needed.
  - **(d)** Check whether IG accepts `thumb_offset` (ms) for the cover.
- [ ] Step 3: Write the facts into the spike doc. Commit `docs: meta graph spike`.

### Task 5: InstagramReelsPublisher

**Files:** Create `src/bscode_studio/publish/instagram.py`; Test `tests/unit/test_instagram_publisher.py`

**Interfaces:**
- Consumes: `GraphClient`, `load_meta_token`, `PublishContext` (Task 7 adds `checkpoint` and `resume_id`).
- Produces: `InstagramReelsPublisher(client_factory: Callable[[], tuple[GraphClient, MetaToken]], poll_interval: float = 5, poll_timeout: float = 600, sleep=time.sleep)`, with:
  - `platform = Platform.instagram`, `mode = "api"`, `native_schedule = False`
  - `submit(ctx)`, `check(external_id)`
  - `can_resume(external_id) -> bool`: true for ids starting with `igc:`.

`submit` steps:
1. If `ctx.resume_id` starts with `igc:`, skip to step 3 with that container.
2. Otherwise:
   - `POST /{ig_user_id}/media` with `media_type=REELS, upload_type=resumable, caption=ctx.caption_text, share_to_feed=true, thumb_offset=<ms>`.
   - Call `ctx.checkpoint("igc:<container_id>")` immediately.
   - `rupload` to `https://rupload.facebook.com/ig-api-upload/{version}/{container_id}`.
3. Poll `GET /{container_id}?fields=status_code,status` until `FINISHED`:
   - `ERROR`/`EXPIRED` → non-retryable, with the status text.
   - Timeout → retryable.
4. `POST /{ig_user_id}/media_publish?creation_id=…` → media id.
5. `GET /{media_id}?fields=permalink`.
6. Return `PublishResult(published, external_id=<media_id>, url=permalink)`.

`check(id)`:
- `igc:` ids → `pending` with the warning "contenedor sin publicar".
- Otherwise `GET /{id}?fields=permalink` → published; 404/code 100 → failed.

- [ ] Step 1: Tests (fake GraphClient recording calls):
  - Happy path with the exact params; checkpoint called once with `igc:…` before the upload.
  - Resume with `resume_id="igc:C1"`: no new container, publishes C1.
  - `ERROR` status → non-retryable.
  - Poll timeout (fake sleep, `poll_timeout=1`) → retryable.
  - `MetaAuthError` propagates as non-retryable.
  - A caption > 2200 is never produced, because it comes from `build_caption`; assert passthrough.
- [ ] Step 2: FAIL. Step 3: Implement. Step 4: PASS. Commit `feat: instagram reels publisher`.

### Task 6: FacebookReelsPublisher

**Files:** Create `src/bscode_studio/publish/facebook.py`; Test `tests/unit/test_facebook_publisher.py`

**Interfaces:** `FacebookReelsPublisher(client_factory, poll_interval=5, poll_timeout=600, sleep=time.sleep)`, with:
- `platform = Platform.facebook`, `mode = "api"`, `native_schedule = False`
- `can_resume`: true for `fbv:` ids.

`submit` steps:
1. Unless resuming:
   - `POST /{page_id}/video_reels?upload_phase=start` → `video_id`.
   - `ctx.checkpoint("fbv:<video_id>")`.
   - `rupload` to `https://rupload.facebook.com/video-upload/{version}/{video_id}`.
2. Finish: `POST /{page_id}/video_reels?upload_phase=finish&video_id=…&video_state=PUBLISHED&description=<caption>`.
3. Poll `GET /{video_id}?fields=status,permalink_url` until `status.video_status` is `ready`/`published`:
   - `error` → non-retryable.
   - Timeout → retryable.
4. Return `published`, with `external_id=video_id` and `url=https://www.facebook.com{permalink_url}` when relative.

On resume with `fbv:<id>`:
1. `GET /{id}?fields=status`.
2. If the upload phase is incomplete, re-upload with `offset=0`; then run finish.
3. If already published, return published without calling finish again.

- [ ] Step 1: Tests:
  - Happy path, exact params, checkpoint before the upload.
  - Resume, upload already complete → finish once.
  - Resume, already published → no finish call.
  - Error status → non-retryable.
  - 190 → MetaAuthError.
- [ ] Step 2–4: FAIL → implement → PASS. Commit `feat: facebook reels publisher`.

### Task 7: Pipeline — loop-scheduled submit, checkpoints, resume

**Files:**
- Modify: `src/bscode_studio/publish/base.py`, `pipeline/approval.py`, `jobs/publisher_loop.py`, `publish/youtube.py`, `publish/manual.py`
- Test: `tests/integration/test_approval.py` (new cases), `tests/integration/test_meta_pipeline.py`

**Interfaces:**
- `PublishContext` gains `checkpoint: Callable[[str], None] | None = None` and `resume_id: str | None = None`.
- `Publisher` gains `native_schedule: bool` and `can_resume(external_id: str) -> bool`:
  - YouTube: `True` / never resumable.
  - Manual: `True` / never resumable.
- Approve:
  - When `publisher.native_schedule` is False, approve creates the publication `pending` with `next_attempt_at = scheduled_at` and does NOT execute it.
  - The existing `_run_due_attempts` picks it up when due.
- `execute_publication`:
  - Builds a `checkpoint` that writes `external_id` in its own session with a guarded UPDATE (`WHERE id=? AND status='publishing'`).
  - If the row already has an `external_id` for which `publisher.can_resume(...)` is true, it calls `submit` with `resume_id`.
  - Otherwise any `external_id` keeps today's rule: reconcile via `check()` and never resubmit.
- `recover_publications`: a `publishing` row with a resumable `external_id` goes back to `pending` (attempt now), not `failed`.

- [ ] Step 1: Tests:
  - Approve IG for +2 h → status pending, no submit call.
  - Tick at +2 h → one submit.
  - Tick while the laptop slept (now = +5 h) → one submit.
  - A fake publisher that checkpoints then raises a retryable error → row keeps `igc:X`; the next attempt calls submit with `resume_id="igc:X"` and the publication is published once.
  - Crash simulation: row `publishing` with `fbv:Y` → `recover_publications` → pending → resumed.
  - A YouTube row with an external_id is still never resubmitted (regression).
  - Double tick → one submit (claim).
- [ ] Step 2–4: FAIL → implement → PASS. Commit `feat: loop-scheduled meta publishing with resumable checkpoints`.

### Task 8: Wiring, doctor, docs

**Files:** Modify `src/bscode_studio/cli.py` (`build_services`), `src/bscode_studio/doctor.py`, `README.md`, `docs/CHECKPOINT.md`; Test `tests/unit/test_cli.py`, `tests/unit/test_doctor.py`

- `build_services`: for IG and FB, use the API publisher when its `enable_*` flag is true AND `load_meta_token` succeeds; otherwise use `ManualPublisher`, plus a startup warning naming the reason. `client_factory` loads the token on each submit, so reconnecting needs no restart.
- Doctor: a "Meta" check (connected page + IG username, or "no conectado"); required only if a Meta flag is on.
- README: a "Connect Instagram & Facebook" section covering the app in Development mode, the redirect URI, the scopes, `/auth/meta/start`, the flags, and why the callback works over the tailnet.
- [ ] Tests:
  - Flags off → Manual.
  - Flags on + token → API classes.
  - Flags on + no token → Manual + warning.
  - Doctor Meta check states.
- [ ] Full `pytest -m "not slow"`, ruff. Commit `feat: wire meta publishers`; push; CI green.

### Task 9: Acceptance (with Edgar)

- [ ] Edgar sets `ENABLE_INSTAGRAM=true` and `ENABLE_FACEBOOK=true` and restarts the panel. He approves IG and FB for one ready draft at +20 min.
- [ ] Verify:
  - Both posts go live once.
  - The panel shows the permalinks.
  - Events show no duplicates.
  - The radar idea stays `used`.
- [ ] Record the results in `docs/CHECKPOINT.md`.

## Self-review notes

- **Spec coverage:**
  - §2 contract and flags → Task 7, Task 8.
  - §3 auth (Meta) → Task 3, Task 4.
  - §4 IG and FB adapters → Task 5, Task 6.
  - §5 captions and cover → Task 5, Task 6 (caption passthrough, `thumb_offset`).
  - §6 panel and ops → Task 3, Task 8.
  - §7 testing → every task.
  - §8 open items → Task 4.
- **Out of scope:** TikTok (§4 third adapter), and Meta's 60-day user-token expiry warning. The Page token derived from a long-lived user token does not expire, so the Task 8 doctor check covers it.
