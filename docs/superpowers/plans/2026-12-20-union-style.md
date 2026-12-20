# Union Style Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make every surface of bs-studio (Shorts, lyrics, covers, panel) look like the first motion sample while keeping today's HTML engine and its kinds.

**Architecture:** Restyle in place: brand tokens (Inter Bold as display), kind planners and their CSS, the authoring prompt, the cover template and the panel templates/CSS. No new kinds, no new pages.

**Tech Stack:** Python 3.13, Jinja2, CSS, Playwright Chromium, FastAPI + HTMX, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-12-20-union-style-design.md`

**Execution:** Gemini (gemini-worker) implements each task in its own worktree off `feat/union-style`; Claude reviews diffs and contact sheets and merges into `feat/union-style`. Wave 1 runs Tasks 1, 3 and 4 in parallel (disjoint files); Task 2 starts after Task 1 is merged (same files).

## Global Constraints

- Display font is Inter Bold (700); no file, face or token may reference Anton afterwards.
- Palette only from brand tokens: accent `#2f81f7`, ok `#3fb950`, warn `#f0883e`, fg `#e6edf3`, muted `#8b949e`, line `#30363d`, deep `#05070a`.
- Serif italic = `var(--serif)` (Noto Serif Italic); mono = `var(--mono)`.
- Video content zone stays 448×428 CSS px; frames stay deterministic (same input → same frame MD5).
- Sanitizer allowlist and the custom-scene prompt box (448×428) unchanged.
- Panel: no change to routes, HTMX attributes, ids, or polling; icons `aria-hidden="true"`; text contrast ≥ 4.5:1.
- `ruff check .` and `ruff format --check .` clean; `pytest -m "not slow"` green.

## Review Focus

1. A title whose emphasis is the last word (`post` empty) → no serif line and no empty element; with no emphasis at all → plain headline.
2. A long keyword (e.g. "Kubernetes", "PostgreSQL") → still fits 448 px in Inter Bold without wrapping.
3. concept_flow with `highlight` at 0 or at the last index, or 3+ boxes on one side → valid layout (converge with one empty row, or zigzag fallback), every card inside the zone.
4. array_steps without `title`/`tagline` (old storyboards) → card without heading, nothing empty rendered.
5. Panel pages with an empty group or zero publications → headings still render; no icon tile without its heading.

---

### Task 1: Inter Bold display, title card, keyword, cover

**Files:**
- Modify: `brand/brand.toml` (`display = "Inter"`), `src/bscode_studio/brand.py` (default `font_display = "Inter"`), `src/bscode_studio/brand_tokens.py` (drop the Anton face; `--display` resolves to Inter), `src/bscode_studio/render/html/kinds_a.py` (`_display_size`, `plan_title_card`), `src/bscode_studio/render/html/templates/kinds/title_card.html.j2`, `src/bscode_studio/render/html/templates/kinds/keyword.html.j2` (only if markup must change), `src/bscode_studio/render/html/static/kinds/kinds_a.css` (`.tc-*`, `.kw-*` rules only), `brand/thumbnail.html.j2`, `README.md`, `docs/adr/0005-html-scene-engine.md` (Anton mentions)
- Delete: `brand/fonts/Anton/` (font + OFL.txt)
- Test: `tests/unit/test_brand.py`, `tests/unit/test_html_document.py` (or a new `tests/unit/test_title_card.py`), `tests/unit/test_cover_html.py`

**Interfaces:**
- Produces: `plan_title_card(...)` ctx keeps keys `pre`, `keyword`, `post`, `subline`, `kicker`, `ribbon`, `keyword_size`, `steps`, `step_*`; new key `step_post: Timed | None`; `subline` is `None` whenever `post` is non-empty.
- Produces: `_display_size(text, *, max_px, min_px) -> int` sized so `size * 0.62 * display_width(longest_word) <= 448`.

