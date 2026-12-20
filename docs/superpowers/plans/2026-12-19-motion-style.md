# Motion-style shorts, lyrics and panel — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. In this repo the chosen executor is the **gemini-architect** flow (Claude writes each task brief + acceptance commands, the gemini-worker MCP implements in its own worktree, Claude reviews the diff); if Gemini's weekly quota runs out, Claude implements the remaining tasks itself.

**Goal:** Render every Short and lyrics video with a new HTML/CSS motion-design engine in BSCode colors, restyle captions and cover, and modernize the approval panel (dynamic + WCAG 2.2 AA).

**Architecture:** A storyboard becomes one HTML document (Jinja templates per beat kind + a small seek runtime); Playwright captures it frame by frame through CDP and pipes JPEGs to ffmpeg, in the same subprocess/timeout contract the Manim worker had. Kinds compute their sub-step times in Python (existing `plan_steps` + optional word anchors) and pass them as CSS variables. The panel keeps FastAPI + HTMX and gets a shared token stylesheet generated from `brand.toml`.

**Tech Stack:** Python 3.13, Jinja2, Playwright (Chromium, CDP), ffmpeg/libx264, FastAPI + HTMX, ASS captions via libass, pytest (markers `render`, `browser`, `slow`), ruff 0.17.6.

**Spec:** `docs/superpowers/specs/2026-12-19-motion-style-design.md` (read it first; section numbers below refer to it). Reference look: `docs/spikes/2026-12-19-html-scene/scene.html`.

## Global Constraints

- Branch `feat/motion-style`; never commit to `main`; never push without Edgar's OK.
- Output sizes unchanged: final 1080×1920@30, preview 540×960@15, test 270×480@10; design space 540×960 CSS px (`device_scale_factor` 2 / 1 / 0.5).
- Exact frame count per video: `sum(round(d * fps) for d in durations)`.
- Colors only from `brand/brand.toml` (bg `#0d1117`, fg `#e6edf3`, accent `#2f81f7`, accent2 `#3fb950`, warn `#f0883e`) and tints = brand color mixed with fg; deep edge `#05070a`, muted `#8b949e`, line `#30363d`. No purple/pink/red.
- Fonts bundled under `brand/fonts/` with their OFL.txt; no network fonts.
- Content zone y ∈ [8 %, 58 %] of the frame; captions y ∈ [60 %, 70 %]; bottom 28 % and right 10 % free.
- Chromium in the render worker: no network (abort every non-`file:` request), document in a temp dir, worker subprocess with `build_worker_env()` and the preset timeout.
- Old storyboards (no `section`, no `accent`, old param shapes) must validate and render unchanged.
- Free tools only; dev-only additions allowed: axe-core (MPL-2.0).
- ruff clean (`ruff check . && ruff format --check .`), unit suite green (`pytest -m "not slow and not render and not browser"`), and the task's own marked tests green.

## Review Focus

1. A beat shorter than its kind's step count (e.g. 1.5 s `concept_flow` with 5 boxes) must still render the final state on its last frame, not a half-animated one → test in Task 3.
2. Long or odd text (40-char code lines, 18-char box labels, accents/ñ/emoji in `on_screen_text`, `<script>` in any string) must stay inside the content zone and be escaped → tests in Tasks 5–7 (bbox) and Task 4 (escaping).
3. Alignment with zero matched words or anchors out of order must fall back to the plan, never reorder steps → test in Task 2.
4. Chromium crash / hang mid-capture must raise `RenderError` with a log tail within the timeout and leave no half-written `out` → test in Task 4.
5. Panel with JavaScript disabled or reduced motion: every action still reachable, nothing stuck invisible after a swap → test in Task 13 (axe + reduced-motion snapshot).

---

### Task 1: Brand fonts, logo and tokens

