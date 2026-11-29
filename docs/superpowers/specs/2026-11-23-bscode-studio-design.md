# bscode-studio — Design

Date: 2026-11-23 · Owner: Edgar (GitHub `benedetto597`) · Status: approved by Edgar on 2026-11-24
Parent design: `BSCode relaunch design (private, outside this repo; section 7 = radar contract)` (sections 2–7 apply here and are not repeated).

## 1. Intent

`bscode-studio` is the content factory for the BSCode relaunch. It turns ideas (from the trend radar or typed manually) into faceless, bilingual, vertical short videos narrated by Edgar's own voice, lets Edgar review and approve each one from his phone, and publishes them through official platform APIs.

Why: every video is a hiring signal (it links to real code on GitHub), the repo itself is portfolio evidence (public, MIT, tested, documented), and consistent daily output is the path to monetization. Edgar has 1–2 h/day; the factory must keep his part to **≤ 1 h/day: record voice + review + approve**.

## 2. Goals, non-goals, anti-goals

**Goals (MVP — "vertical slice")**
- One idea → one 30–45 s educational Short (Manim) with Edgar's Spanish voice, burned-in captions, EN captions and EN metadata → approved from the phone → uploaded and scheduled on YouTube.
- The same draft produces an adapted publish package (caption, hashtags, cover, file) for Instagram, Facebook and TikTok, published manually until their adapters land (phase 2).
- Daily unattended batch that prepares 2 drafts.
- Automated tests green in free CI; English README with architecture diagram and run instructions.

**Non-goals (MVP)**
- Lyrics line, products line, carousels (line 4), HTML→video templates, EN dubbed versions, analytics. All are later phases (section 12); the data model must not block them.
- Multi-user, cloud hosting, public internet exposure.

