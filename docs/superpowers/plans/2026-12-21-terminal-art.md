# Terminal art line — implementation plan

> Executed natively in one session (superpowers:executing-plans), branch `feat/terminal-art`.

**Goal:** a "Nuevo arte en terminal" card that turns a reference into a looping brand reel draft.

**Architecture:** a new package `bscode_studio.terminal_art` (pure functions + one subprocess
worker) and a pipeline `pipeline/terminal.py` shaped like `pipeline/lyrics.py`.

**Tech stack:** numpy, Pillow, ffmpeg, yt-dlp, FastAPI/HTMX panel.

**Spec:** `docs/superpowers/specs/2026-12-21-terminal-art-design.md`

## Global constraints

- 1080x1920, 30 fps, 8-15 s; colors only from `brand.toml`; no new state in the DB.
- The LLM returns names and texts, never code. Links: https, allowlisted hosts, no cookies.
- Work only on this branch: another session is editing `main`.

## Review focus

1. White-background image: must not become a solid block of letters.
2. Very short or already looping GIF: repeats whole cycles, no visible jump.
3. Link that needs a login or is not a video: clear Spanish message, draft kept as failed.
4. Song or reference without enough audio after the chosen moment: loops instead of going silent.
5. Reference with no audio track and "audio de la referencia" chosen: explained before rendering.

## Tasks

1. **Loop engine** — `terminal_art/source.py` (`load_reference`, `focus_crop`), `terminal_art/loop.py`
   (`find_loop`, `close_loop`). Tests: seam no larger than ordinary frame steps; short clips repeat.
2. **Kit and script** — `terminal_art/kit.py` (the `terminal` module the script imports),
   `terminal_art/script.py` (`ScriptNames`, `build_script`). Tests: the script compiles, runs, and
   spells `bscode.dev`; bad names are refused.
3. **Renderer** — `terminal_art/window.py`, `terminal_art/render.py`, `terminal_art/worker.py`.
   Tests: `frame(0) == frame(T)`, palette, exact duration.
4. **Sample** — the waves video, shown to Edgar.
5. **Links and audio** — `terminal_art/fetch.py`, `terminal_art/audio.py`. Tests: host allowlist,
   argv, seam, short songs.
6. **Pipeline** — `pipeline/terminal.py`, author `describe_reference`, publisher rule, CLI
   `draft terminal`, rerender. Tests mirror `test_lyrics_pipeline`.
7. **Panel** — card, upload route, draft page sound section, rebuild. Tests in `test_web.py` style.
8. **End to end** — the real panel on a copy of the data folder, then README and checkpoint.
