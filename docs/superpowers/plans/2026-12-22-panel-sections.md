# Panel sections implementation plan

**Goal:** the design in `docs/superpowers/specs/2026-12-22-panel-sections-design.md`.
**How:** Gemini implements, Claude writes the acceptance tests and reviews. Each task is a branch on top
of the previous one; `main` is merged once, with Edgar's OK.

- [ ] **T1 Logic:** `pipeline/platforms.py`, `pipeline/board.py`, late approval, `approve_many`.
      Tests: `tests/unit/test_board.py`, `tests/integration/test_platforms.py`.
- [ ] **T2 Screens:** nav, Crear, Hoy, Publicaciones per video, network switches in Estado.
      Tests: `tests/integration/test_panel_sections.py`.
- [ ] **T3 Draft by steps:** `?paso=`, Publicar screen, `POST /drafts/{id}/publish`.
      Tests: `tests/integration/test_draft_steps.py`.
- [ ] **T4 Check with a copy of the real data** at 320, 390, 768 and 1280 px; polish; full suite.
- [ ] **T5 Roll-out (needs Edgar's OK):** merge to `main`, pause TikTok, restart the panel.

## Review focus

1. Pausing never rejects, republishes or unschedules anything.
2. A double tap on "Programar" creates one publication per network.
3. A bad time in one network queues nothing and keeps what was typed.
4. An open "Ver más" or a half-filled form survives polling.
5. A network paused while a page is open is refused with a clear message.