**Files:**
- Create: `brand/fonts/NotoSerif/NotoSerif-Italic.ttf` + `OFL.txt`; `brand/fonts/Anton/Anton-Regular.ttf` + `OFL.txt` (download needs Edgar's OK; if refused, `display` falls back to Inter Bold uppercase with −0.02em tracking); `brand/logo.png` (copy of the channel icon, 512 px).
- Modify: `brand/brand.toml` (`[fonts] serif = "Noto Serif"`, `display = "Anton"`; `logo = "logo.png"`), `src/bscode_studio/brand.py`.
- Create: `src/bscode_studio/brand_tokens.py`.
- Test: `tests/unit/test_brand.py`.

**Interfaces:**
- Produces: `Brand.font_serif: str`, `Brand.font_display: str`, `Brand.logo: str` (file name relative to brand dir); `brand_tokens.css_tokens(brand: Brand) -> str` returning a `:root{...}` block with `--bg --deep --fg --muted --line --surface --accent --accent-2 --warn --accent-tint --sans --mono --serif --display`; `brand_tokens.tint(hex_a: str, hex_b: str, t: float) -> str`; `brand_tokens.accent_hex(brand: Brand, accent: str) -> str` (`blue`→`brand.accent`, `green`→`brand.accent2`, `orange`→`brand.warn`; unknown → `brand.accent`).

- [ ] Step 1: tests `test_brand_loads_serif_display_logo` (values from brand.toml), `test_css_tokens_contains_only_brand_colors` (every `#rrggbb` in output ∈ brand colors ∪ {`#05070a`, `#8b949e`, `#30363d`} ∪ tints), `test_tint_midpoint` (`tint("#000000", "#ffffff", .5) == "#808080"`).
- [ ] Step 2: run `pytest tests/unit/test_brand.py -v` → FAIL.
- [ ] Step 3: implement fields with defaults (old brand.toml without the keys still loads) and `brand_tokens.py`.
- [ ] Step 4: run → PASS; `ruff check .`.
- [ ] Step 5: commit `feat(brand): serif/display fonts, logo and CSS tokens`.

### Task 2: Step schedule with word anchors

**Files:**
- Create: `src/bscode_studio/render/html/__init__.py`, `src/bscode_studio/render/html/schedule.py`.
- Test: `tests/unit/test_html_schedule.py`.

**Interfaces:**
- Consumes: `render.kinds._timing.plan_steps`, `voice.transcribe.Word`.
- Produces: `@dataclass(frozen=True) StepSpec(weight: float = 1.0, max_anim: float = 0.6, anchor: str | None = None)`; `@dataclass(frozen=True) Timed(start: float, dur: float)` (seconds, absolute in the video); `schedule(specs: Sequence[StepSpec], beat_start: float, duration: float, fps: int, words: Sequence[Word] | None = None) -> list[Timed]`.

Rules: base times from `plan_steps(duration, fps, [s.weight...], max_anim=[s.max_anim...])` converted to seconds (frame-exact); with `words`, a step whose `anchor` normalizes (lowercase, strip accents/punctuation) to a token found among the beat's words (`beat_start <= w.start < beat_start + duration`) starts at `w.start − 0.15`, clamped to `[previous step start, beat end − dur]`; anchors that would move a step before the previous one are ignored; `dur` keeps the planned value; a step with 0 planned frames gets `dur = 0`.

- [ ] Step 1: tests `test_schedule_matches_plan_without_words`, `test_anchor_moves_step_to_word_minus_015`, `test_anchor_out_of_order_is_ignored`, `test_anchor_not_spoken_keeps_plan`, `test_accent_insensitive_anchor` ("Función" matches word "funcion,"), `test_too_short_beat_has_zero_duration_steps` (1.5 s, 5 steps, fps 30 → last frame time ≥ every `start + dur`).
- [ ] Step 2: run → FAIL. Step 3: implement. Step 4: run → PASS.
- [ ] Step 5: commit `feat(render): step schedule with word anchors`.

### Task 3: HTML engine core (document, capture, worker)

**Files:**
- Create: `src/bscode_studio/render/html/document.py`, `capture.py`, `worker.py`, `static/runtime.js`, `static/base.css`, `templates/document.html.j2`, `templates/kinds/_fallback.html.j2`, `templates/partials/pill.html.j2`, `kinds.py` (registry).
- Modify: `src/bscode_studio/render/engine.py` (`render_storyboard(..., words: list[Word] | None = None)`; always the HTML worker; `job.json` gains `"words"`), `src/bscode_studio/pipeline/voice_job.py` (`_finalize` passes `words=words`).
- Test: `tests/unit/test_html_document.py`, `tests/integration/test_html_engine.py` (marker `browser`).

**Interfaces:**
- Consumes: Task 1 tokens, Task 2 `schedule`.
- Produces:
  - `kinds.KindSpec(template: str, plan: Callable[[BaseModel, float, int, Sequence[Word] | None, float], dict])` and `kinds.REGISTRY: dict[str, KindSpec]`; a kind's `plan(params, duration, fps, words, beat_start)` returns the template context (must include `steps: list[Timed]`). Unknown kinds and `custom` failures use `_fallback` (renders `on_screen_text` as a keyword).
  - `document.build_document(sb: Storyboard, durations: list[float], brand: Brand, *, fps: int, words: Sequence[Word] | None = None, custom_html: dict[str, str] | None = None) -> str` (full HTML, autoescaped; beat `i` is `<section class="beat" data-start data-end>`; global layers: grid, glow, particles, camera drift, section pill per spec §4 Sections; transitions per spec §3.3; `--accent` is set from `accent_hex(brand, sb.accent)` and the other two brand accents become `--accent-2`/`--accent-3`).
  - `capture.capture(html: str, assets: Path, out: Path, *, width: int, height: int, fps: int, frames: int, timeout: float) -> Path` (temp dir with `index.html`, fonts and logo copied from `assets`; viewport 540×960 with `device_scale_factor = width / 540`; JPEG q 93 via CDP; ffmpeg `libx264 -crf 18 -pix_fmt yuv420p -movflags +faststart`; writes to `out.with_suffix(".part.mp4")` then renames).
  - `window.__seek(t)` in `runtime.js`: pauses all `document.getAnimations()` at `t*1000`, toggles `hidden` on beats outside `[start−0.5, end+0.5]`, moves `.dot[data-path]` along SVG paths, sets `--n` counters; `window.__ready` resolves after `document.fonts.ready`.
- `worker.py`: `python -m bscode_studio.render.html.worker job.json` → reads job, builds document, captures; exit code ≠ 0 on any error.

- [ ] Step 1: unit tests `test_document_has_one_section_per_beat_with_offsets` (fake storyboard from `authoring/fake_storyboard.json`, durations `[2,3,3,3,2]` → `data-start` `0,2,5,8,11`), `test_document_escapes_text` (`on_screen_text="<script>x</script>"` appears escaped), `test_old_storyboard_without_section_has_single_pill`, `test_unknown_kind_uses_fallback`.
- [ ] Step 2: integration tests (marker `browser`): `test_render_exact_frames_and_size` (fake storyboard, test preset → ffprobe frames == `sum(round(d*10))`, 270×480), `test_seek_is_deterministic` (capture the same `t` twice → identical bytes), `test_no_network_requests` (an `<img src="https://example.com/x.png">` in a custom fragment is aborted, render still succeeds), `test_timeout_raises_render_error_without_out_file` (timeout 0.5 s → `RenderError`, `out` absent).
- [ ] Step 3: run both → FAIL. Step 4: implement (port the spike; keep `RenderPreset`, `RenderError`, `build_worker_env`). Step 5: run → PASS; `pytest tests/integration/test_engine.py` updated to the new engine (drop Manim-specific asserts).
- [ ] Step 6: commit `feat(render): HTML scene engine (document, capture, worker)`.

### Task 4: Storyboard schema and prompts for the new language

**Files:**
- Modify: `src/bscode_studio/storyboard/schema.py`, `src/bscode_studio/authoring/prompts/storyboard.md`, `src/bscode_studio/authoring/prompts/custom_scene.md`, `src/bscode_studio/authoring/fake_storyboard.json`.
- Test: `tests/unit/test_schema.py`.

**Interfaces:**
- Produces: `Beat.section: str | None` (≤ 18 chars); `Storyboard.accent: Literal["blue","green","orange"] = "blue"`; `Kind` adds `"keyword","stat","compare","list","terminal"`; param models exactly as spec §5.1/§5.2 tables: `TitleCardParams.kicker: str | None (≤ 40)`, `.ribbon: str | None (≤ 3 words)`; `ConceptBox(label ≤ 18, sub: str | None ≤ 24, icon: str | None)`, `ConceptFlowParams.boxes: list[str | ConceptBox]` (strings normalized to `ConceptBox`); `CodeRevealParams.filename: str | None (≤ 28)`, `.note: str | None (≤ 32)`; `KeywordParams(word ≤ 14, chips: list[str ≤ 24] max 3)`; `StatItem(value: float, unit: str ≤ 8 = "", label ≤ 28, bar: float | None in [0,1])`, `StatParams(items 1–3)`; `CompareRow(label ≤ 22, left ≤ 14, right ≤ 14)`, `CompareParams(left ≤ 16, right ≤ 16, rows 1–5)`; `ListItem(label ≤ 28, tag: str | None ≤ 12)`, `ListParams(title ≤ 28, items 2–6)`; `TermLine(cmd: str | None ≤ 40, out: str | None ≤ 40)` (at least one set), `TerminalParams(title ≤ 24 = "terminal", lines 1–10)`. Icon names: an allowlist of 24 Lucide names defined in `schema.ICONS` (builder picks them; unknown → None).
- Prompt: add kinds, `section`, `accent`; ask for ≥ 3 distinct kinds, 2–4 sections, one `keyword` or `stat` mid-video; custom beats now return an HTML fragment (spec §5.3).

- [ ] Step 1: tests `test_old_fake_storyboard_still_valid` (load the pre-change JSON fixture copied to `tests/fixtures/storyboard_v1.json`), `test_concept_flow_accepts_strings_and_objects`, `test_section_too_long_rejected`, `test_accent_default_blue`, one `test_<kind>_limits` per new kind (over-length rejected), `test_json_schema_lists_new_kinds`.
- [ ] Step 2: FAIL → Step 3 implement → Step 4 PASS.
- [ ] Step 5: commit `feat(storyboard): sections, accent and new kinds`.

### Task 5: Kinds A — title_card, keyword, concept_flow, cta

**Files:**
- Create: `render/html/templates/kinds/{title_card,keyword,concept_flow,cta}.html.j2`, `render/html/kinds_a.py` (their `plan` functions), `render/html/static/icons/` (inline SVG partials).
- Test: `tests/integration/test_html_kinds.py` (marker `browser`).

**Interfaces:**
- Consumes: Task 3 `KindSpec/REGISTRY`, Task 4 params.
- Produces: registry entries for the four kinds. Anchors: title_card → emphasis term; keyword → `word`; concept_flow → each box `label`; cta → none.
- Look per spec §4–§5 and the spike (`title_card` = spike hook, `concept_flow` = spike cards + connectors + dots, `cta` = BSCode end card with "Seguir" → "Siguiendo ✓").

- [ ] Step 1: tests: shared helper `last_frame_boxes(kind, params, duration)` renders one beat at final scale and returns element bounding boxes via `page.evaluate`; per kind `test_<kind>_stays_in_content_zone` (all boxes within x ∈ [0, 0.9·W], y ∈ [0.08·H, 0.58·H]) using the longest allowed strings; `test_concept_flow_five_boxes_fit`; `test_cta_shows_handle_not_url`.
- [ ] Step 2: FAIL → Step 3 implement → Step 4 PASS.
- [ ] Step 5: render a contact sheet `pytest -m browser tests/integration/test_html_kinds.py --sheet out/kinds_a.jpg` (helper writes it) and attach it to the review.
- [ ] Step 6: commit `feat(render): title_card, keyword, concept_flow and cta kinds`.

### Task 6: Kinds B — code_reveal, terminal, array_steps

Same structure as Task 5 (`kinds_b.py`, three templates, tests in `test_html_kinds.py`). Anchors: code_reveal → none (typing follows the plan), highlight steps anchor on `note`; terminal → each `cmd`'s first word; array_steps → `label` of each op. Syntax colors from Task 1 tokens (spec §7 mapping) via Pygments tokens → CSS classes. Tests: `test_code_reveal_18x40_fits`, `test_terminal_10_lines_fit`, `test_array_steps_10_values_fit`, each also in-zone. Commit `feat(render): code_reveal, terminal and array_steps kinds`.

### Task 7: Kinds C — stat, compare, list

Same structure (`kinds_c.py`). `list` uses the CSS-3D perspective floor background variant. Count-ups format with `es` thousands separator (`976.919`). Anchors: stat → item `label`; compare → row `label`; list → item `label`. Tests: `test_stat_three_items_fit`, `test_stat_count_reaches_value_on_last_frame` (text equals formatted value), `test_compare_five_rows_fit`, `test_list_six_items_fit`. Commit `feat(render): stat, compare and list kinds`.

### Task 8: `custom` as sanitized HTML

**Files:**
- Create: `src/bscode_studio/render/html/sanitize.py`.
- Modify: `src/bscode_studio/pipeline/custom_scenes.py` (guard → sanitizer + test render + bbox check; fallback to `keyword` from `on_screen_text` and an event `custom_fallback`), `src/bscode_studio/web/templates/draft.html` (flag line when a fallback happened).
- Test: `tests/unit/test_sanitize.py`, `tests/unit/test_custom_scenes.py`.

**Interfaces:**
- Produces: `sanitize.sanitize_fragment(html: str) -> str` (raises `UnsafeFragment` on disallowed content instead of silently stripping); allowlists exactly as spec §5.3; style properties allowlist: `color background background-color border border-radius opacity transform transform-origin animation animation-delay animation-duration width height left top right bottom position display gap padding margin font-size font-weight letter-spacing text-align filter box-shadow stroke-dasharray stroke-dashoffset`.

- [ ] Step 1: tests `test_rejects_script`, `test_rejects_event_handler`, `test_rejects_url_in_style`, `test_rejects_import`, `test_keeps_allowed_svg`, `test_fallback_when_fragment_overflows` (custom_scenes with a fake author returning a 2000 px wide div → beat becomes keyword, event recorded).
- [ ] Step 2: FAIL → Step 3 implement → Step 4 PASS. Step 5: commit `feat(render): sanitized HTML custom scenes`.

### Task 9: Captions in short phrases

**Files:** Modify `src/bscode_studio/captions/ass.py`; Modify `pipeline/voice_job.py` (pass `emphasis` words and accent). Test `tests/unit/test_captions.py`.

**Interfaces:**
- Produces: `group_words(words, max_words: int = 3, max_chars: int = 16) -> list[list[Word]]` (punctuation breaks first); `build_ass(words, brand, *, emphasis: set[str] = frozenset(), accent: str | None = None, width=1080, height=1920) -> str` — style `Cap`: Inter Bold 76, white, outline 6 (`#05070a`), shadow 2, alignment 2, MarginV 680; each event `{\fad(120,0)}`; emphasized words wrapped in `{\c&H..&}` accent color (normalized match, accents ignored). `voice_job` builds `emphasis` = title_card `emphasis` terms + `keyword.word` + every `section` label, split into words, keeping words ≥ 4 chars (so stopwords from `on_screen_text` are never colored — this narrows spec §6 on purpose); `accent = accent_hex(brand, sb.accent)`. SRT/VTT keep using `group_words` (now shorter chunks).

- [ ] Step 1: tests `test_groups_at_most_3_words_16_chars`, `test_breaks_on_punctuation`, `test_emphasis_word_colored_accent`, `test_no_karaoke_tags` (`\k` absent), `test_style_line_values` (76, MarginV 680).
- [ ] Step 2: FAIL → Step 3 implement → Step 4 PASS. Step 5: commit `feat(captions): Fazt-style short phrases with accent keywords`.

### Task 10: Lyrics on the HTML engine

**Files:**
- Create: `render/html/templates/lyrics.html.j2`, `render/html/lyrics_doc.py`.
- Modify: `src/bscode_studio/render/lyrics.py` (keep `render_lyrics_video` / `render_lyrics_frame` signatures; implement through `capture`), `src/bscode_studio/lyrics/fragment.py` (`TAIL_SECONDS = 1.8`), `src/bscode_studio/pipeline/lyrics.py` (`build_lyrics_draft(..., reuse_code: bool = False)` reads `lyrics_code.json` instead of `_write_code`; `rebuild_lyrics_draft(..., reuse_code=False)` forwards it).
- Test: `tests/unit/test_lyrics.py`, `tests/integration/test_lyrics_pipeline.py`.

**Interfaces:**
- Produces: `lyrics_doc.build_lyrics_document(code: LyricsCode, fragment: Fragment, style: Style, *, artist: str, title: str, language: str, handle: str, brand: Brand, fps: int) -> str`; the typing schedule reuses `render.lyrics.type_schedule` unchanged. Status chip text per spec §7 (`✓ query OK` / `✓ ok` / `✓ 0 errors`).

- [ ] Step 1: tests `test_lyrics_video_frame_count_and_size` (browser), `test_tail_is_1_8`, `test_rebuild_reuse_code_makes_no_llm_call` (fake author raises if called), `test_lyrics_colors_are_brand_only` (scan document CSS hex colors as in Task 1).
- [ ] Step 2: FAIL → Step 3 implement (delete the Pillow painter and `THEMES`) → Step 4 PASS.
- [ ] Step 5: commit `feat(lyrics): HTML engine, brand syntax colors, reuse saved code`.

### Task 11: Cover

**Files:** Modify `brand/thumbnail.html.j2`, `src/bscode_studio/thumbnail/render.py` (`render_thumbnail(title, frame, out, brand, brand_dir, *, browsers_path=None, emphasis: str | None = None, section: str | None = None)`), `pipeline/voice_job.py` (pass first title_card emphasis and first section). Test `tests/integration/test_thumbnail.py`: `test_cover_size_and_brand_colors`, `test_cover_without_emphasis_still_renders`. Commit `feat(thumbnail): motion-style cover`.

### Task 12: Panel design system and shell

**Files:**
- Create: `src/bscode_studio/web/static/tokens.css` route (served by `GET /static/tokens.css` from `brand_tokens.css_tokens`), `web/templates/partials/confirm_dialog.html`.
- Modify: `web/templates/base.html` (skip link, `<header>`/`<main id="main">`/`<nav>` landmarks, `aria-live="polite"` region `#live`, `<meta name="view-transition" content="same-origin">`, htmx `globalViewTransitions: true`), `web/static/app.css` (rewrite on tokens: grid background, glass cards, pills, focus ring 3:1, 44 px targets, `@media (prefers-reduced-motion: reduce)` disables all animation/transition), `web/static/app.js` (replace `hx-confirm` with `<dialog>`: `htmx:confirm` handler, focus trap, Esc closes, returns focus).
- Create: `tests/integration/test_panel_a11y.py` (marker `browser`): spins the app with fixture data (reuse `tests/conftest.py` factories), runs axe-core (vendored `tests/assets/axe.min.js`, MPL-2.0) on `/`, `/drafts/{id}` (one per state), `/publications`, `/status`.

- [ ] Step 1: tests `test_axe_no_serious_or_critical`, `test_skip_link_first_focus`, `test_confirm_dialog_keyboard` (Tab cycles inside, Esc closes, focus returns), `test_reduced_motion_no_running_animations` (emulate reduced motion → `document.getAnimations().length == 0` after load).
- [ ] Step 2: FAIL → Step 3 implement → Step 4 PASS; existing `tests/integration/test_web.py` green.
- [ ] Step 5: commit `feat(panel): design system, accessible shell and dialogs`.

### Task 13: Panel screens — Today, Publications, Status

**Files:** Modify `web/templates/today.html`, `publications.html`, `status.html`, partials used by them, `web/routes/today.py` and `status.py` (a `poll` flag in context = any draft/job processing). Tests in `tests/integration/test_web.py` + `test_panel_a11y.py`.

Behavior: cards with cover, state chip (icon + text), next action; staggered entrance; `hx-get` partial with `hx-trigger="every 5s"` only when `poll` is true (assert attribute absent otherwise); status checks live the same way; state changes also written to `#live`.

- [ ] Step 1: tests `test_today_polls_only_while_processing`, `test_status_polls_only_while_processing`, `test_state_chip_has_text_not_only_color`, axe on the three pages.
- [ ] Step 2: FAIL → Step 3 implement → Step 4 PASS. Step 5: commit `feat(panel): live Today, Publications and Status`.

### Task 14: Panel screen — Draft

**Files:** Modify `web/templates/draft.html`, `partials/beats.html`, `partials/platform.html`, `partials/job.html`, `web/static/recorder.js`, `web/routes/drafts.py` (context: `step_index`, beat segments with `%` widths, `vtt_url`). Tests in `tests/integration/test_web.py`, `test_panel_a11y.py`.

Behavior: stepper (Grabar → Procesando → Revisar → Aprobar → Publicado) with `aria-current="step"`; beats timeline (segments ∝ duration, low confidence = icon + "baja"); sticky bottom action bar with the state's primary action; `<video>` with `<track kind="captions" srclang="es" src=vtt_url default>`; tabs: `role=tablist`, Left/Right/Home/End keys, `aria-controls`; teleprompter size S/M/L stored in `localStorage["tp-size"]`; form errors with `aria-describedby` + `aria-invalid`.

- [ ] Step 1: tests `test_stepper_marks_current_state` (one per state), `test_beat_segments_sum_100`, `test_video_has_vtt_track_when_present`, `test_tabs_keyboard` (browser), `test_teleprompter_size_persists` (browser), axe on each draft state.
- [ ] Step 2: FAIL → Step 3 implement → Step 4 PASS. Step 5: commit `feat(panel): draft stepper, beat timeline, accessible review`.

### Task 15: Re-render command

**Files:** Modify `src/bscode_studio/cli.py` (`draft rerender`), Create `src/bscode_studio/pipeline/rerender.py`. Test `tests/unit/test_cli.py`, `tests/integration/test_voice_job.py`.

**Interfaces:**
- Produces: `rerender.rerender_draft(svc: Services, draft_id: str) -> str` returning what was done (`"preview"`, `"final"`, `"lyrics"`, `"skipped:<state>"`): `awaiting_voice` → preview with est_seconds; `ready_for_review` educational → `voice_job.rerender_with_timings` with the saved alignment timings (through the job queue, like the panel nudge); lyrics in `ready_for_review` → `rebuild_lyrics_draft(reuse_code=True)`; `approved`/`published`/`scheduled`/`failed` → skipped. CLI: `bscode-studio draft rerender DRAFT_ID` or `--all-open`; prints one line per draft.

- [ ] Step 1: tests `test_rerender_skips_approved`, `test_rerender_awaiting_voice_renders_preview`, `test_rerender_ready_uses_saved_alignment` (no transcribe call), `test_rerender_lyrics_reuses_code`, `test_cli_all_open_lists_each_draft`.
- [ ] Step 2: FAIL → Step 3 implement → Step 4 PASS. Step 5: commit `feat(cli): draft rerender for open drafts`.

### Task 16: Remove Manim, docs

**Files:** Delete `src/bscode_studio/render/kinds/` (move `_timing.py` to `render/html/timing.py` first and update imports), `render/worker.py`, `render/fonts.py`, `storyboard/guard.py` AST parts no longer used, Manim tests; Modify `pyproject.toml` (drop `manim`, `manimpango`; markers: `render` → "needs Playwright chromium and ffmpeg"), `.github/workflows/*.yml` (drop Manim system deps), `src/bscode_studio/doctor.py` (Manim check → Chromium + fonts check), `README.md` (features, architecture, render numbers), `docs/adr/0005-html-scene-engine.md` (supersedes 0004), `docs/CHECKPOINT.md`.

- [ ] Step 1: `rg -n "manim" src tests` → only historical docs remain.
- [ ] Step 2: full unit suite + `-m "render or browser"` green; `ruff check . && ruff format --check .`.
- [ ] Step 3: commit `refactor: drop Manim, ADR 0005, docs`.

### Task 17: Acceptance and re-render of open drafts

- [ ] Step 1: performance — final render of `authoring/fake_storyboard.json` at 45 s total; record wall time (must be ≤ 3 min; hard limit 5 min) in `docs/spikes/2026-12-19-html-scene/README.md`.
- [ ] Step 2: Edgar records one real Short from the panel (S23 over Tailscale) → final + cover; and builds one lyrics draft. Both approved by Edgar.
- [ ] Step 3: manual a11y pass on the S23 (screen reader on, reduced motion on) on Hoy and one draft.
- [ ] Step 4: back up `studio.db` to `bscode-data/backups/`, then `bscode-studio draft rerender --all-open` from the Terminal panel; spot-check 3 drafts in the panel.
- [ ] Step 5: whole-branch review (superpowers:requesting-code-review), fix findings, then ask Edgar before merging to `main`.

## Deviations during execution (2026-12-20)

- `KindSpec.plan` signature: `plan(beat, start, duration, fps, words)`.
- `fake_storyboard.json` stays in the old format; no separate `storyboard_v1` fixture.
- Tokens route is `/tokens.css` (not `/static/tokens.css`).
- Panel Tasks 12–14 ran as one Gemini task (T-0149).
- Task 15 adds `build_lyrics_draft(..., reuse_code=True)` and `rerender_draft(..., lyrics_fetch=, lyrics_render=)`; open states are `awaiting_voice` and `ready_for_review` (lyrics only in review).
- Task 11 adds `build_cover_html` / `split_emphasis` (unit-testable without a browser) and `voice_job._cover_hints`.
