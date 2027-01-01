# BSCode Studio

[![CI](https://github.com/benedetto597/bscode-studio/actions/workflows/ci.yml/badge.svg)](https://github.com/benedetto597/bscode-studio/actions/workflows/ci.yml)
[![Nightly](https://github.com/benedetto597/bscode-studio/actions/workflows/nightly.yml/badge.svg)](https://github.com/benedetto597/bscode-studio/actions/workflows/nightly.yml)
![Python](https://img.shields.io/badge/python-3.13-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-HTMX-009688)
![Playwright](https://img.shields.io/badge/Playwright-Chromium-2EAD33)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

A local, self-hosted content factory that turns programming and data topics into faceless, bilingual (ES/EN) vertical short videos narrated in the author's own voice. An overnight batch generates validated storyboards and animated previews; during the day, the author records a single voice take and approves per-platform schedules from a mobile FastAPI + HTMX panel over Tailscale, triggering word-level alignment, final rendering, and scheduled publishing through official YouTube and Meta APIs.

![Panel demo: adding an idea, preview video, teleprompter, beats and bilingual platform texts from a phone](docs/media/demo.gif)

*Regenerate the demo GIF with `python scripts/make_demo_gif.py` (uses fictional data in an isolated temporary directory).*

## Overview

Producing technical short-form videos daily usually stalls on repetitive editing, caption timing, cover generation, and cross-posting. BSCode Studio keeps creative control and voice authenticity with the human author while automating everything else on a single local machine:

- **Overnight preparation:** A scheduled nightly batch picks top-scoring ideas (from an external trend-radar SQLite database or manual entries), generates a structured bilingual storyboard via Claude Code CLI (with Gemini API fallback), validates any companion code example, and renders a silent animated preview with the HTML scene engine.
- **Phone-first human review:** From a phone on a private Tailscale tailnet, the author watches the preview, reads the teleprompter script, and records a single continuous voice take.
- **Unattended finishing & publishing:** A serial job queue cleans audio, aligns spoken words to storyboard beats with `faster-whisper`, re-renders the final `1080x1920@30` video with burned karaoke captions and a Playwright cover thumbnail, pushes validated code examples to a public GitHub repo, and publishes to YouTube Shorts, Instagram Reels, and Facebook Reels (with manual packages for TikTok or disabled platforms).

### Daily workflow

Target human effort: **30–60 minutes per day** for 2 finished videos.

| Step | Actor | Typical time |
|---|---|---|
| Nightly batch prepares 2 drafts with previews (`02:00`) | Task Scheduler | Unattended |
| Watch previews and read the script on the phone | Author | ~2 min |
| Record one voice take per video in the browser | Author | ~10 min (with retakes) |
| Audio cleanup, word alignment, final render, captions, cover | Serial CPU queue | ~10 min total, unattended |
| Review final video, nudge beat timings, edit texts, approve | Author | ~10 min |
| Post TikTok (or any disabled platform) from manual package | Author | ~5 min |

Measured on the development laptop (CPU-only; see [2026-11-24-cpu-and-cli.md](docs/spikes/2026-11-24-cpu-and-cli.md)): a final `1080x1920@30` render of a 38 s Short with the HTML scene engine takes **~2 min** (target: 45 s of video in at most 3 min), and `faster-whisper` (`small`) transcribes 46 s of audio in **~16.6 s**.

Design decisions are documented in [docs/adr/](docs/adr/) ([0001 hybrid authoring](docs/adr/0001-hybrid-authoring.md), [0002 single-take voice](docs/adr/0002-single-take-voice.md), [0003 Windows Task Scheduler](docs/adr/0003-windows-task-scheduler.md), [0004 Manim-only MVP](docs/adr/0004-manim-only-mvp.md), superseded by [0005 HTML scene engine](docs/adr/0005-html-scene-engine.md)) and the full specifications ([studio design](docs/superpowers/specs/2026-11-23-bscode-studio-design.md), [social publishers design](docs/superpowers/specs/2026-11-30-social-publishers-design.md)).

## Features

- **Dual idea ingestion & ranking:** Reads ideas from a shared trend-radar SQLite database (`bscode.db`, WAL mode) and manual ideas added via CLI or panel (`studio.db`), putting manual entries first and ideas without a recognizable theme last, with one subject per night and no keyword repeats from the last 30 days.
- **Hybrid LLM authoring chain:** Generates Pydantic-validated bilingual storyboards via Claude Code CLI (`claude` subprocess with structured JSON output) and falls back automatically to the Google GenAI SDK (`GeminiAuthor`).
- **HTML scene engine (motion style):** Every video is one HTML document per draft, animated with CSS on an absolute timeline and captured frame by frame in headless Chromium into ffmpeg (deterministic, checked by per-frame MD5). Eighteen built-in kinds (`title_card`, `scene`, `anatomy`, `cycle`, `layers`, `zoom`, `chart`, `timeline`, `versus`, `keyword`, `concept_flow`, `code_reveal`, `terminal`, `array_steps`, `stat`, `compare`, `list`, `cta`) in the BSCode palette with bundled OFL fonts (`Inter`, `Inter Bold`, `JetBrains Mono NL`, `Noto Serif`); steps start on the spoken word when a voice alignment exists. LLM-authored `custom` scenes are HTML/SVG fragments passed through a strict allowlist sanitizer and a content-zone probe, with a `keyword` fallback.
- **Terminal art loops:** Upload an image, GIF or video, or paste a YouTube, Reel or TikTok link, and the studio converts it frame by frame into brand-colored characters while the standalone Python program (Pillow only) that plays it in a real terminal is typed below. The loop has no intro or ending: the last frame flows into the first, the script scrolls as a ring, and the bright characters spell `bscode.dev`. Sound can come from the reference, a song link, an uploaded file, or be added when publishing. Rendered with numpy and Pillow, always left in review.
- **Drawn scenes:** A library of 206 line drawings in the brand palette, in 13 themes (hardware, networks, AI, games, art, space...), that the script author places in a diagram and directs with steps tied to the spoken words: they appear, connect, travel, fill up, get stamped, speak, turn into something else, swap places, multiply, break, get scanned, count, orbit, or take the camera. Four more scenes explain one thing: its parts, a cycle, layers, or a zoom into it. The author hears which drawings and which ways of telling (11 patterns, from "what if it did not exist" to "inside the thing") the last videos used, so they take turns. The author only names pieces and actions; the studio computes every position, so nothing overlaps or leaves the frame. Curves, timelines and side-by-side comparisons draw themselves the same way. A script that is valid but dull goes back to its author once.
- **3D dioramas written by Claude:** The "Borrador con IA" button in Crear can turn a whole Short into one miniature 3D world on a desk. Claude Code describes it as validated JSON (things from a kit of 120 models or built from basic shapes, camera shots, and actions tied to the spoken words), never as code; the studio draws it with a bundled three.js in headless Chromium: soft shadows, depth of field, and only the brand palette. Claude then looks at the frames next to measured problems (covered, tiny) and corrects its own world once. A scene can be changed later in plain words.
- **A style per engine:** Each engine of "Borrador con IA" has its own looks, with a thumbnail and one line each. Claude makes a 3D diorama, a flat 2D illustration (one mural of shapes written as validated JSON and drawn on a canvas by the studio) or a mix that shows each scene in 3D, in 2D or with the drawings of the catalogue. Gemini draws a studio 3D object, a flat poster, an isometric place or cut paper; Hugging Face moves the object itself; moving the camera or a soft sway is done by the studio when no clip is needed or good enough. "Automático" picks one for the idea and skips the looks of the last videos. The choice is saved with the draft, can be changed later without touching the script or the voice, and is one more trait the studio learns from.
- **Drafts with AI pictures, for free:** The same button can use picture engines instead, and they take over when Claude fails. The opening card gets a brand-styled picture or clip as its background, and other scenes (`scene`, `keyword`, `stat`) get it as one more framed piece; the studio still draws every word, caption and logo. Pictures come from Gemini (Antigravity CLI, with a Google AI subscription) or from a FLUX.1-schnell Space on Hugging Face; clips from a Wan 2.2 Space, which only gets a close-up of the object: what it returns goes back to its place in the picture. Claude writes the brief of each picture, looks at the result, and has a weak one drawn once more. A scene whose engine fails or runs out of quota keeps its normal animation, so the draft always comes out. Each picture can be redone, replaced with an uploaded picture or clip, or removed.
- **Single-take voice pipeline:** Cleans browser-recorded audio with `ffmpeg` 2-pass `loudnorm` (`-14 LUFS`, mono 48 kHz), extracts word timestamps with `faster-whisper` (`small`), aligns spoken narration to storyboard beats via fuzzy anchor matching, and lets the author nudge beat boundaries and re-render without re-recording.
- **Captions, muxing & cover thumbnails:** Burns ASS captions directly into the final vertical video (a short phrase whose words light up as they are said), generates Spanish and English `.srt`/`.vtt` tracks, and renders a `1080x1920` cover image with Playwright Chromium.
- **Mobile approval panel (FastAPI + HTMX):** Phone-friendly UI served over loopback and exposed privately via `tailscale serve` (HTTPS), hardened with `TrustedHostMiddleware` (DNS rebinding guard), same-origin `Origin`/`Referer` checks on state-changing requests, and log redaction for tokens and OAuth query strings.
- **Crash-safe multi-platform publishing:**
  - **YouTube Shorts:** Uploads privately with native `publishAt` scheduling (≥15 min lead), thumbnail, and ES/EN captions via YouTube Data API v3.
  - **Instagram & Facebook Reels:** Publishes via Meta Graph API (`v23.0`) at the scheduled slot with resumable stage checkpoints (`igc:`/`igp:`/`fbv:`/`fbf:`), stalled-container recovery, and `claim_token` concurrency fencing so crashes never duplicate posts.
  - **TikTok (inbox upload):** Uploads videos to the creator's TikTok inbox/drafts via Content Posting API v2 (chunked `FILE_UPLOAD` with `ttp:` checkpoints) so unaudited apps land ready to post in the TikTok app.
  - **Manual packages:** Generates ready-to-post bundles (video, cover, bilingual caption) for any platform whose API flag is disabled or disconnected.

| Platform | Integration | Scheduling / Mode | Feature flag |
|---|---|---|---|
| YouTube Shorts | YouTube Data API v3 (OAuth desktop) | Native `publishAt` (≥15 min lead) | `ENABLE_YOUTUBE` |
| Instagram Reels | Meta Graph API `v23.0` (`rupload`) | Publisher loop, resumable (`igc:`/`igp:`) | `ENABLE_INSTAGRAM` |
| Facebook Reels | Meta Graph API `v23.0` (`rupload`) | Publisher loop, resumable (`fbv:`/`fbf:`) | `ENABLE_FACEBOOK` |
| TikTok | Login Kit v2 (PKCE) + Content Posting API v2 | Publisher loop, inbox/draft upload (`ttp:`) | `ENABLE_TIKTOK` |
- **Art accounts:** A separate section for accounts that post artwork. A batch of photos and videos is uploaded from the phone, its pieces become photos, carousels or reels with a drag-free editor (order, text, alt text, crop or paper-colored margins, and for reels a cut, a cover and a song), and every approved post takes the next free day of that account and goes out by itself on Instagram and Facebook, with no manual fallback. See [docs/arte.md](docs/arte.md).
- **Companion code examples:** Validates code snippets in isolation, scans for secrets (built-in regex + optional `gitleaks`), and commits them to a public GitHub examples repository (`EXAMPLES_REPO`) on first platform approval.
- **Environment diagnostics:** `bscode-studio doctor` verifies `ffmpeg`/`ffprobe`, bundled fonts, writable data/secrets directories, Playwright Chromium, `gh` auth, `claude` CLI, YouTube/Meta OAuth tokens, Tailscale, and free disk space.

## Architecture

```mermaid
flowchart LR
    radar[("Trend radar<br/>bscode.db (SQLite WAL)")] -->|"fetch new ideas,<br/>update status"| sel
    manual["Manual ideas<br/>(CLI / panel)"] --> studiodb[("studio.db<br/>(SQLite + Alembic)")]
    studiodb --> sel["Idea selection<br/>(manual first, no repeats)"]
    sched["Windows Task Scheduler<br/>(02:00 nightly batch)"] --> sel
    sel --> auth["LLM Authors<br/>(Claude Code, Gemini fallback)"]
    auth --> val["Storyboard validation<br/>(Pydantic + HTML sanitizer + example check)"]
    val --> prev["HTML scene preview<br/>(silent, est_seconds)"]
    prev --> panel["Approval panel<br/>(FastAPI + HTMX)"]
    phone["Phone browser"] <-->|"Tailscale serve<br/>(HTTPS, tailnet only)"| panel
    panel -->|"voice upload /<br/>beat nudge / regen"| cpuq["Serial CPU job queue<br/>(ffmpeg loudnorm, faster-whisper align,<br/>Chromium 1080x1920 capture, ASS captions, cover)"]
    cpuq -->|"ready_for_review"| panel
    panel -->|"approve per platform"| ioq["IO queue<br/>(immediate uploads and scheduling)"]
    ioq -->|"first publish"| exrepo["Companion examples<br/>(secret scan + GitHub push)"]
    ioq -->|"native schedule"| yt["YouTube Data API v3<br/>(private + publishAt)"]
    ioq -->|"TikTok / disabled"| manpkg["Manual publish package<br/>(video + cover + copy kit)"]
    ioq -->|"queue for slot"| publoop["Publisher loop (60 s)<br/>(due Meta slots, retries, status checks)"]
    publoop -->|"first publish"| exrepo
    publoop --> yt
    publoop --> meta["Meta Graph API v23.0<br/>(IG and FB Reels, resumable checkpoints)"]
```

| Component | Responsibility |
|---|---|
| **Learning** (`learning/`) | Reads how published Shorts did in the YouTube feed (`short_results`), fits a small Bayesian model over script traits, and feeds hints with a confidence level to idea selection, the script author, the recording queue and `/aprendizaje`. See [docs/aprendizaje.md](docs/aprendizaje.md) (Spanish). |
| **Idea selection** (`ideas/`) | Merges trend-radar rows (`bscode.db`) with manual ideas (`studio.db`), filters by `ENABLED_LINES`, puts manual ideas first and themeless ones last, and never repeats a subject in one night or a recent radar idea. |
| **Authoring & guard** (`authoring/`, `storyboard/`) | Runs `ChainAuthor` (`ClaudeCodeAuthor` → `GeminiAuthor`) to emit a validated `Storyboard`; sanitizes `custom` HTML fragments and probes them in Chromium before accepting them. |
| **Render & media** (`render/`, `voice/`, `captions/`, `thumbnail/`) | Captures the HTML scene document in headless Chromium from a scrubbed-env subprocess worker, cleans audio with `ffmpeg`, aligns words with `faster-whisper`, burns ASS karaoke captions, and renders Playwright thumbnails. |
| **Web panel & queues** (`web/`, `jobs/`) | FastAPI + HTMX UI backed by two SQLite-persisted `JobQueue` workers: a serial CPU queue for voice/render/regenerate jobs and a light `io_queue` so network uploads never block behind renders. |
| **Publishers & loop** (`publish/`, `pipeline/approval.py`) | Pushes companion code examples once on first approval, uploads YouTube Shorts immediately (`native_schedule=True`), and schedules Instagram/Facebook Reels via the 60 s publisher loop with `claim_token` fencing and resumable checkpoints (`igc:`/`igp:`/`fbv:`/`fbf:`). |

## Tech stack

| Layer | Technology |
|---|---|
| Language & runtime | Python 3.13 |
| Web panel & UI | FastAPI, Uvicorn, Jinja2, HTMX, vanilla JS (`recorder.js`) |
| Persistence & migrations | SQLite (WAL mode), SQLAlchemy 2, Alembic |
| Configuration & validation | Pydantic v2, `pydantic-settings` |
| CLI & automation | Typer, PowerShell scripts, Windows Task Scheduler |
| LLM authoring | Claude Code CLI (primary), Google GenAI SDK / Gemini (fallback) |
| Video, audio & thumbnails | Playwright (Chromium) HTML scene capture, Jinja2, Pygments, `ffmpeg` / `ffprobe`, `faster-whisper`, PyAV |
| Platform integrations | YouTube Data API v3 (`google-api-python-client`, `google-auth-oauthlib`), Meta Graph API (`v23.0`, `httpx`), GitHub CLI (`gh`), Tailscale |
| Testing & quality | `pytest`, `pytest-cov`, `respx`, Ruff (`0.17.6`), `gitleaks` |

## Getting started

### Prerequisites

- **OS:** Windows 11 with PowerShell (for scheduled tasks and `tailscale-serve.ps1`; core pipeline and CI tests also run on Linux/Ubuntu)
- **Runtime & tools:** Python 3.13, Git, `ffmpeg` / `ffprobe`, [GitHub CLI](https://cli.github.com/) (`gh`, authenticated via `gh auth login`), [Claude Code](https://claude.com/claude-code) logged in (default author), [Tailscale](https://tailscale.com/) (for phone access)
- **Optional:** [gitleaks](https://github.com/gitleaks/gitleaks) for deeper secret scanning of companion examples (`GITLEAKS_PATH`)

### Installation

```bash
git clone https://github.com/benedetto597/bscode-studio.git
cd bscode-studio
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: py -3.13 -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
python -m playwright install chromium
cp .env.example .env               # Windows PowerShell: Copy-Item .env.example .env
```

On Windows, install `ffmpeg` via WinGet (`winget install Gyan.FFmpeg`). On Debian/Ubuntu (matching CI), install `ffmpeg` (`sudo apt-get install -y ffmpeg`) and run `playwright install --with-deps chromium`.

Edit `.env` to point `BSCODE_DATA_DIR` to a local folder outside git, then verify the environment:

```bash
bscode-studio doctor
```

### YouTube setup

1. In Google Cloud Console, create a project and enable **YouTube Data API v3**.
2. Create an **OAuth client ID** of type **Desktop app** and place the JSON file in `$BSCODE_SECRETS_DIR`.
3. Set the OAuth consent screen to **In production** (in "Testing" mode, refresh tokens expire after 7 days; unverified is sufficient for single-user use). For reference, the static consent-screen homepage, privacy policy, and terms of service for the author's deployment are published from this repository's `gh-pages` branch at [benedetto597.github.io/bscode-studio](https://benedetto597.github.io/bscode-studio/) (a static informational/legal page required by Google OAuth, not a hosted app or live demo).
4. Set `ENABLE_YOUTUBE=true` in `.env` and authorize once (requests offline consent so Google returns a refresh token):

```bash
bscode-studio auth youtube
```

5. Request the free **YouTube API compliance audit** for the project; until approved, YouTube locks uploads from unverified API projects as private (see [Known limitations](#known-limitations)).

### Instagram & Facebook (Meta) setup

Instagram Reels and Facebook Reels publish through the Meta Graph API (`v23.0`) using a Facebook Page and its linked Instagram professional account:

1. In your Meta developer app (**Development mode** is enough when you hold a role such as Admin), add **Facebook Login** and register an exact redirect URI matching `META_REDIRECT_URI` byte for byte (e.g. `https://<machine>.<tailnet>.ts.net/auth/meta/callback`).
2. Requested scopes: `instagram_basic`, `instagram_content_publish`, `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`, `business_management`.
3. Set `META_APP_ID`, `META_APP_SECRET`, `META_REDIRECT_URI`, `META_PAGE_NAME` (or `META_PAGE_ID`), `META_GRAPH_VERSION`, and `ENABLE_INSTAGRAM=true` / `ENABLE_FACEBOOK=true` in `.env`.
4. Open `https://<machine>.<tailnet>.ts.net/auth/meta/start` (or click *Conectar Meta* in the panel) from a device on your tailnet and approve. Because the OAuth callback is a browser redirect, Meta never needs direct network access to the panel.
5. **No restart needed after connecting Meta or TikTok:** the OAuth callback rebuilds that platform's publisher in place, so it switches from manual packages to the API at once. `bscode-studio doctor` displays the connected Page and `@username`.

> If you disable `ENABLE_INSTAGRAM`/`ENABLE_FACEBOOK` or revoke the Meta token mid-flight, in-progress items fall back to manual packages, though a container or Reel may already exist on Meta — check Instagram/Facebook before posting manually to avoid duplicates. On token revocation (error 190), both the panel and `doctor` prompt you to reconnect.

### Connect TikTok

Unaudited TikTok apps can only send videos to the creator's inbox (drafts), so BSCode Studio uploads via the Content Posting API v2 inbox endpoint and marks the publication as `manual` once TikTok confirms `SEND_TO_USER_INBOX`:

1. In your TikTok developer app, enable **Login Kit** and **Content Posting API** and register an exact redirect URI matching `TIKTOK_REDIRECT_URI` (e.g. `https://<machine>.<tailnet>.ts.net/auth/tiktok/callback`).
2. Requested scopes: `user.info.basic,video.upload` (OAuth 2.0 + PKCE `S256`).
3. Set `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET`, `TIKTOK_REDIRECT_URI`, and `ENABLE_TIKTOK=true` in `.env`.
4. Open `https://<machine>.<tailnet>.ts.net/auth/tiktok/start` (or click *Conectar TikTok* on the Status page) from a device on your tailnet and approve. Tokens are stored atomically in `$BSCODE_SECRETS_DIR/tiktok_token.json` and auto-refreshed before expiry.
5. No restart is needed: the callback switches TikTok to the API at once. When an upload lands in your TikTok inbox/drafts the panel shows *En tu bandeja de TikTok: ábrelo y publícalo*; post it from the TikTok app and the publisher loop marks it published once `status/fetch` returns `PUBLISH_COMPLETE`.
6. **Direct Post (audit):** set `TIKTOK_DIRECT_POST=true` and reconnect TikTok (adds scope `video.publish`). The TikTok tab then follows TikTok's UX guidelines: creator shown from `creator_info/query`, privacy chosen from TikTok's options with no default, comment/duet/stitch toggles (greyed out when the account disables them), commercial-content disclosure, and the Music Usage Confirmation notice before posting. Unaudited apps can only post as *Solo yo* (`SELF_ONLY`).

### Phone access & Windows scheduling

```powershell
.\scripts\tailscale-serve.ps1                                                       # exposes 127.0.0.1:8765 over HTTPS on your tailnet
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\register-tasks.ps1    # registers 02:00 batch + at-logon hidden panel tasks
bscode-studio doctor
```

The panel scheduled task runs hidden (no console window) and restarts up to 3 times (1 minute apart) on exit. To load new code, run `scripts\restart-panel.ps1`: `schtasks /End` only stops the hidden PowerShell host, so the script stops the whole process tree, waits until the port is free, runs the task again and waits for the panel to answer. On a busy machine this can take a few minutes; the script waits up to 5 and says whether the panel is still starting or has failed. If the panel is working, it waits up to 15 minutes for the work in progress before stopping it (`-Force` does not wait).

To install the panel as an app on Android or desktop, open its HTTPS address in Chrome and choose the three-dot menu > *Install app*. It opens in its own window, though it still needs the PC on and Tailscale connected (when the PC is off, a static offline page explains what to check). If the icon drawing changes, edit `src/bscode_studio/web/static/app/icon.svg` and run `python scripts/make_app_icons.py`; if `offline.*` changes, bump `CACHE` in `src/bscode_studio/web/static/app/sw.js`. Note that two apps hosted on the same host with different ports look the same to Android links (Android ignores the port), so a link from another app must name the package.

### Code the scheduled tasks run

The tasks should not run the folder where you develop: a half-done change, or its migration, would reach the real data at 02:00. `scripts\update-stable.ps1` keeps `bscode-studio-estable` next to this folder, a git worktree with its own venv at one approved version. With `-Restart`, it waits up to 15 minutes for work in progress before changing the code (`-Force` does not wait). The `.env` stays in one place, so the tasks start in the folder that has it:

```powershell
.\scripts\update-stable.ps1 -Ref main                                                  # create it, or move it to a new version (add -Restart to reload the panel; new dependencies need it)
..\bscode-studio-estable\scripts\register-tasks.ps1 -ConfigDir (Get-Location).Path     # point the batch and the panel at it (once)
```

### Daily backup

`python -m bscode_studio.backup` copies the data folder to another disk: databases through SQLite's backup API (a plain copy of the file loses what still waits in its `-wal`), everything else as it is, and `secrets` plus the `.env` encrypted. Unchanged files are hard links, so each snapshot looks complete and takes only what is new. It keeps 7 days, 4 weeks and 6 months, and the panel shows the last good copy in Estado.

```powershell
.\.venv\Scripts\python.exe -m bscode_studio.backup key                                 # choose the phrase that protects the secrets (once)
..\bscode-studio-estable\scripts\register-backup-task.ps1 -To D:\Backup\bscode -ConfigDir (Get-Location).Path   # every day at 03:30
.\.venv\Scripts\python.exe -m bscode_studio.backup restore --from D:\Backup\bscode --to C:\empty\folder
```

The nightly copy only needs the public half of the key, so nobody types the phrase, and the phrase is stored nowhere: if you lose it, the encrypted secrets are lost, not the rest. Left out because they can be rebuilt: `ms-playwright`, `tmp`, `logs` and the manual copies in `backups`.

### Panel PIN

Optional. With a PIN, a device that has not entered it can only look: approving, publishing, editing, recording a voice, switching networks and connecting accounts ask for it. Without one, any device on your tailnet can do all of that.

- `bscode-studio pin set` on the PC sets or replaces it (typed twice, 6 to 64 characters). No restart needed; every open device has to enter the new one. This is also the way out if you forget it.
- `bscode-studio pin clear` removes it.
- A device stays unlocked for 90 days, or until «Bloquear este dispositivo» in Estado. After five wrong attempts the panel waits before accepting another one.

## Configuration

All settings load from `.env` via `pydantic-settings` (see [.env.example](.env.example)). Never commit `.env`.

| Variable | Default | Purpose |
|---|---|---|
| `BSCODE_DATA_DIR` | `~/Documents/Repositorios/bscode-data` | Outside-git directory for `bscode.db`, `studio.db`, `media/`, `logs/`, and `examples/` |
| `BSCODE_SECRETS_DIR` | `<BSCODE_DATA_DIR>/secrets` | Absolute path for OAuth client JSON and tokens (kept out of `%APPDATA%` due to Windows MSIX virtualization) |
| `PLAYWRIGHT_BROWSERS_PATH` | `<BSCODE_DATA_DIR>/ms-playwright` | Optional Playwright Chromium directory (also kept out of MSIX-virtualized AppData) |
| `BIND_HOST`, `PORT`, `ALLOW_ALL_INTERFACES` | `127.0.0.1`, `8765`, `false` | Panel bind settings; refuses `0.0.0.0` / `::` unless `ALLOW_ALL_INTERFACES=true` |
| `ALLOWED_HOSTS` | `[]` | JSON list of extra `Host` headers accepted beyond `127.0.0.1`, `localhost`, and `*.ts.net` |
| `DRAFTS_PER_BATCH`, `ENABLED_LINES` | `2`, `["educacion"]` | Nightly draft count and active content lines |
| `EXPLORE_SHARE` | `0.33` | Share of nightly drafts that try a less used theme and trait (0 to 1) |
| `MIN_FREE_DISK_GB` | `5` | Minimum free disk space before skipping preview renders |
| `AUTHOR_ORDER`, `CLAUDE_BIN` | `["claude","gemini"]`, `claude` | Ordered LLM author chain and Claude Code CLI binary |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | unset | Fallback Gemini API credentials (leave unset to disable Gemini) |
| `AGY_BIN`, `AGY_IMAGE_MODEL` | `agy`, `gemini-4-hydrogen-low` | Antigravity CLI that draws the AI scenes with the Google subscription (no API key) |
| `HF_TOKEN`, `HF_IMAGE_SPACE`, `HF_CLIP_SPACE` | unset, FLUX.1-schnell, Wan 2.2 | Hugging Face Spaces for AI scenes; without the read token of a free account the daily quota is only enough for a few pieces |
| `HANDLE`, `DEFAULT_REPO_URL`, `EXAMPLES_REPO` | `@bscodedev`, `https://github.com/benedetto597`, `benedetto597/bscode-examples` | Brand handle override (`HANDLE` wins over `brand/brand.toml`) and companion code examples repository |
| `GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL`, `GITLEAKS_PATH` | unset | Commit identity for `EXAMPLES_REPO` and optional path to `gitleaks` binary (unset = regex scan only) |
| `TIMEZONE`, `SCHEDULE_DEFAULTS` | `America/Tegucigalpa`, YT `18:00` / IG & FB `19:00` / TT `20:00` | Default scheduling timezone and per-platform time slots |
| `ENABLE_YOUTUBE`, `ENABLE_INSTAGRAM`, `ENABLE_FACEBOOK`, `ENABLE_TIKTOK` | `false` | Enable official API publishers per platform (disabled platforms produce manual packages) |
| `META_APP_ID`, `META_APP_SECRET`, `META_REDIRECT_URI`, `META_PAGE_NAME`, `META_PAGE_ID`, `META_GRAPH_VERSION` | `BSCode`, `v23.0` | Meta Graph API credentials, OAuth callback URI, and target Page configuration |
| `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET`, `TIKTOK_REDIRECT_URI` | unset | TikTok Login Kit v2 credentials and exact OAuth callback URI |
| `TIKTOK_DIRECT_POST` | `false` | Direct Post with the panel's privacy/interaction/disclosure form (scope `video.publish`); off = inbox upload |

To publish the separate art section to other Facebook Pages and their linked Instagram accounts, set `ART_ACCOUNTS` as a JSON map from short lowercase keys (`^[a-z0-9_]{1,32}$`) to each Facebook Page name or ID — for example `ART_ACCOUNTS={"marca_uno": "Página Uno", "marca_ia": "Página IA"}` — and authorize them once from the *Cuentas de arte* section on the Status page (reusing `META_APP_ID`, `META_APP_SECRET`, and `META_METRICS_REDIRECT_URI`).

Logs pass through a redaction filter that scrubs API keys, tokens, and OAuth `code`/`state` query parameters, and Google OAuth loggers are clamped to `WARNING` so authorization codes are never logged.

## Usage

### CLI reference

| Command | Purpose |
|---|---|
| `bscode-studio batch` | Run the nightly batch: select ideas, author storyboards, validate examples, render previews |
| `bscode-studio serve [--host] [--port]` | Start the FastAPI + HTMX review panel, serial CPU job queue, IO queue, and 60 s publisher loop |
| `bscode-studio doctor` | Run environment and credential diagnostics |
| `bscode-studio idea add --title ... [--keywords] [--line] [--lang]` | Add a manual idea to `studio.db` (enters the next batch, before the radar's) |
| `bscode-studio draft render <draft_id> [--preset preview\|final]` | Render a draft's storyboard silently using `est_seconds` for local inspection |
| `bscode-studio draft import --video PATH --title TEXT --script FILE [--content-line] [--language] [--repo-url]` | Import an external video + script as a draft awaiting voice |
| `bscode-studio draft terminal <file\|link> [--subject] [--from m:ss] [--sound reference\|none\|FILE\|LINK] [--sound-from m:ss]` | Create a terminal-art loop from a visual reference, left in review |
| `bscode-studio auth youtube` | Run the one-time browser OAuth flow for the YouTube channel |
| `bscode-studio auth youtube-metrics` | Authorize read-only YouTube Analytics (watch hours, Shorts views) with a separate token |
| `bscode-studio examples sync` | Sync GitHub description/topics and regenerate the index README of `EXAMPLES_REPO` |
| `bscode-studio pin set` | Set or replace the optional panel PIN (closes open device sessions) |
| `bscode-studio pin clear` | Remove the panel PIN |

### Import your own footage

Turn an existing screen recording (for example, a phone product demo) and a plain-text script into a normal draft waiting for your voice:

```bash
bscode-studio draft import \
  --video demo.mp4 \
  --title "Product demo in 30 seconds" \
  --script script.txt \
  --content-line productos \
  --language es \
  --repo-url https://github.com/benedetto597/demo
```

The command copies the source video into the draft's media directory without moving or modifying the original, checks with `ffprobe` that it has a video stream lasting 5–180 s, normalizes it to `1080x1920@30` H.264 with aspect-preserving padding in the brand background color (removing original audio), splits the script into storyboard beats, and places the draft under **Por grabar** in the panel. Record your voice with the teleprompter as usual: voice cleanup, alignment, burned captions, thumbnail generation, and publishing run unchanged (trimmed or holding the last frame to match the voice length), and **Regenerar** only re-renders without calling LLM authors.

### Radar database contract

Ideas from the external trend-radar project flow through a shared SQLite file at `$BSCODE_DATA_DIR/bscode.db`. Both processes open it with `journal_mode=WAL` and `busy_timeout=5000`. BSCode Studio only reads ideas and updates `ideas.status` (`new` → `selected` → `used`, or back to `new` if authoring fails or the draft is rejected), while the radar only upserts rows still marked `new`. `evidence` is treated as opaque JSON (see section 5.4 of [2026-11-23-bscode-studio-design.md](docs/superpowers/specs/2026-11-23-bscode-studio-design.md)).

### Cost

Everything runs locally for free except the optional Gemini fallback author (which uses Google Cloud credits when Claude Code fails; keep a budget alert configured if enabled). YouTube Data API usage is budgeted to stay within the default free daily quota (~3 Shorts/day).

AI scenes never call a billed API: Claude spends the quota of the Claude Code subscription (one world, one correction), Gemini spends the weekly quota of the Google subscription and Hugging Face its free daily GPU minutes. Every AI draft saves what it took: its time, the tokens of Claude, and the pictures and clips it used. A draft carries at most three pieces; the card "Imágenes con IA" in Estado switches between Google AI Pro (three from Gemini) and AI Plus (one).

### Known limitations

- **YouTube unverified API lock:** Uploads from unverified Google API projects remain locked private until the compliance audit passes; the panel flags `Locked private` so visibility can be flipped in YouTube Studio in the meantime.
- **Terminal art links:** Downloads use `yt-dlp` without cookies or an account, so private or login-only posts are refused and the panel asks for the file. Links are limited to 20 minutes. YouTube needs Node.js on `PATH`. Use references and songs you have the right to publish.
- **AI scenes depend on free services:** The two Hugging Face Spaces are run by third parties and receive the scene description (and the picture, for a clip); they can be slow, full or gone. Both can be changed in `.env`. Higgsfield is listed but off, because its API needs a paid plan.
- **TikTok inbox-only upload:** Unaudited TikTok apps only support inbox/draft uploads (`SEND_TO_USER_INBOX`); the video lands in TikTok drafts and the author taps Post in the app; the loop detects it. Direct Post (`TIKTOK_DIRECT_POST`) is built to TikTok's UX guidelines for the audit; until the audit passes it can only post privately.
- **No placeholder captions in preview:** The silent preview omits captions; the mobile panel displays the full teleprompter script alongside it.
- **Custom scene scope:** LLM-authored `custom` scenes are HTML/SVG fragments, never code: a strict allowlist (elements, attributes, CSS properties; no scripts, URLs or event handlers) refuses anything else, and the capture blocks every non-`file:` request.
- **Windows-first scripts:** Task Scheduler and Tailscale helper scripts are written in PowerShell; the Python package and CI test suite run on Linux.

## Testing

```bash
ruff check .
ruff format --check .
pytest -m "not slow" -q                             # matches CI: includes Chromium/ffmpeg render and browser tests
pytest -m "not render and not browser and not slow" -q  # fast unit + core integration subset
pytest -m slow                                      # downloads a faster-whisper model (run in nightly CI)
```

Publishers are tested against mocked HTTP (`respx` / fakes) and local bare Git repositories — no test contacts a live social platform. CI ([ci.yml](.github/workflows/ci.yml)) runs Ruff, `pytest -m "not slow"`, and `gitleaks` on every push and pull request; [nightly.yml](.github/workflows/nightly.yml) runs `pytest -m slow` daily.

## Project structure

```text
bscode-studio/
├── brand/                    # Brand palette/fonts config (brand.toml), cover template, OFL fonts
├── docs/
│   ├── adr/                  # Architecture Decision Records (0001–0004)
│   ├── media/                # Panel demo GIF
│   ├── spikes/               # CPU/CLI and Meta Graph API spike notes
│   └── superpowers/          # Design specifications and implementation plans
├── migrations/               # Alembic database migrations for studio.db
├── scripts/                  # PowerShell helpers (Task Scheduler, Tailscale serve) and demo GIF script
├── src/bscode_studio/
│   ├── authoring/            # Claude Code, Gemini, Fake, and ChainAuthor + prompt templates
│   ├── captions/             # Burned ASS karaoke and ES/EN SRT/VTT builders
│   ├── db/                   # SQLAlchemy 2 models and session/migration helpers
│   ├── domain/               # Enums and draft/publication state machines
│   ├── examples/             # Isolated snippet validation, secret scan, and GitHub repo publisher
│   ├── ideas/                # Radar DB reader, local manual ideas, and ranking/selection
│   ├── jobs/                 # Persisted serial JobQueue and 60 s publisher loop
│   ├── metadata/             # Platform limits and bilingual title/caption/tag builders
│   ├── pipeline/             # Batch orchestration, voice pipeline, approval, and service container
│   ├── publish/              # YouTube, Instagram Reels, Facebook Reels, and manual publishers + OAuth
│   ├── render/               # HTML scene engine (Chromium capture), kinds, sanitizer, lyrics renderer
│   ├── storyboard/           # Pydantic Storyboard schema (custom scenes: render/html/sanitize.py)
│   ├── thumbnail/            # Playwright Chromium 1080x1920 cover renderer
│   ├── terminal_art/         # Reference -> looped character art: loop finder, script template, renderer, links, sound
│   ├── visuals/              # AI scene backdrops: prompts, Gemini CLI, Hugging Face Spaces, plan limits, storage
│   ├── voice/                # ffmpeg loudnorm cleanup, faster-whisper transcription, beat alignment
│   ├── world/                # 3D dioramas: schema, kit of models, timeline, stills and correction loop
│   ├── web/                  # FastAPI + HTMX mobile approval panel (routes, templates, static JS/CSS)
│   ├── cli.py                # Typer CLI entrypoint (`bscode-studio`)
│   ├── config.py             # pydantic-settings configuration
│   └── doctor.py             # Local environment and credential health checks
└── tests/                    # Unit and integration pytest suites (render, browser, slow markers)
```

## Roadmap

- Add an official TikTok API publisher adapter alongside YouTube, Instagram, and Facebook.
- Harden Meta token revocation (`mark_meta_revoked`) with a locked compare-and-set to eliminate a rare reconnect race.
- Add Linux `systemd` / cron helper scripts to complement the Windows Task Scheduler setup.

## License

[MIT](LICENSE) © 2026 Edgar Benedetto. Bundled fonts (`Inter` and `JetBrains Mono NL`) are distributed under the SIL Open Font License (see `brand/fonts/*/OFL.txt`).