**Anti-goals (failure even if it "works")**
- Low-effort, repetitive, mass-produced videos (violates YouTube's inauthentic-content policy and hurts the hiring goal). Every video carries Edgar's voice and a concrete explanation.
- Anything that breaks a platform ToS: browser automation to post, scraping, unofficial APIs.
- Secrets in the repo, in logs or in examples.
- A daily routine that grows past 1 h because of fiddly UI, slow renders or flaky alignment.

## 3. Constraints

- Free only. Available paid resources: Google AI Pro (Gemini API via 10 USD/month Cloud credits, Nano Banana Pro, Flow/Veo, Flow Music). Claude Code (flat rate) counts as free. Anything that costs money is flagged before use.
- Hardware: i5-8250U, 16 GB RAM, no GPU. Everything in the MVP runs on CPU.
- Windows 11, Python 3.13, PowerShell. Tailscale already connects the laptop and Edgar's phone (S23).
- Credentials only in `.env` (with `.env.example`); OAuth tokens in a secrets directory outside the repo; log redaction for tokens.
- Content ID: lyrics line uses original songs (Flow Music) on YouTube; commercial songs only on TikTok/IG with the platform's library audio, never uploading the original audio (phase 3, but modelled now via `audio_rights`).
- Synthetic-content disclosure whenever cloned/dubbed voice is used.
- Do not modify `bscode-trend-radar`. Contract changes are proposed to Edgar and written into section 7 of the parent design.

## 4. Approaches considered

### 4.1 Who authors scripts and animations — **chosen: C (hybrid)**
| | Approach | Trade-off |
|---|---|---|
| A | Claude Code headless writes script, storyboard and a bespoke Manim scene per video | Most variety and quality, zero extra cost; non-deterministic, hard to test, consumes Claude quota |
| B | Gemini fills a JSON storyboard that drives a fixed template library | Deterministic, testable, fast; videos look alike, every new format is new code |
| **C** | **Template library is the backbone; a pluggable author (Claude Code default, Gemini fallback) emits a validated storyboard and, only when no template fits, a custom scene accepted only if it renders** | Testable core with an escape hatch for variety; more moving parts |

### 4.2 Voice recording and sync — **chosen: A (single take + auto alignment)**
| | Approach | Trade-off |
|---|---|---|
| **A** | **One take of the whole script; faster-whisper word timestamps drive beat durations; re-render to the voice** | Natural intonation; a flub means re-recording or trimming; alignment can fail |
| B | One take per beat in a teleprompter UI | Exact sync, per-sentence retakes; more taps, choppier delivery |

### 4.3 Orchestration — **chosen: Windows Task Scheduler**
Cloud-scheduled Claude Code cannot see local files, renders or the phone-facing panel, so the batch runs locally via Task Scheduler and calls `claude -p` as the author. The panel process starts at logon.

### 4.4 Render engine for MVP — **chosen: Manim CE only**
HTML→video (Hyperframes or Playwright frame capture) is deferred to phase 3: it needs a second toolchain (Hyperframes likely needs Node ≥ 22; the machine has Node 18 — unverified) and the MVP line (education) is Manim-native.

## 5. Architecture

```
                 ┌─────────────────────── Windows laptop ───────────────────────┐
 bscode-trend-   │                                                              │
 radar ──writes──▶ bscode.db (ideas)                                            │
                 │      │ read + status update                                  │
 Edgar ─CLI/panel─▶ studio.db (local ideas, drafts, publications, events)      │
                 │      │                                                       │
 Task Scheduler ─┼─02:00─▶ batch: select ideas → author → validate → preview    │
                 │              render → metadata → state=awaiting_voice        │
                 │                                                              │
 Phone ─Tailscale serve (HTTPS, tailnet only)─▶ panel (FastAPI+HTMX)            │
                 │      upload voice → job queue: clean → align → final render  │
                 │      → captions → thumbnail → state=ready_for_review         │
                 │      approve per platform → publisher loop                   │
                 │                                     │                        │
                 └─────────────────────────────────────┼────────────────────────┘
                              YouTube Data API ◀───────┤ (MVP)
                 IG Graph / FB Pages / TikTok ◀────────┘ (phase 2; manual package in MVP)
```

### 5.1 Processes
1. **`bscode-studio batch`** — run by Task Scheduler daily at 02:00 ("run as soon as possible after a missed start"). Prepares N drafts (default 2). Idempotent: re-running does not duplicate drafts for the same idea.
2. **`bscode-studio serve`** — started at logon. Hosts the panel, a single-worker job queue for CPU-heavy jobs (voice processing, renders — serial, never parallel), and the publisher loop (every 60 s, publishes due publications). One process keeps Windows setup to two scheduled tasks.
3. CLI utilities: `idea add`, `draft render`, `auth youtube`, `doctor` (checks ffmpeg, Manim, fonts, tokens, data dir, Tailscale).

### 5.2 Stack
Python 3.13 · Typer (CLI) · FastAPI + Jinja2 + HTMX (panel, no JS build) · SQLAlchemy 2 + Alembic (`studio.db`) · Pydantic v2 + pydantic-settings · Manim CE · ffmpeg (system binary; `doctor` checks it, README documents `winget install Gyan.FFmpeg`) · faster-whisper (CPU, int8) · Playwright (thumbnail HTML→PNG) · google-api-python-client + google-auth-oauthlib (YouTube) · google-genai (Gemini fallback) · httpx (Meta/TikTok, phase 2) · pytest, respx, ruff.

### 5.3 Repository layout
```
bscode-studio/
  src/bscode_studio/
    config.py            # pydantic-settings, paths, feature flags
    db/                  # SQLAlchemy models, session, alembic env
    ideas/               # radar contract reader, local ideas, selection
    authoring/           # Author protocol, ClaudeCodeAuthor, GeminiAuthor, FakeAuthor, prompts/
    storyboard/          # Pydantic schema, validation, custom-scene static checks
    render/              # Manim scene kinds (registry), compositor, preview/final presets
    voice/               # ffmpeg cleanup, faster-whisper, alignment
    captions/            # ASS (burned) + SRT/VTT (ES, EN) generation
    thumbnail/           # HTML template → PNG via Playwright
    metadata/            # per-platform builders and limits
    publish/             # Publisher protocol, youtube.py, manual.py, (meta.py, tiktok.py later)
    jobs/                # in-process serial job queue, publisher loop
    web/                 # FastAPI app, routes, templates/, static/
    cli.py
  brand/                 # brand.toml (colors, fonts, handle), fonts (OFL), thumbnail template
  migrations/
  scripts/               # register-tasks.ps1 (Task Scheduler), tailscale-serve.ps1
  tests/                 # unit/, integration/, fixtures/ (short test wav, sample storyboards)
  docs/superpowers/specs/, docs/adr/
  .env.example  LICENSE (MIT)  README.md  pyproject.toml
  .github/workflows/ci.yml
```

### 5.4 Data locations (outside git)
- `BSCODE_DATA_DIR` (default `%USERPROFILE%\Documents\Repositorios\bscode-data`).
  - `bscode.db` — radar contract DB (owned by the radar; the studio only reads it and updates `ideas.status`).
  - `studio.db` — factory DB.
  - `media/<draft_id>/` — storyboard.json, preview.mp4, voice_raw.*, voice_clean.wav, alignment.json, final.mp4, captions.{es,en}.{srt,vtt}, burn.ass, thumb.png, custom_scene.py, render logs.
- `BSCODE_SECRETS_DIR` (default `%APPDATA%\bscode-studio\secrets`) — OAuth client JSON and tokens.

Contract details confirmed with the radar session (2026-11-23): `BSCODE_DATA_DIR` is a **directory**; the radar DB is `$BSCODE_DATA_DIR/bscode.db`, opened by both sides with `journal_mode=WAL` and `busy_timeout=5000`. The radar writes ideas **once a week** (Sunday batch) and upserts only rows still in `status='new'`, so the studio's status updates are never overwritten. A topic the studio marked `selected`/`used`/`discarded` is not re-proposed for 8 weeks. `language` is the audience language of the signal (a strong topic can arrive as both an `es` and an `en` idea); the studio does not filter by it (MVP voice is always ES) and the keyword dedupe of 7.1 collapses such twins to one draft. The studio treats `evidence` as opaque JSON and only displays it in the panel (the radar has proposed typed evidence objects; nothing in the studio depends on their shape). Because ideas arrive weekly, the batch must cope with running out of radar ideas mid-week: it falls back to local ideas and the panel shows "idea queue low" when fewer than 4 usable ideas remain.

## 6. Data model (`studio.db`)

- **local_ideas** — same columns as the contract `ideas` table plus `source='manual'`. Selection reads the union of radar ideas (`status='new'`) and local ideas.
- **drafts** — `id`, `idea_id`, `idea_source` (radar/manual), `content_line`, `state`, `storyboard_json`, `author_used`, `audio_rights` (original/library_only/none), `synthetic_voice` (bool), `repo_url`, `created_at`, `updated_at`, `error`.
- **platform_texts** — `draft_id`, `platform`, `title_es`, `title_en`, `body_es`, `body_en`, `hashtags` (JSON), `edited_by_user` (bool). One row per platform (youtube, instagram, facebook, tiktok); the final caption is rendered per platform (7.7).
- **examples** — `draft_id`, `slug`, `language`, `files_json`, `validation` (passed/failed/unverified/skipped), `validation_log`, `commit_sha`, `url`.
- **publications** — `id`, `draft_id`, `platform`, `status`, `scheduled_at` (UTC), `adapter` (api/manual), `external_id`, `url`, `attempts`, `last_error`, `published_at`.
- **jobs** — `id`, `draft_id`, `kind`, `status`, `progress`, `log_path`, timestamps.
- **events** — append-only audit log (`draft_id`, `type`, `payload` JSON, `at`). No secrets ever.

**Draft states:** `authoring → awaiting_voice → processing_voice → ready_for_review → approved | rejected`, plus `failed` (with `error`) from any step. `regenerate` returns a draft to `authoring` with Edgar's note appended to the author prompt.

**Publication states (per platform):** `pending → scheduled → publishing → published`, or `rejected`, `failed` (retry with backoff, max 3), `manual` (package ready; Edgar marks it done with the URL).

**Draft vs. per-platform approval (builder call):** approving or rejecting happens per platform. The draft becomes `approved` once every enabled platform is resolved and at least one is approved; it becomes `rejected` if all are rejected (or Edgar uses "Reject draft"). "Approve" on a `manual` platform creates the publication immediately in `manual` status with the package downloadable at once, and the panel highlights it when its scheduled time arrives. "Regenerate" is only allowed while no publication is `scheduled`, `publishing` or `published`; afterwards the panel offers "Duplicate as new draft" instead.

**Radar status updates:** idea → `selected` when a draft is created, `used` when the first publication succeeds, back to `new` if the draft is rejected without regeneration. If `bscode.db` is missing, the batch uses local ideas only and logs a warning.

## 7. Pipeline

### 7.1 Idea selection
Highest `score` first among `status='new'`, `content_line` in enabled lines (MVP: `educacion`), not used in the last 30 days (keyword overlap check against previous drafts' keywords). Manual ideas get a configurable priority boost so Edgar's own ideas jump the queue.

### 7.2 Authoring
`Author` protocol: `write_storyboard(idea, brand, constraints, note=None) -> Storyboard` and `write_custom_scene(beat, error=None) -> str`.
- **ClaudeCodeAuthor** (default): runs `claude -p` non-interactively with a prompt file and `--output-format json`, no tools granted; the reply must be the storyboard JSON. Timeout 5 min.
- **GeminiAuthor** (fallback when Claude fails, times out or returns invalid JSON twice): google-genai with structured output against the same JSON schema. Model name from `GEMINI_MODEL`. Spends Cloud credits (fractions of a cent per draft; flagged in README).
- **FakeAuthor**: deterministic fixtures for tests and CI.

**Storyboard schema (Pydantic, enforced):**
- `title_es`, `title_en`, `hook_es`, `summary_en`, `keywords`, `repo_url` (optional), `audio_rights`.
- `beats[]` (4–8): `id`, `kind` (from the scene registry or `custom`), `params` (validated per kind), `narration_es`, `narration_en`, `on_screen_text` (≤ 6 words), `est_seconds`.
- First beat is the hook (≤ 3 s). Last beat is a CTA ("code on GitHub, link in the description").
- Total ES narration 75–115 words (≈ 30–45 s at ~2.5 words/s).
- `platform_texts` drafts for youtube/instagram/facebook/tiktok.

**MVP scene kinds** (each a Manim builder `build(scene, params, duration)`):
1. `title_card` — hook text with emphasis animation.
2. `concept_flow` — up to 5 labelled boxes with arrows, revealed step by step (pipelines, request flows, architectures).
3. `code_reveal` — code typed line by line with syntax highlighting (Manim `Code`), current line highlighted.
4. `array_steps` — array cells with pointer/swap/highlight operations (sorting, two pointers, sliding window).
5. `cta` — GitHub handle + repo name.

**Custom scenes:** `kind='custom'` triggers `write_custom_scene`. The code is accepted only if (a) a static AST check passes — imports limited to `manim`, `math`, `numpy`, `random`; no `open`, `exec`, `eval`, `__import__`, `os`, `subprocess`, file or network access — and (b) a low-quality test render succeeds within 120 s. Up to 2 attempts with the render error fed back; then the beat falls back to `concept_flow` built from its `on_screen_text`.

### 7.3 Preview render (batch time)
Render at 540×960, 15 fps using `est_seconds` per beat, with a silent track and the ES captions as a placeholder. Purpose: Edgar sees the draft before recording. Target ≤ 2 min per draft on the laptop.

### 7.4 Voice
1. Panel shows the full ES script as a scrolling teleprompter. Recording: browser `MediaRecorder` when the page is in a secure context (served through `tailscale serve` HTTPS, tailnet only — no Funnel); otherwise an `<input type="file" accept="audio/*" capture>` that opens the phone's recorder. Upload from PC accepts wav/m4a/mp3/webm/ogg, ≤ 50 MB, ≤ 3 min.
2. Cleanup (ffmpeg): high-pass ~80 Hz → denoise (`afftdn`) → trim leading/trailing silence → loudness normalization two-pass `loudnorm` to −14 LUFS integrated, −1.5 dBTP → 48 kHz mono WAV.
3. Transcription: faster-whisper `small`, `int8`, CPU, language `es`, word timestamps.
4. Alignment: sequence-match transcript words to the script words (normalized: lowercase, no accents/punctuation, fuzzy token match). Each beat gets `[start, end]` from its first and last matched word; gaps are split proportionally. Per-beat confidence = matched words / script words. Beats below 0.8 are flagged in the panel; Edgar can accept anyway, nudge the beat boundaries (± buttons), or re-record. The transcript (what Edgar actually said) becomes the source for ES captions, so small ad-libs are captioned correctly.

### 7.5 Final render and captions
- Manim at 1080×1920, 30 fps, beat durations from alignment; scenes keep content inside the Shorts/Reels safe area (no essential content in the bottom ~20 % or right ~15 %).
- ffmpeg composes video + clean voice + optional background music bed (file from a local library folder, `audio_rights='original'` only, ducked to −20 dB under voice; off by default in MVP).
- Burned ES captions (ASS, word-by-word highlight, 2–5 words per line) from the whisper words.
- Sidecar captions: ES SRT/VTT from whisper words; EN SRT/VTT from `narration_en` placed on each beat's time span.
- Target ≤ 5 min per 45 s video on the laptop (to verify in the first spike; quality preset is configurable).

### 7.6 Thumbnail / cover
HTML template from `brand/` (title, key visual frame grabbed from the final video) → 1080×1920 PNG via Playwright. Used as IG/FB cover and TikTok cover; uploaded to YouTube via `thumbnails.set` only if the API accepts it for Shorts (unverified; failure is non-fatal). Nano Banana Pro is not used automatically (spends credits).

### 7.7 Metadata per platform
Deterministic builders take the author's `platform_texts`, apply each platform's limits and conventions, and always append the repo link and the BSCode handle:
- YouTube: title ≤ 100 chars, description ≤ 5000, tags ≤ 500 chars total, `#Shorts`; EN `localizations` for title/description; category Education (27); `selfDeclaredMadeForKids=false`.
- Instagram: caption ≤ 2200 chars, ≤ 30 hashtags (target 3–5).
- Facebook Reels: description, 3–5 hashtags.
- TikTok: caption ≤ 2200 chars.
Edgar's edits in the panel set `edited_by_user` and are never overwritten by regeneration of other fields.

**Caption language (Edgar):** YouTube uses ES title/description with EN `localizations`. Instagram, Facebook and TikTok get one **bilingual** caption: ES hook and body first, then 1–2 EN lines, then mixed ES/EN hashtags. The builder reserves room for the EN block and the repo link before truncating the ES body; the EN block is never dropped. `platform_texts` stores `body_es`, `body_en` and `hashtags` separately and renders the final caption per platform.

**Repo link (Edgar: per-video examples repo, in the MVP):** each video links to real code in a public MIT repo `benedetto597/bscode-examples` (created by the studio on first use via `gh`; local clone at `$BSCODE_DATA_DIR/bscode-examples`).
- The author emits an `example` block in the storyboard: `slug`, `language`, `files[]` (path + content; the `code_reveal` snippet is one of them), a short EN README with an ES summary, and a run command.
- Validation before the draft reaches `ready_for_review`: Python examples are executed in a subprocess with a 30 s timeout inside a temp dir (no network expected; the static guard of 7.2 does not apply because examples may legitimately use the stdlib), and must exit 0; SQL examples run against in-memory SQLite; other languages get a syntax check only when a free local tool exists, otherwise they are marked "unverified" in the panel.
- Folder layout: `bscode-examples/<yyyy>/<slug>/` with `README.md` and the files; the repo root README is an index regenerated on each push.
- On the first platform approval, the studio commits that folder (noreply author identity, message `add <slug>`) and pushes with Edgar's authenticated `gh`/git; `repo_url` becomes the folder URL on GitHub. Push failure blocks publication with a clear error (the link would be dead otherwise). A gitleaks-style secret check runs on the folder before committing.
- Panel shows the example files read-only with a "skip example" toggle; when skipped, `repo_url` falls back to `BSCODE_DEFAULT_REPO_URL` and the CTA text changes accordingly.

### 7.8 Synthetic-content disclosure
When `synthetic_voice=true` (dubbed/cloned voice, phase 3): set YouTube `status.containsSyntheticMedia=true` (field to verify), TikTok AIGC flag where the API offers it, and append a disclosure line to every platform's description. The flag cannot be turned off in the panel while the voice is synthetic.

## 8. Approval panel

Mobile-first, one-hand use, dark theme matching the brand. Served only on the Tailscale interface (bind address from config; the app refuses `0.0.0.0` unless `ALLOW_ALL_INTERFACES=true`) and exposed over HTTPS with `tailscale serve` to the tailnet. Tailnet membership is the authentication boundary (single user).

Screens:
1. **Today** — cards for drafts by state (awaiting voice / processing / ready / scheduled), each with thumbnail, title, duration, next action.
2. **Draft** —
   - player (preview or final),
   - teleprompter + record/upload,
   - beats list with alignment confidence and boundary nudges,
   - tabs per platform with editable title/description/hashtags and character counters,
   - per-platform schedule time (defaults from config, timezone `America/Tegucigalpa`, stored UTC),
   - actions per platform: **Approve** (schedule), **Reject**, **Reschedule**; draft-level **Regenerate with note** and **Reject draft**.
3. **Publications** — log of scheduled/published/failed/manual items with links; for `manual` items, a share package: download video, copy caption, mark as published with URL.
4. **Status** — token validity per platform, data dir, ffmpeg/Manim checks (same as `doctor`), quota used today.

HTMX polling shows job progress. The frontend-design skill guides the visual work when the panel is built.

## 9. Publishing

`Publisher` protocol: `publish(draft, texts, files, scheduled_at) -> PublishResult`; `status(external_id)`. Adapters are enabled by feature flags; the `manual` adapter is always available and is what IG/FB/TikTok use in the MVP.

**YouTube (MVP)**
- OAuth installed-app flow (`bscode-studio auth youtube`), scopes `youtube.upload` + `youtube.force-ssl` (captions). The OAuth consent screen must be set to "In production" (unverified is fine for a single user) because "Testing" refresh tokens expire after 7 days.
- On approval: resumable `videos.insert` immediately with `privacyStatus=private` and `publishAt=scheduled_at` (YouTube does the scheduling); then `captions.insert` ES and EN; then `thumbnails.set` (best-effort).
- **Known risk:** YouTube documents that uploads from unverified API projects are locked private until the project passes the free API compliance audit. The adapter detects a locked status after upload and the panel shows "Locked private — needs audit"; README documents the audit request. Until approved, Edgar flips visibility in Studio (one tap) — this still meets the MVP ("uploaded and scheduled").
- Quota: default 10,000 units/day; an upload costs on the order of 1,600 units plus 400 per caption track (verify current costs) → ~3 Shorts/day fits. The status screen shows units used (computed locally).

**Phase 2 adapters**
- Instagram Reels: Instagram API (Business/Creator account, app in development mode with Edgar as tester), resumable upload to Meta's upload endpoint so no public URL is needed (to verify); container → publish. Scheduling via our publisher loop.
- Facebook Page Reels: `video_reels` start → upload → finish with Page token; scheduling via our loop.
- TikTok: Content Posting API **inbox upload** (draft in Edgar's TikTok inbox; he finishes and posts in the app) until the app passes audit (unaudited direct posts are private-only).
- Long-lived Meta tokens are refreshed before expiry by the publisher loop.

Every publish attempt writes an `events` row; failures retry with backoff (1 min, 10 min, 1 h) then go `failed` and show in the panel.

## 10. Operations

- **Daily timeline for Edgar** (target ≤ 1 h, realistic ~30 min): open panel on phone → watch 2 previews (~2 min) → record 2 takes (~10 min with retakes) → wait for final renders (queued, ~10 min, Edgar does other things) → review, edit texts, approve per platform (~10 min) → (MVP) post IG/FB/TikTok manual packages (~5 min).
- **Task Scheduler:** `scripts/register-tasks.ps1` registers (1) `BSCode Studio Batch` daily 02:00, wake to run, run after missed start; (2) `BSCode Studio Panel` at logon (`serve`). Both run as Edgar's user, no stored password.
- **Logging:** rotating files in `BSCODE_DATA_DIR/logs`; a redaction filter masks anything matching token/secret patterns and known secret values from settings.
- **Retention:** intermediates of published drafts are deleted after 14 days; final.mp4 and texts kept.
- **Disk/CPU guard:** batch skips preview render if free disk < 5 GB; only one render at a time.

## 11. Testing strategy

- **Unit:** storyboard schema and per-kind params; custom-scene AST guard (allowed/blocked cases); alignment (exact, missing words, ad-libs, low confidence); metadata builders (limits, truncation, hashtags, repo link, disclosure); state machines (allowed/forbidden transitions); idea selection (score order, dedupe, manual boost, missing radar DB); log redaction; config refuses `0.0.0.0` by default.
- **Adapters:** YouTube adapter with Google API client mocked (request shapes: `publishAt`, privacy, localizations, captions; locked-private detection; retries). Phase-2 adapters with `respx`.
- **Integration:** FakeAuthor → validate → low-quality Manim render of each MVP scene kind (short durations) → ffmpeg compose; audio cleanup on a generated test WAV (assert loudness within ±1 LU of −14); captions files well-formed. faster-whisper integration test uses the `tiny` model on a short fixture and is marked `slow` (runs in CI nightly or on demand, not on every push).
- **API:** FastAPI TestClient for panel routes (upload, approve, reschedule, edit texts) with a temp data dir.
- **CI:** GitHub Actions (free for public repos), ubuntu-latest, Python 3.13, apt `ffmpeg libcairo2-dev libpango1.0-dev`; `ruff check`, `ruff format --check`, `pytest -m "not slow"`. MVP templates use Manim `Text`/`Code` (no LaTeX) so CI needs no TeX; LaTeX formulas are optional locally (TinyTeX present).
- TDD throughout (red → green → refactor).

## 12. Phases

| Phase | Scope |
|---|---|
| **1 — MVP** | Manual + radar ideas; Claude/Gemini/Fake authors; per-video example in `bscode-examples` (validated, pushed on approval); bilingual captions; 5 scene kinds + guarded custom scenes; preview + final render; voice cleanup/alignment; ES burned captions, ES/EN sidecars; thumbnail; per-platform metadata; panel; YouTube adapter; manual packages for IG/FB/TikTok; Task Scheduler scripts; CI; README with diagram; ADRs for 4.1–4.4 |
| 2 — Platforms | Instagram Reels, Facebook Reels, TikTok inbox adapters; token refresh; covers |
| 3 — Lines & voice | HTML→video templates (evaluate Hyperframes vs Playwright capture), lyrics line with Flow Music originals and `library_only` flow for TikTok/IG, products line, carousels (line 4), EN dubbed versions via VoiceStudio (export EN script + Edgar's audio, import dubbed WAV, synthetic flags) |

## 13. Things to verify early (spikes in the plan, before depending on them)

1. YouTube: locked-private behaviour for unverified projects; current unit costs of `videos.insert`/`captions.insert`; whether `thumbnails.set` works for Shorts; `status.containsSyntheticMedia` availability.
2. Manim final render time for a 45 s, 5-beat video at 1080×1920 on the i5-8250U.
3. faster-whisper `small` int8 speed and Spanish word-timestamp quality on a real take from the S23.
4. `MediaRecorder` on the S23 browser over `tailscale serve` HTTPS (format: likely webm/opus).
5. `claude -p` non-interactive invocation from Task Scheduler (auth works without a console session).
6. Phase 2 only: Instagram resumable upload for Reels without a public URL; TikTok inbox upload for unaudited apps.

**Fallbacks if the CPU spikes (2, 3) miss their targets (builder call, in this order):** (a) lower the Manim quality preset (fewer samples, 1080×1920 kept; 720×1280 is acceptable for Shorts/Reels if needed); (b) faster-whisper `base` instead of `small` if accuracy holds; (c) accept longer renders: the final render is queued and Edgar reviews later in the day, which keeps his active time unchanged. Offloading to Colab/Kaggle is out of scope for the MVP and would need its own design.

## 14. Left to the builder

Exact visual style within `brand.toml` (palette, fonts — OFL only — motion timing); prompt wording; internal module boundaries beyond section 5.3; job-queue implementation (thread vs asyncio); Alembic migration granularity; exact ASS caption styling; retry/backoff tuning; README structure (must include architecture diagram, setup, `.env` variables, how to run, how to register tasks, how to request the YouTube audit, Spanish summary section).

## 15. Decisions log

- Edgar (2026-11-24): per-video `bscode-examples` repo; bilingual captions on IG/FB/TikTok.
- Builder call: the examples repo is part of the MVP (phase 1) because it is the hiring signal; it is the first thing to cut to phase 2 if the MVP slips.
- Edgar: hybrid authoring (4.1 C); single-take voice with auto alignment (4.2 A); all proposals in sections 7–10 accepted on 2026-11-23 (EN as captions/localizations in MVP, 2 drafts/day, FastAPI+HTMX panel on Tailscale, YouTube API + manual packages, own `studio.db`, Task Scheduler, Manim-only MVP, Playwright thumbnail, GitHub Actions CI).
- Builder calls (open to correction): `tailscale serve` HTTPS for microphone access; single `serve` process hosting panel + job queue + publisher loop; YouTube scheduling via `publishAt`; custom-scene AST guard; contract variable interpreted as a directory; 0.8 alignment confidence threshold; 30-day keyword dedupe; manual-idea priority boost.