- [ ] **Step 1: Write the failing tests**
  - `test_display_font_is_inter`: `Brand` loaded from `brand/brand.toml` has `font_display == "Inter"`; `"Anton"` not in `css_tokens(brand)` nor in `font_faces(brand, uri)`; `brand/fonts/Anton` does not exist.
  - `test_title_card_post_becomes_serif_line`: text `"¿Cómo ordena datos una computadora?"`, emphasis `["ordena"]`, `on_screen_text="¿Cómo ordena una computadora?"` → `pre == "¿Cómo"`, `keyword == "ordena"`, `post == "datos una computadora?"`, `subline is None`, `step_post is not None`.
  - `test_title_card_subline_only_without_post`: text `"Aprende SQL"`, emphasis `["SQL"]`, `on_screen_text="Consultas en 30 s"` → `post == ""`, `subline == "Consultas en 30 s"`.
  - `test_display_size_fits_inter_bold` (parametrized `"bitcoin"`, `"ordena"`, `"PostgreSQL"`, `"Kubernetes"`, `"API"`): `size * 0.62 * display_width(word) <= 448` and `size >= 44`.
  - `test_cover_closing_phrase_is_serif`: `build_cover_html("¿Cómo ordena datos?", frame, brand, brand_dir, emphasis="ordena")` contains the keyword in `class="kw"` and `"datos?"` inside an element with class `post`; the HTML has no `Anton`.
  - Rendered title card HTML (via `build_document` on a one-beat storyboard): the `post` text sits in an element with class `tc-post`, not `tc-affix`.
- [ ] **Step 2:** `pytest tests/unit/test_brand.py tests/unit/test_cover_html.py tests/unit/test_html_document.py -q` → the new tests fail.
- [ ] **Step 3: Implement.** `.tc-key` / `.kw-word`: `font: 700 … var(--sans)`, `letter-spacing: -.045em`, blue text-shadow glow as in the spike (`0 0 18px rgba(accent,.55), 0 0 60px rgba(accent,.35)`). `.tc-affix` (lead-in): Inter 700 36px white. New `.tc-post`: `font: italic 400 40px/1.15 var(--serif); color: var(--warn); text-shadow: 0 0 22px rgba(240,136,62,.45)` (shrink to 32px when longer than 22 characters). Cover: keyword span with the blue glow, `post` on its own line in orange serif italic, background grid + blue halo + vignette like the video stage.
- [ ] **Step 4:** same pytest command → pass; `pytest tests/integration/test_html_kinds_a.py tests/integration/test_thumbnail.py -q` → pass; `ruff check . && ruff format --check .` clean.
- [ ] **Step 5: Commit** `style(brand): Inter Bold display, orange serif closing line, cover to match`.

### Task 2: Concept flow converge layout and card palette (after Task 1)

**Files:**
- Modify: `src/bscode_studio/render/html/kinds_a.py` (`plan_concept_flow`, `_flow_geometry` or a new `_converge_geometry`), `src/bscode_studio/render/html/templates/kinds/concept_flow.html.j2`, `src/bscode_studio/render/html/static/kinds/kinds_a.css` (`.cf-*` rules only)
- Test: `tests/unit/test_concept_flow_layout.py` (new), `tests/integration/test_html_kinds_a.py`

**Interfaces:**
- Produces: ctx gains `layout: Literal["converge", "zigzag"]`; each card gains `tone: Literal["warn", "neutral", "hero"]` and the hero card `kicker: str | None` (= its `sub`); connectors keep their keys (`id`, `d`, `x1..y2`, `start`, `dur`, `dot_*`, `focused`).

- [ ] **Step 1: Write the failing tests** (`tests/unit/test_concept_flow_layout.py`)
  - `test_converge_when_highlight_has_room`: boxes `["Problema", "Pasos precisos", "Código", "Resultado"]`, highlight 1 → `layout == "converge"`; card 0 tone `warn` in the top row; card 1 tone `hero`, the widest card, below card 0; cards 2-3 tone `neutral`, same `y`, below the hero; 3 connectors: 0→hero, hero→2, hero→3.
  - `test_zigzag_without_highlight`: 3 boxes, highlight `None` → `layout == "zigzag"`; first card tone `warn`, others `neutral`.
  - `test_zigzag_when_a_row_overflows`: 5 boxes, highlight 0 (4 after) → `layout == "zigzag"`.
  - `test_every_card_inside_zone` (parametrized over box counts 1-5 × highlight `None`/0/last/middle): every card has `0 <= x`, `x + w <= 448`, `0 <= y`, `y + h <= 428`; no two cards overlap.
  - `test_hero_kicker_is_its_sub`: hero box `{"label": "Pasos precisos", "sub": "la informática", "icon": "list"}` → hero `kicker == "la informática"` and the rendered hero shows the kicker above the label (class `cf-kicker`).
