# Drawn Scenes Implementation Plan

**Goal:** new drafts show drawn objects that move with the voice, with or without AI pictures.

**Architecture:** new optional kinds in the storyboard schema; one plan function and one template per
kind; pieces are Jinja partials under `templates/art/`. Old storyboards keep validating and rendering.

**Spec:** `docs/superpowers/specs/2026-12-26-escenas-dibujadas-design.md`

Gemini had no weekly quota until 19:02, so Claude wrote the engine and the drawings.

## Tasks

- [ ] 1. Pieces: `storyboard/art.py` (names, which ones fill), `templates/art/*.svg.j2`,
  `static/kinds/art.css`. Test: names and files match; every piece renders only allowed colours.
- [ ] 2. Schema: `SceneParams`, `ChartParams`, `TimelineParams`, `VersusParams`, `art` in `title_card`,
  `keyword` and `stat`. Test: references, limits and messages.
- [ ] 3. Engine: `render/html/stage.py` (geometry of `scene`, pure), `render/html/kinds_d.py` (plans),
  four templates, `static/kinds/kinds_d.css`. Test: zone, legibility, longest texts, same frame twice.
- [ ] 4. Author: prompt, `authoring/rhythm.py`, one retry in the chain, learning labels.
- [ ] 5. Captions with the current word highlighted.
- [ ] 6. AI pictures as pieces: framed in `keyword` and `stat`, `hero` in `scene`.
- [ ] 7. Real drafts on a copy of the data, full suite, checkpoint and README.

## Review Focus

- A piece used by a step before being shown: it appears then.
- `send` between pieces that are not neighbours: the path must not cross a label.
- Three rows with title and two tags: still legible.
- Labels at their longest with wide letters.
- A beat shorter than its steps: everything visible on the last frame.
