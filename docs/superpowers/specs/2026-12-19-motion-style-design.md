# Motion-style shorts, lyrics and panel — Design

Date: 2026-12-19 · Owner: Edgar (GitHub `benedetto597`) · Status: approved by Edgar on 2026-12-19
Parent designs: [studio design](2026-11-23-bscode-studio-design.md) (pipeline, states, timing contract), [social publishers](2026-11-30-social-publishers-design.md) (unchanged here).
Spike: [`docs/spikes/2026-12-19-html-scene/`](../../spikes/2026-12-19-html-scene/) (`scene.html` + `render.py`).

## 1. Intent

BSCode's Shorts must look like the best Spanish tech Shorts of today, so they hold attention and the channel grows; the channel exists to give Edgar visibility for remote Data Engineer / Backend jobs. The reference is the Shorts of @FaztTech (frames of 12 Shorts and one TikTok were studied on 2026-12-19). Today the studio renders with Manim: small flat boxes, lots of empty frame, tiny code, no glow, no camera life. Edgar wants:

1. Every generated Short animated in the Fazt "motion design" language, **always in BSCode brand colors**.
2. The lyrics-as-code line modernized the same way.
3. Every part of the approval panel modern, more dynamic and accessible.

What we take from Fazt is the visual *language* (listed in §4), not his identity: no Fazt logo, mascot, end card layout copy, or his per-video color themes.

## 2. Goals, non-goals, anti-goals

Goals
- G1. New scene engine that renders the storyboard as HTML/CSS animations captured frame by frame (spike-proven).
- G2. The existing beat kinds restyled, plus new kinds that cover Fazt's recurring devices (§5).
- G3. Captions restyled to Fazt-style short phrases with the keyword in the accent color (§6).
- G4. Sub-steps inside a beat land on the spoken word when the final render has word alignment (§3.4).
- G5. Lyrics video re-rendered with the same engine and visual language (§7).
- G6. Cover image restyled (§8).
- G7. Panel: same screens and flows, new visual language, live updates, motion, WCAG 2.2 AA (§9).
- G8. Old drafts (storyboards already in `studio.db`) still render without edits.