- [ ] **Step 2:** `pytest tests/unit/test_concept_flow_layout.py -q` → fail.
- [ ] **Step 3: Implement.** Converge geometry (448×428): top row y≈0, cards ≤ 212 wide, two cards side by side or one centered; hero ≈ 400×116 centered at y≈150; bottom row at y≈330. Connector paths are cubic curves from the top card's bottom-center to the hero's top (x offset ±40 from the hero center, as in the spike) and from the hero's bottom to each bottom card's top. Tones: `warn` = orange border `rgba(240,136,62,.6)`, orange icon tile, orange serif sub; `neutral` = `rgba(230,237,243,.38)` border, white icon tile, muted serif sub; `hero` = `.card-focus` blue glow, 38px blue label with glow, mono uppercase kicker. Dots: orange on lines leaving a warn card, white otherwise. Zigzag keeps today's geometry with these tones.
- [ ] **Step 4:** unit tests pass; `pytest tests/integration/test_html_kinds_a.py tests/integration/test_html_engine.py -q` pass; ruff clean.
- [ ] **Step 5: Commit** `feat(render): converging concept flow with toned cards`.

### Task 3: Array steps card, other kinds, sparkles, lyrics, schema and prompt

**Files:**
- Modify: `src/bscode_studio/storyboard/schema.py` (`ArrayStepsParams.title: str | None = Field(None, max_length=22)`, `tagline: str | None = Field(None, max_length=24)`; `ICONS` += `"help-circle"`, `"list"`), `src/bscode_studio/render/html/templates/icons/help-circle.svg`, `list.svg` (Lucide, same format as the others), `src/bscode_studio/render/html/kinds_b.py` (`plan_array_steps`), `templates/kinds/array_steps.html.j2`, `static/kinds/kinds_b.css`, `static/kinds/kinds_c.css`, `src/bscode_studio/render/html/document.py` + `templates/document.html.j2` (remove sparkles), `static/base.css` (remove `.sparkles`/`.sparkle`), `src/bscode_studio/render/html/lyrics_doc.py`, `templates/lyrics.html.j2`, `static/lyrics.css`, `src/bscode_studio/authoring/prompts/storyboard.md`
- Test: `tests/unit/test_schema_motion.py`, `tests/unit/test_html_document.py`, `tests/integration/test_html_kinds_b.py`, `tests/integration/test_html_kinds_c.py`, `tests/integration/test_lyrics_render.py`, `tests/unit/test_lyrics.py`

**Interfaces:**
- Produces: `ArrayStepsParams.title`, `.tagline`; `plan_array_steps` ctx gains `title`, `tagline`, `step_heading: Timed | None`; schema `ICONS` includes `help-circle` and `list`.

- [ ] **Step 1: Write the failing tests**
  - `test_array_steps_title_and_tagline_limits`: `title` of 23 chars and `tagline` of 25 chars are rejected; `None` accepted.
  - `test_array_steps_heading_renders_only_when_given`: with `title="Compara vecinos"`, `tagline="y los cambia"` the beat HTML has `.as-title` and `.as-tagline`; without them neither class appears.
  - `test_array_steps_compare_is_orange_and_pointer_green`: the rendered CSS for the compare state uses `var(--warn)` and the pointer state uses `var(--ok)` (check the kind CSS text and the class names the planner emits).
  - `test_no_sparkles`: `build_document(...)` and the lyrics document contain no `class="sparkle`.
  - `test_lyrics_subtitle_is_orange_serif`: lyrics CSS rule for the "pero la letra es" line uses `var(--serif)` italic and `var(--warn)`.
  - `test_icons_help_circle_and_list`: both names in `ICONS` and their SVG files exist.
  - `test_prompt_requires_sub_icon_and_sections`: `storyboard.md` says concept_flow items are objects with `sub` and `icon`, at most 2 boxes before and 2 after `highlight`, array_steps `title`/`tagline`, and "2-4 sections" as required.
