# Maqueta 3D y catálogo ampliado: plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan
> task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Claude draws AI drafts as one continuous branded 3D world, and the normal flow gets a much
larger catalogue of drawings, actions and scenes.

**Architecture:** `world/` holds validated data (schema, kit) and knows nothing about drafts. A static
three.js runtime draws it inside the existing scene document, driven by `window.__seek(t)`. The AI
draft pipeline asks the author for the world, reviews stills and stores them as ordinary visuals.

**Tech Stack:** Python 3.13, Pydantic v2, Jinja2, Playwright Chromium, three.js 0.187 (MIT, vendored).

**Spec:** `docs/superpowers/specs/2026-12-31-maqueta-3d-y-catalogo-design.md`

## Global Constraints

- Colours only through tones: `white blue tint slate deep green warn metal`. No hex outside the brand.
- `warn` means wrong or slow; `green` means it works; blue dominates.
- No network while rendering; no model-written code is ever executed.
- Any failure of the world leaves the draft with its usual scenes.
- Saved storyboards keep validating and rendering the same.
- Panel texts in Spanish; code and prompts in English. Ruff, line length 100.
- Nothing of the private reference study (figures, links, channel names) enters this repository.

## Review Focus

- A `word` that the narration does not contain: the action still happens, at its place in order.
- A beat without a shot, or a shot for a beat that no longer exists: the beat keeps its own scene.
- A machine without a usable GPU: fewer samples, same video, no timeout.
- Two things at the same spot, or a `look` at a hidden thing: the camera still frames something.
- A very short beat (under 1.5 s) with several actions: all end before the beat does.

---

### Task 1: World schema and kit format
**Files:** create `src/bscode_studio/world/{__init__,schema,kit}.py`, `world/models/*.json`;
test `tests/unit/test_world_schema.py`, `tests/unit/test_world_kit.py`.
**Produces:** `World`, `Thing`, `Shot`, `Action`, `Part`; `world_json_schema()`; `kit_names()`,
`load_kit() -> dict[str, Model]`; `check_world(world, sb) -> list[str]`.
- [ ] Tests: unknown model, tone, id or action rejected with a readable message; limits (≤14 things,
  ≤6 actions per shot, ≤24 own parts); every kit file validates and stays inside a 4-unit box.
- [ ] Implement; run; commit.

### Task 2: Runtime
**Files:** create `render/html/static/world/{three.js,world.js,LICENSE-three.txt}`,
`world/timeline.py`; test `tests/unit/test_world_timeline.py`, `tests/integration/test_world_render.py`.
**Produces:** `plan_world(world, sb, starts, durations, words) -> dict` (absolute times);
JS `window.__world.seek(t)`.
- [ ] Tests: words place actions, missing words keep order, actions end inside the beat; a still is
  not black, repeats byte by byte, keeps what is looked at inside the safe area, and blue dominates.
- [ ] Implement; look at stills of every model; commit.

### Task 3: World inside the video
**Files:** modify `render/html/{document,capture,worker}.py`, `render/engine.py`,
`templates/document.html.j2`; create `templates/kinds/world.html.j2`, `static/world.css`.
- [ ] Tests: a document without a world is byte-identical to before; readable kinds go over the dimmed
  world; without GPU the samples drop; a broken world file renders the usual scenes.

### Task 4: Claude writes and reviews the world
**Files:** create `authoring/prompts/{world,world_review}.md`, `world/store.py`,
`pipeline/world.py`; modify `authoring/{base,claude_code,gemini,chain}.py`, `visuals/spec.py`,
`pipeline/{visuals,visual_edits}.py`, `cli.py`, panel templates and `web/ai_scenes.py`.
**Produces:** `Engine.claude`; `author.write_world(sb, error, previous, wish)`,
`author.review_world(sb, world, sheet)`.
- [ ] Tests: prompt goes through stdin; one repair, one review; failure falls to the other engines, then
  to the usual scenes; redo, remove and replace of one scene.

### Task 5: Better pictures and clips
**Files:** modify `visuals/{brief,compose,make,store}.py`, `authoring/prompts/visuals.md`; create
`visuals/review.py`, `authoring/prompts/visual_review.md`.
- [ ] Tests: generic subjects rejected, no repeated subject, per-engine wording, brand fit on every clip
  frame, one retry after a bad review, still picture when the clip is bad.

### Task 6: Catalogue
**Files:** `templates/art/*.svg.j2`, `storyboard/{art,drawn,schema}.py`, `render/html/kinds_d.py`,
`static/kinds/{art,kinds_d}.css`, `authoring/prompts/storyboard.md`, `authoring/rhythm.py`.
- [ ] Tests: names match files, no colours, every action and new kind renders inside its zone, recent
  pieces reach the prompt, prompt sent through stdin.

### Task 7: Idea patterns
**Files:** create `authoring/patterns.py`; modify the idea prompts and selection.
- [ ] Tests: the list is closed, consecutive drafts do not repeat the pattern.

### Task 8: Whole check
- [ ] Real AI draft on a copy of the data; watch it; full suite; README and CHECKPOINT.
