# Panel sections, optional networks and step screens

Approved by Edgar on 2026-12-22 (sketch and text in chat: "Constrúyelo").

## Why

- The forms for terminal art and lyrics sit at the very bottom of Hoy (7,468 px down on a phone).
- "Por revisar" showed 17 drafts and none was waiting for a review: 15 only lacked TikTok, one lacked
  Facebook and TikTok, one waited for a manual post. A video leaves that state only when every enabled
  network has a decision, and Edgar does not want to publish on TikTok yet.
- The stepper shows five steps, but approving and scheduling happen at the bottom of the same page.

## Goals

1. **Crear**, a tab of its own, for terminal art, lyrics and Short ideas.
2. **Hoy** classified by what is left to do, with a filter by kind.
3. **Optional networks**: pause a network for the whole studio, or leave it out of one video.
4. **Steps that are screens**: Grabar/Crear → Revisar → Publicar.
5. **Publish in one go**: tick networks, set times, one button.
6. **Publicaciones** with one card per video.

Non-goals: new visual style (keep tokens, fonts, cards and icon tiles), changes to rendering, authoring
or the publishers, new dependencies, database migrations. Nothing is published without Edgar's tap.

## Approaches considered

- *More labels on the same pages*: cheap, but the forms stay buried and the steps keep lying.
- *A kanban board*: clear on a desktop, poor on a phone, which is where the panel is used.
- **Chosen:** a pure classification function shared by every screen, plus server-rendered step screens
  (`?paso=`). One source of truth, the back button works, nothing new to install.

## Rules

### Active and paused networks (`pipeline/platforms.py`)

- *Enabled* = has a publisher (`svc.publishers`). *Paused* = listed in
  `<data_dir>/paused_platforms.json` (a JSON list of names, replaced atomically). *Active* = enabled − paused.
- A missing, unreadable or malformed file means nothing is paused (logged, never a crash).
- Pausing the last active network is refused.
- Pausing only affects undecided networks. What was already scheduled there goes on.
- Pausing re-resolves the `ready_for_review` drafts that already have a non-rejected publication, so
  videos that were only waiting for that network become `approved`. It never rejects a draft.
- Resuming changes no draft. Those videos show up as "missing" by themselves.

### Resolution and late additions (`pipeline/approval.py`)

- A draft is resolved over the active networks plus any network that already has a publication.
- `approve` and `reject_platform` also work on an `approved` draft, for a network without a decision or
  with a `rejected` one that never uploaded. The draft stays `approved`.
- `approve` refuses a paused network.
- `approve_many` runs several approvals in order. A failure in one does not stop the others; the first
  error is raised at the end.

### Classification (`pipeline/board.py`, pure)

`place(state, pubs, active, paused) -> Placement | None`; the first rule that matches wins:

| Bucket | When | Section in Hoy |
|---|---|---|
| none | rejected; or approved with every publication rejected | not shown |
| `processing` | authoring, processing_voice | En proceso |
| `voice` | awaiting_voice | Por grabar |
| `failed` | draft failed, or any publication failed | Con error |
| `review` | ready_for_review and no non-rejected publication | Por revisar |
| `manual` | any publication `manual` | Publicar a mano |
| `missing` | an active network has no publication row | Les falta una red |
| `scheduled` | any pending, scheduled or publishing | Programados |
| `done` | everything else | only in Publicaciones |

`Placement.missing` = active networks without a row; `Placement.waiting` = paused networks without a
row; both in `Platform` order.

### Screens

- **Nav:** Hoy, Crear, Publicaciones, Estado.
- **Hoy:** section order as in the table, starting with Por revisar and ending with Con error. Each card
  shows its kind (Short, Lyrics, Arte), one status label from the placement and the networks' state.
  Les falta una red has a subheading per combination ("Falta Facebook"). Groups show four cards; the
  rest are behind "Ver N más". Filter Todos / Shorts / Lyrics / Arte (`?tipo=`). One line per paused
  network: "TikTok en pausa · 17 videos sin TikTok", linking to `/publications?falta=tiktok`. Both use
  one rule, so the number and the list agree: videos with at least one non-rejected publication and no
  decision about that network.
- **Crear:** `/create` with three cards and the latest lyrics and art drafts; `/create/art`,
  `/create/lyrics`, `/create/idea` with one form each. Errors keep what was typed.
- **Publicaciones:** one card per video with all its networks; filter by missing network (`?falta=`).
- **Estado:** first card "Redes" with a switch per network.
- **Draft:** `?paso=grabar|crear|revisar|publicar`; without it, the step that fits the placement.
  A step that is not available yet is shown but is not a link.
- **Publicar:** a row per network. Undecided and active: ticked, with date and "Editar texto". Unticked
  stays undecided and goes to Les falta una red. "No publicar aquí" leaves it out of this video. Paused:
  says so and offers "Activar". Decided: its status and actions. One button: "Programar en N redes".
- Each network says what will really happen: YouTube uploads now and goes live at the chosen time;
  Instagram and Facebook go out at the chosen time; TikTok's inbox gets it at the chosen time; manual
  leaves a package.

## Left to the builder

Markup and CSS details, within the current design system and the existing accessibility tests
(44 px targets, 320 px reflow, visible focus, no serious axe findings).