- [ ] **Step 2:** run the touched test files → new tests fail.
- [ ] **Step 3: Implement.** Array steps inside a `.card.card-focus` with a mono kicker (optional), heading `.as-title` Inter 700 30px + `.as-tagline` orange serif 26px; compared cells: 2px `var(--warn)` ring with orange glow; swap: the left cell travels over (−24px apex), the right one under (+24px); pointer target: `var(--ok)` ring + green chip under the cell with the label. code_reveal / terminal / stat / compare / list: main card gets the blue accent border + glow; small labels mono uppercase muted; stat units orange serif italic. Lyrics: subtitle orange serif italic, code window card with blue accent border + glow, no sparkles. Prompt: rewrite the concept_flow, array_steps, title_card and sections rules as in the spec.
- [ ] **Step 4:** touched tests pass; `pytest tests/integration/test_html_engine.py tests/integration/test_lyrics_render.py -q` pass; ruff clean.
- [ ] **Step 5: Commit** `style(render): array card, toned kinds, no sparkles, lyrics and prompt to match`.

### Task 4: Panel union look

**Files:**
- Modify: `src/bscode_studio/web/templates/partials/today_list.html`, `publications.html`, `status.html`, `draft.html`, `partials/beats.html` (headings), `src/bscode_studio/web/static/app.css`
- Test: `tests/integration/test_web.py`, `tests/integration/test_panel_a11y.py`

**Interfaces:**
- Produces: heading markup `<h2 class="sec-head"><span class="sec-ico tone-{blue|orange|green|red}" aria-hidden="true"><svg…></svg></span><span class="sec-text"><span>{label}</span><small class="sec-sub">{subtitle}</small></span> {count}</h2>`; card state hook: the existing `state-*` class on the chip drives a `draft-card` accent via `:has()`, or the template adds `tone-*` on the card.

- [ ] **Step 1: Write the failing tests** (`tests/integration/test_web.py`)
  - `test_today_groups_have_icon_heading`: GET `/` with drafts in ready_for_review, awaiting_voice and failed → each group `h2` has `.sec-ico` with `aria-hidden="true"` and a non-empty `.sec-sub`.
  - `test_publications_and_status_headings_have_icons`: GET `/publications` and `/status` → every `h2` in `main` has `.sec-ico`.
  - `test_lede_is_serif_accent`: `app.css` rule for `.page-head .lede` uses `var(--serif)` italic and `var(--warn)`.
  - `test_card_accent_by_state`: `app.css` has accent rules for ready_for_review (accent), awaiting_voice (warn) and failed states on `.draft-card`.
  - Existing a11y tests (`test_panel_a11y.py`, axe) stay green.
- [ ] **Step 2:** `pytest tests/integration/test_web.py -q` → new tests fail.
- [ ] **Step 3: Implement** as in the spec and the spike mockup (`panel_mock.py` CSS): lede orange serif italic; `.sec-ico` 40×40 tile with tone border/background/glow; `.sec-sub` muted serif italic; `.draft-card` tone border + soft glow; `.meta` durations serif italic; hover blue glow. Subtitles: short Spanish phrases (e.g. "listos para tu visto bueno", "esperan tu voz", "necesitan otro intento").
- [ ] **Step 4:** `pytest tests/integration/test_web.py tests/integration/test_panel_a11y.py tests/integration/test_panel_behavior.py -q` pass; ruff clean.
- [ ] **Step 5: Commit** `style(web): panel headings, ledes and cards in the union look`.

### Final check (Claude)

- [ ] Full `pytest -m "not slow"` and ruff on `feat/union-style`.
- [ ] Render the "ordena" draft preview, a lyrics draft and a cover; review contact sheets against `spikes/2026-12-20-union`.
- [ ] Capture the 4 panel pages at 1280 and 412 px.
- [ ] Ask Edgar before re-rendering open drafts, merging to `main` or pushing.
