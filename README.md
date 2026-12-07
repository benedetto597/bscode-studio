# bscode-studio

[![CI](https://github.com/benedetto597/bscode-studio/actions/workflows/ci.yml/badge.svg)](https://github.com/benedetto597/bscode-studio/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A local content factory that turns ideas into faceless, bilingual (ES/EN) vertical short videos narrated by the author's own voice, with human review from a phone and scheduled publishing through official APIs.

![Panel demo: adding an idea, preview video, teleprompter, beats and bilingual platform texts from a phone](docs/media/demo.gif)

Regenerate with `python scripts/make_demo_gif.py` (fictional data, isolated temp data dir).

Stack: Python 3.13, FastAPI + HTMX, SQLAlchemy 2 + Alembic (SQLite), Manim CE, ffmpeg, faster-whisper, Playwright, Typer, pytest.

## How it works

```mermaid
flowchart LR
    radar[(Trend radar<br/>bscode.db)] -- "read ideas, update status" --> sel
    manual[Manual ideas<br/>CLI / panel] --> studio[(studio.db)]
    studio --> sel[Idea selection]
    sched[Task Scheduler<br/>02:00 batch] --> sel
    sel --> auth[Authors<br/>Claude Code, Gemini fallback]
    auth --> sb[Validated storyboard<br/>+ guarded custom scenes]
    sb --> prev[Preview render<br/>Manim]
    prev --> panel[Panel<br/>FastAPI + HTMX]
    phone[Phone] <-- "Tailscale serve (HTTPS, tailnet only)" --> panel
    panel -- "voice upload" --> jobs[Serial job queue<br/>clean, align, final render,<br/>captions, thumbnail]
    jobs --> panel
    panel -- "approve per platform" --> io[IO queue<br/>uploads on approve]
    io --> yt[YouTube Data API]
    io -.-> meta[IG / FB / TikTok<br/>phase 2: API adapters]
    io --> man[Manual publish package<br/>IG / FB / TikTok today]
    loop[Publisher loop<br/>every 60 s: retries, status checks] --> yt
```

1. `batch` (scheduled 02:00) selects the highest-scoring ideas, asks an author for a storyboard, validates it and renders a preview.
2. From the phone, the author opens the panel, reads the teleprompter text and records one take.
3. The job queue (one render at a time) cleans the audio, aligns words with faster-whisper, renders the final video, burns captions, builds the thumbnail and per-platform metadata.
4. Approving a platform queues the upload on the IO queue, which runs it right away (YouTube is uploaded private with a `publishAt`, so it needs at least 15 minutes of lead). The publisher loop (every 60 s) only retries failures and checks the status of what was already uploaded. Instagram, Facebook and TikTok are phase 2: today they get a manual publish package.

Design decisions are recorded in [`docs/adr/`](docs/adr/):
[0001 hybrid authoring](docs/adr/0001-hybrid-authoring.md),
[0002 single-take voice](docs/adr/0002-single-take-voice.md),
[0003 Windows Task Scheduler](docs/adr/0003-windows-task-scheduler.md),
[0004 Manim-only MVP](docs/adr/0004-manim-only-mvp.md).
Full design: [`docs/superpowers/specs/`](docs/superpowers/specs/2026-11-23-bscode-studio-design.md).

## Daily workflow

Target: 30 to 60 minutes of human time per day for 2 videos.

| Step | Who | Typical time |
|---|---|---|
| Batch prepares 2 drafts with previews overnight | scheduler | unattended |
| Watch previews, read the script on the phone | you | ~2 min |
| Record one take per video | you | ~10 min with retakes |
| Cleanup, alignment, final render, captions, thumbnail | queue | ~10 min total, unattended |
| Review, edit texts, approve per platform | you | ~10 min |
| Post IG / FB / TikTok manually from the package | you | ~5 min |

Measured on the development laptop (CPU only, see [`docs/spikes/`](docs/spikes/2026-11-24-cpu-and-cli.md)): a final 1080x1920@30 render of a 45 s video takes about 48.5 s; faster-whisper `small` transcribes 46 s of audio in about 16.6 s.

## Setup (Windows)

Requirements: Windows 11, PowerShell, Python 3.13, Git, the [GitHub CLI](https://cli.github.com/) (`gh`, then run `gh auth login`; it creates and pushes the examples repo), [Claude Code](https://claude.com/claude-code) logged in (default author), [Tailscale](https://tailscale.com/) for phone access. Optional: [gitleaks](https://github.com/gitleaks/gitleaks) for a deeper secret scan of examples (`GITLEAKS_PATH`).

```powershell
git clone https://github.com/benedetto597/bscode-studio.git
cd bscode-studio
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
winget install Gyan.FFmpeg
python -m playwright install chromium
Copy-Item .env.example .env
```

Edit `.env`. Main variables (all in `.env.example`):

| Variable | Meaning |
|---|---|
| `BSCODE_DATA_DIR` | Directory holding `bscode.db`, `studio.db`, `media/` and `logs/` (outside git) |
| `BSCODE_SECRETS_DIR` | OAuth client JSON and tokens (outside git). Default: `$BSCODE_DATA_DIR/secrets`. Avoid `%APPDATA%`: processes launched from MSIX-packaged apps see a virtualized AppData that the terminal and Task Scheduler cannot see. |
| `BIND_HOST`, `PORT`, `ALLOW_ALL_INTERFACES` | Panel binding; refuses `0.0.0.0` unless explicitly allowed |
| `DRAFTS_PER_BATCH`, `ENABLED_LINES` | Drafts per night and enabled content lines |
| `AUTHOR_ORDER`, `CLAUDE_BIN`, `GEMINI_API_KEY`, `GEMINI_MODEL` | Author chain and credentials |
| `ENABLE_YOUTUBE`, `SCHEDULE_DEFAULTS`, `TIMEZONE` | Publishing flag and default slots |
| `ALLOWED_HOSTS` | JSON list of extra `Host` headers the panel accepts, on top of `127.0.0.1`, `localhost` and `*.ts.net` (blocks DNS rebinding) |
| `EXAMPLES_REPO`, `DEFAULT_REPO_URL`, `GIT_AUTHOR_*`, `GITLEAKS_PATH` | Per-video code example repo and its secret scan (`GITLEAKS_PATH` unset or blank = regex scan only) |
| `PLAYWRIGHT_BROWSERS_PATH` | Optional. Where Playwright Chromium lives (thumbnail render). Default: `$BSCODE_DATA_DIR/ms-playwright`; install with `$env:PLAYWRIGHT_BROWSERS_PATH=...; python -m playwright install chromium` |
| `HANDLE` | Optional. Single source for the handle: if set it wins everywhere (captions, video, thumbnail); otherwise `brand/brand.toml` is used |

Never commit `.env`. Logs pass through a redaction filter (tokens, API keys, OAuth `code`/`state` query values), and the OAuth libraries are kept at WARNING so `auth youtube` never logs the authorization code. Keep secrets out of examples anyway.

### YouTube

1. In Google Cloud Console create a project and enable **YouTube Data API v3**.
2. Create an **OAuth client ID** of type **Desktop app** and save the JSON in `$BSCODE_SECRETS_DIR`.
3. Set the OAuth consent screen to **In production**. In "Testing" mode refresh tokens expire after 7 days; unverified is fine for a single user.
4. Set `ENABLE_YOUTUBE=true` and authorize once (opens a browser):

```powershell
bscode-studio auth youtube
```

5. Request the free **YouTube API compliance audit** for the project. Until it passes, YouTube locks uploads from unverified API projects as private (see Known limitations).

### Phone access and scheduling

```powershell
.\scripts\tailscale-serve.ps1     # exposes the panel to your tailnet over HTTPS, prints the URL
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\register-tasks.ps1   # 02:00 batch + at-logon panel tasks
bscode-studio doctor              # checks ffmpeg, Manim, fonts, tokens, data dir, Tailscale
```

The panel task runs hidden (no console window) and is restarted up to 3 times, 1 minute apart, if it exits. `bscode-studio auth youtube` always asks for offline consent so Google returns a refresh token; if it does not, the command fails instead of saving a token that would expire in an hour.

### Connect Instagram & Facebook (Meta)

Instagram Reels and Facebook Reels publish through the Graph API from the Facebook Page `BSCode` and its linked Instagram professional account.

1. In the Meta developer app (**Development mode** is enough; you must have a role on the app, e.g. admin) add the Facebook Login product and register the redirect URI. Strict mode: it must equal `META_REDIRECT_URI` byte for byte, e.g. `https://<host>.ts.net/auth/meta/callback`.
2. Scopes requested: `instagram_basic`, `instagram_content_publish`, `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`, `business_management`.
3. Set in `.env`: `META_APP_ID`, `META_APP_SECRET` (only here, never committed), `META_REDIRECT_URI`, `META_PAGE_NAME` (default `BSCode`) or `META_PAGE_ID`, `META_GRAPH_VERSION`, and `ENABLE_INSTAGRAM=true` / `ENABLE_FACEBOOK=true`.
4. From a device on your tailnet open `https://<host>.ts.net/auth/meta/start` (or press *Conectar Meta* in the panel) and approve. It works over the tailnet because the callback is a browser redirect: the browser that approves is on the tailnet, Meta never has to reach the panel.
5. **Restart the panel after connecting Meta the first time**: with a token present at startup the Instagram/Facebook platforms switch from the manual kit to the API publisher; if the flag is on but Meta is not connected, startup logs a warning and keeps the manual kit. Reconnecting later (token refresh) needs no restart. `bscode-studio doctor` shows the connected page and `@username`.

IG/FB posts are not scheduled natively: the publisher loop sends them at `scheduled_at`. Each stage (container created, publish requested) is checkpointed, so after a crash or restart the loop resumes the same container and never re-publishes an already published id.

**Turning a flag off mid-flight.** If you set `ENABLE_INSTAGRAM`/`ENABLE_FACEBOOK` to `false` (or remove/revoke the Meta token) while a publication is in progress, it is left as a manual package: the API publisher no longer runs, but the container or video may already exist on Meta, or even be published. Check Instagram/Facebook before posting by hand to avoid a duplicate. If Meta rejects the token (error 190) the panel and `doctor` show "Meta: desconectado — reconecta"; press *Conectar Meta* again.

## CLI reference

| Command | Purpose |
|---|---|
| `bscode-studio batch` | Nightly batch: pick ideas, author storyboards, render previews |
| `bscode-studio serve [--host] [--port]` | Panel, serial job queue and publisher loop |
| `bscode-studio doctor` | Check the local environment |
| `bscode-studio idea add --title ... [--keywords] [--line] [--lang]` | Add a manual idea (gets a priority boost) |
| `bscode-studio draft render <draft_id> [--preset preview\|final]` | Silent render of a draft's storyboard for inspection |
| `bscode-studio auth youtube` | Authorize the YouTube channel |
| `bscode-studio examples sync` | Sync the examples repo description/topics, regenerate its index README and push it if it changed (`docs: update index`) |

## Windows notes / lessons learned

- **Secrets and browsers live under the data dir.** OAuth files go in `<BSCODE_DATA_DIR>\secrets` (default) and Playwright Chromium in `<BSCODE_DATA_DIR>\ms-playwright`. Apps packaged as MSIX (e.g. Claude Desktop) see a virtualized `%APPDATA%`/`%LOCALAPPDATA%` that the terminal and Task Scheduler cannot see, so anything installed or saved there from such an app is invisible to `bscode-studio serve`.
- **YouTube OAuth app** is in "production" (unverified, single user). Its consent-screen home, privacy and terms URLs are served from this repo's `gh-pages` branch (https://benedetto597.github.io/bscode-studio/): do not delete that branch.
- **Examples repo upkeep:** `bscode-studio examples sync` refreshes the GitHub description/topics and the index README of the examples repo.

## Radar contract

Ideas come from a separate trend-radar project through a shared SQLite file, `$BSCODE_DATA_DIR/bscode.db`. Both sides open it with `journal_mode=WAL` and `busy_timeout=5000`. The studio only reads ideas and updates `ideas.status`; the radar upserts only rows still `new`, so status changes are never overwritten. `evidence` is treated as opaque JSON. Semantics are defined in section 7 of the parent BSCode relaunch design and summarized in section 5.4 of the [studio design](docs/superpowers/specs/2026-11-23-bscode-studio-design.md).

## Testing

```powershell
ruff check .
pytest -m "not slow" -q   # what CI runs on every push: includes the render (Manim, ffmpeg) and browser (Playwright chromium) tests
pytest -m "not render and not browser and not slow" -q   # quicker local subset
pytest -m slow          # downloads a faster-whisper model (nightly in CI)
```

Publishers are tested against mocked HTTP and local bare git repos; no test touches a real platform.

## Cost

Everything runs free on the local machine. Claude Code is the default author. Gemini is only the fallback author when Claude fails and spends Google Cloud credits, so keep a budget alert on that project. YouTube Data API usage is designed to stay within the default free quota (about 3 Shorts per day).

## Known limitations

- YouTube uploads from unverified API projects are locked private until the API compliance audit passes; the panel flags "Locked private" so visibility can be flipped in YouTube Studio meanwhile. The locked-status and quota heuristics are still to be confirmed on a real account.
- Instagram, Facebook and TikTok are phase 2 (manual publish package today).
- The preview has no placeholder captions; the panel shows the full teleprompter text beside it instead.
- Custom scenes are AST-guarded and rendered in a sandboxed subprocess, but they are authored by our own LLM, not by a trusted human.
- Windows-first: scripts are PowerShell; CI runs on Ubuntu.

## License

MIT. See [LICENSE](LICENSE). Bundled fonts are under the SIL Open Font License.

## Resumen en español

`bscode-studio` es una fábrica local de videos cortos verticales, sin rostro y bilingües (ES/EN), narrados con la voz del autor. De noche genera borradores con vista previa a partir de ideas (radar de tendencias o manuales); durante el día se revisan, se graba una sola toma desde el celular (panel FastAPI + HTMX vía Tailscale), se alinea la voz con faster-whisper, se renderiza con Manim y se publica en YouTube de forma programada. Instagram, Facebook y TikTok quedan como paquete manual (API en fase 2). Todo es gratuito salvo el uso de Gemini como autor de respaldo, que consume créditos de Google Cloud. Requiere Windows 11, Python 3.13, ffmpeg y Claude Code; ver la sección Setup. Limitación principal: los videos de proyectos de YouTube sin verificar quedan privados hasta pasar la auditoría de la API.