Non-goals (v1)
- WebGL / three.js 3D, AI-generated images, stock B-roll, photos of real people.
- News or quote cards that attribute words to real people (risk of fabricated quotes).
- A mascot character (possible v2; needs Edgar's design decision).
- Light theme, per-topic colors outside the brand palette.
- Changes to publishers, job states, voice pipeline or the radar contract.

Anti-goals (failure even if it works)
- Looks like a generic template or "AI slop", or like a copy of Fazt's brand.
- A 45 s final render slower than 5 min on the CPU-only laptop.
- A beat that overflows the safe area or overlaps the burned captions.
- Any panel regression in the voice → review → approve → publish flow.
- Motion that ignores `prefers-reduced-motion` in the panel.

## 3. Scene engine (HTML)

### 3.1 Approaches considered

| Approach | Trade-off | Verdict |
|---|---|---|
| **A. HTML/CSS + Playwright frame capture + ffmpeg (own engine, Python)** | Glow, blur, mixed type, UI mockups and CSS 3D are native; reuses Playwright (already used for covers) and Jinja; we own a small timeline runtime. | **Chosen.** Spike: 10 s at 1080×1920@30 in 21 s CPU (2.1 s per video second → 45 s ≈ 1.6 min). |
| B. Remotion (React/Node) | Mature timeline tooling, but adds Node + React to a Python project, LLM custom scenes would be TSX, heavier CI. | Rejected: second runtime for little gain. |
| C. Keep Manim, restyle | No new tech, but glow/blur/serif/UI mockups are weak and slow to build; cannot reach the look. | Rejected. |

ADR 0004 (Manim-only MVP) is superseded by a new ADR 0005 "HTML scene engine" written with the implementation.

### 3.2 Architecture

- `render/html/` package: `runtime.js` (seek + helpers), `base.css` (design system tokens, §4), `kinds/<kind>.html.j2` (one Jinja partial per kind), `document.py` (builds the full video document), `capture.py` (Playwright capture → ffmpeg), `worker.py` (subprocess entry, same contract as today's worker).
- One HTML document per video. Every beat is an absolutely positioned `<section class="beat">` whose CSS animation delays are offset by the beat's start time. Global layers live outside the beats: background grid, ambient particles, camera drift, section pill.
- `window.__seek(t)` pauses every animation in `document.getAnimations()` at `t`, toggles `hidden` on beats outside `[start − 0.5 s, end + 0.5 s]` (keeps the DOM cheap), and runs JS-driven effects that CSS cannot express deterministically (path-following dots, count-ups with formatting). It must be a pure function of `t`: same `t` → same pixels.
- Capture: Chromium page sized to the design space **540×960 CSS px**; `device_scale_factor` 2 for final (1080×1920@30), 1 for preview (540×960@15), 0.5 for the test preset. Frames via CDP `Page.captureScreenshot` (JPEG q≈93, `optimizeForSpeed`) piped to ffmpeg (`libx264 -crf 18 -pix_fmt yuv420p`). Exactly `sum(round(d * fps))` frames, as today.
- `render_storyboard(...)` keeps its signature and output and always uses the HTML engine. There is no runtime Manim fallback (it could not draw the new kinds anyway): the Manim code stays until the acceptance in §10 passes and is deleted, with `manim`/`manimpango` and their CI steps, before this branch merges (builder's call, see §12). `footage` storyboards keep today's copy path.
- Isolation (replaces R15 for this engine): the worker still runs in a subprocess with the scrubbed env and hard timeout; Chromium gets no network (every non-`file:` request is aborted via `page.route`), the document is written to a temp dir with only the brand fonts/logo copied in, and LLM content is inserted as escaped text (Jinja autoescape) except `custom` fragments (§5.3).

### 3.3 Timing contract

Unchanged from today: the builder of a beat receives its duration and must fill exactly its frames, leaving the final state on screen. The Python side computes each kind's sub-step schedule (reuse `render/kinds/_timing.plan_steps`) and passes it to the template as CSS custom properties (`--d0`, `--d1`… in seconds, already offset). Beat transitions: the outgoing beat exits in 0.30 s (blur + rise out) overlapping the first 0.30 s of the incoming beat; the first beat has no exit before it.

### 3.4 Word-anchored steps (final render only)

When `alignment.json` exists, each sub-step may declare an anchor label (e.g. a concept_flow box label, a list item, a stat number). If a word of that label occurs in the beat's aligned words, the step starts at that word's start time (minus 0.15 s); otherwise it keeps its planned time. Steps never reorder: an anchor earlier than the previous step's start is ignored. Previews (no voice yet) use the plan only.

## 4. Visual language (design system)

Design space 540×960 px; all sizes below are CSS px in that space.

- **Palette: brand only** (from `brand/brand.toml`): bg `#0d1117` with a deeper edge `#05070a` (vignette), fg `#e6edf3`, muted `#8b949e`, line `#30363d`, accent blue `#2f81f7` (bright tint `#58a6ff`), green `#3fb950`, orange `#f0883e`. A storyboard field `accent` (`blue` default | `green` | `orange`) picks the video's dominant glow; the other two stay as secondary accents. Red-ish states use orange (warning) — no colors outside brand.toml.
- **Typography** (all OFL, bundled in `brand/fonts/`): Inter 400/700 for headings and UI; JetBrains Mono NL for code, kicker labels and small caps (letter-spacing .16em, uppercase); an italic serif for the "accent phrase" (Noto Serif Italic, OFL; added to `brand/fonts/` and `brand.toml` as `serif`); a condensed display face for punch headlines (Anton or Bebas Neue, OFL; builder picks one and bundles it).
- **Background**: 48 px grid at 5.5 % fg opacity, slow vertical pan; radial accent glow behind the focal area; vignette. Variant `floor`: perspective grid floor (CSS 3D) for list/ranking beats.
- **Components**: section pill (number badge + mono label; see Sections below); glass card (surface `rgba(17,22,29,.94)`, 1 px border, radius 16, accent glow on focus cards); icon tile (44 px, tinted); connector curves that draw on, with glowing dots traveling along them; terminal and editor windows (traffic-light dots, title/tab, line numbers); tilted ribbon tag (−4°, accent fill, mono uppercase); chip/tag; progress bar with glow; check/cross marks; ambient sparkles (`+` shaped, slow twinkle).
- **Motion**: entrances `rise` (translateY 22 → 0, blur 10 → 0, .5–.6 s, ease-out `cubic-bezier(.2,.8,.2,1)`), `pop` (scale .82 → 1.04 → 1 with blur), `slide` from left/right; exits blur + rise out; stagger 0.12–0.2 s between siblings; continuous camera drift (scale 1 → 1.035 over the video) and explicit camera pans between groups; typing via `steps()`; count-ups.
- **Layout zones** (1080×1920 output): content in y ∈ [8 %, 58 %]; captions in y ∈ [60 %, 70 %]; bottom 28 % and right 10 % kept free for platform UI. Content is larger than in the spike (headline ≥ 36 px, body ≥ 17 px, code ≥ 15 px in the design space).
- **Sections**: a beat may carry an optional `section` label (≤ 18 chars, new optional schema field). A beat with `section` opens a new section: the pill number increments and the label changes with a pop. The first beat always opens section 01; if it has no `section`, its label is the first `emphasis` term of the `title_card` (or the first 2 words of its `on_screen_text`). Beats without `section` keep the current pill. The prompt asks for 2–4 sections per video, usually on `title_card`, `keyword` and the main idea beats. Old storyboards (no `section`) show one pill for the whole video. *(Claude's call.)*
- **End card** (cta): logo (`brand/logo.png`, from the channel icon), "BSCode" wordmark, handle `@bscodedev` pill, repo label, and a cursor that presses "Seguir" → "Siguiendo ✓". Platform-neutral on purpose: the same `final.mp4` goes to YouTube, TikTok, Instagram and Facebook, so no URL or platform-specific verb. It is BSCode's own composition. *(Claude's call.)*

## 5. Beat kinds

### 5.1 Existing kinds, restyled (params stay valid; new params are optional)

| Kind | New look | Optional new params |
|---|---|---|
| `title_card` (hook) | Section pill, short line above, giant glowing keyword (first `emphasis` term), serif italic line below, optional ribbon | `kicker`, `ribbon` (≤ 3 words) |
| `concept_flow` | 1–5 glass cards with icon tiles connected by drawn curves with traveling dots; `highlight` card glows | per box `{label, sub, icon}` (strings still accepted) |
| `code_reveal` | Editor window with tab filename, typed lines, glowing line highlight bar, optional annotation chip | `filename`, `note` |
| `array_steps` | Index-labelled cells, pointer arrows, swap arcs (no error box in v1: params and validation unchanged) | — |
| `cta` | End card (§4) | — |
| `custom` | Sanitized HTML/CSS fragment (§5.3) instead of Manim code | — |

### 5.2 New kinds

| Kind | What it shows | Params (validated, all text length-capped) |
|---|---|---|
| `keyword` | Section opener: pill + one giant glowing word + 1–3 chips that explain it | `word` (≤ 14 chars), `chips` (0–3, ≤ 24 chars) |
| `stat` | 1–3 stat cards with count-up numbers, unit, label and filling bars | `items: [{value: number, unit, label, bar: 0..1?}]` (1–3) |
| `compare` | Two columns "A vs B" with rows of ✓ / ✗ / text, winner glow | `left`, `right`, `rows: [{label, left, right}]` (1–5) |
| `list` | Numbered ranking or recap rows with tags, on the `floor` background | `title`, `items: [{label, tag?}]` (2–6) |
| `terminal` | Terminal window: typed commands, printed output lines, optional ✓ status | `lines: [{cmd? , out?}]` (≤ 10), `title` |

The storyboard prompt (`authoring/prompts/storyboard.md`) and the JSON schema add these kinds and the `accent` field, and ask for at least 3 different kinds per video and one `keyword` or `stat` beat in the middle (Fazt keeps the eye moving by changing device every beat).

### 5.3 `custom` beats

The LLM returns an HTML fragment that uses only the design-system classes and CSS animations (no JS). Before use it is sanitized with an allowlist (elements: `div span p b i em strong svg path circle rect line polyline g text`; attributes: `class style viewBox d cx cy r x y width height points fill stroke stroke-width`; `style` limited to a property allowlist; no `url()`, no `@import`, no event handlers), then test-rendered at the test preset; a fragment that fails sanitizing, rendering, or a bounding-box check against the content zone falls back to a `keyword` beat built from `on_screen_text` and is flagged in the panel. This replaces the Manim AST guard for this engine.

## 6. Captions

- Still ASS burned by ffmpeg (keeps `compose.py`), same SRT/VTT side files.
- Grouping: 1–3 words and ≤ 16 characters per event (today 22-char lines); break on punctuation first.
- Style: Inter Bold 76 px (1080 wide), white, 6 px dark outline + soft shadow, centered, baseline at ≈ 65 % height (MarginV ≈ 680). No karaoke sweep: the whole chunk appears at once with a 120 ms fade (`\fad`).
- Keyword color: a word that appears in the beat's `on_screen_text` or `emphasis` is drawn in the video's accent color.

## 7. Lyrics line

- Rendered by the HTML engine instead of Pillow; still silent, still 8–20 s, never full lyrics, same `type_schedule` sync.
- Look: grid background + accent glow; top pill `♪ ARTISTA · CANCIÓN` (mono); editor window (glass card, traffic lights, filename tab, line numbers) centered in the content zone; the line being "sung" types in with a caret and an accent glow bar; finished lines dim to 55 %; when the fragment ends, a short success chip (`✓ compiled` / `✓ 0 errors` style, per language) pops.
- Syntax colors come only from the brand palette and its tints (a tint = brand color mixed with fg): keyword accent blue, function light blue tint, string green, number orange, comment muted, operator and names fg. The current Catppuccin themes (purple, pink) go away.
- Both styles stay and no model or prompt field is added: `sql` (SQL or Python, as today) becomes a query console window, `editor` stays a JS editor. After the last line a status chip pops: `✓ query OK` for SQL, `✓ ok` for Python, `✓ 0 errors` for JS. `TAIL_SECONDS` goes from 1.2 to 1.8 s so the chip is seen (the video is silent, so a longer tail costs nothing). The hook frame (`HOOK`) is rebuilt with the same components. *(Claude's call.)*
- Re-render from the saved `lyrics_code.json` (no new LLM call) is added so existing lyrics drafts can get the new look (see §10).

## 8. Cover (`thumb.png`)

Same inputs (title + frame), new composition: grid + glow background, section pill with the topic, the frame in a glass card with accent glow border, title with the emphasis word as glowing keyword, handle pill. Still Playwright, 1080×1920.

## 9. Panel

Same routes, screens and flows (Hoy, Borrador, Publicaciones, Estado, auth pages). Changes:

Visual
- Same design tokens as §4 (shared `tokens.css` generated from `brand.toml`), subtle grid background, glass cards, section pills, glow only on the primary element of each screen.
- Draft page: a step indicator at the top (Grabar → Procesando → Revisar → Aprobar → Publicado) showing the current state; the beats list becomes a horizontal timeline (segments proportional to duration, low-confidence segments marked with an icon and text, not color alone) above the existing nudge controls; a sticky bottom action bar for the state's primary action.
- Today: draft cards with cover thumbnail, state chip and next action; staggered entrance.

Dynamic
- Live state: the Today list, a draft's header and the Status checks refresh by HTMX polling (`every 5s`) only while something is processing; polling stops otherwise. Job progress keeps its 2 s poll.
- Motion: View Transitions for page navigations and HTMX swaps (`transition:true`), skeleton placeholders while partials load, animated progress, toast slide-in. Every animation is disabled under `prefers-reduced-motion: reduce`.
- Destructive confirmations move from `hx-confirm` (native `confirm`) to an accessible `<dialog>`.

Accessible (WCAG 2.2 AA)
- Contrast ≥ 4.5:1 for text, ≥ 3:1 for UI parts and focus rings; visible focus everywhere; skip link; landmarks and one `h1` per page.
- Tabs with `role=tablist`, arrow-key navigation and `aria-controls`; status changes announced in an `aria-live="polite"` region; errors linked with `aria-describedby` + `aria-invalid`.
- Targets ≥ 44×44 px; state never conveyed by color alone; teleprompter font-size control (S/M/L, remembered locally).
- The review video player gets the generated `.vtt` captions as a `<track>`.
- An automated axe-core check (Playwright) runs on every panel page in the test suite with fixture data; zero serious/critical violations is the bar.

## 10. Testing and acceptance

- Unit: timing schedule and anchors (§3.3–3.4), schema for new kinds and `accent`, sanitizer (§5.3), caption grouping/colors (§6), document builder output (beats, offsets).
- Render smoke (marker `render`): the fake storyboard renders at the test preset with the exact frame count; one test per kind renders its last frame and asserts no element box leaves the content zone.
- Visual review: contact sheet of each kind at final size reviewed by Edgar before merge.
- Performance: the fake 45 s storyboard final render ≤ 3 min on the laptop (budget 5 min hard).
- Panel: existing route tests pass; axe check passes; manual pass on the S23 over Tailscale.
- Acceptance: one real Short (voice + final render + cover) and one lyrics video produced end to end and approved by Edgar.

## 10b. Existing drafts (decided by Edgar 2026-12-19: re-render all)

On 2026-12-19 `studio.db` holds 15 drafts in `awaiting_voice` (Manim previews), 11 educational drafts in `ready_for_review` (Manim finals), 6 lyrics drafts in `ready_for_review` and 1 approved. Proposed: a CLI command `bscode-studio draft rerender` (one id or `--all-open`) that re-renders previews and finals with the new engine using the saved storyboard, voice and alignment (and saved `lyrics_code.json` for lyrics), without new LLM calls or re-recording. Approved/published drafts are never touched. Edgar approved re-rendering every open draft (2026-12-19); the run happens after the acceptance in §10.

## 11. Delivery

- Branch `feat/motion-style`; implementation delegated to Gemini (gemini-worker) task by task with Claude writing specs/acceptance and reviewing each diff; order: engine core → kinds → captions → prompt/schema → lyrics → cover → panel → ADR/README.
- Free tools only: Playwright, Jinja, ffmpeg (already used), OFL fonts, axe-core (MPL-2.0, dev only).

## 12. Left to the builder

Exact keyframes, easing values and timings within §4's ranges; when exactly the Manim code is deleted inside the branch (§3.2); the display font choice (Anton vs Bebas Neue); icon set (inline SVG, MIT/ISC like Lucide); module/file names inside `render/html/`; how kind templates share partials; poll intervals within 3–10 s; the axe integration library.
