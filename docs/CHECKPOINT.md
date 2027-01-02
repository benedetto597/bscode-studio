# Checkpoint — bscode-studio MVP

## Art: move the strokes (branch `feat/arte-mover-trazos`, 2027-01-02)

- Design and plan: private docs repo, `2027-01-02-arte-mover-trazos(-design).md`. Approved by the owner.
- A button in a reel with photos. Claude marks the pieces (`art/life.py`, `art/life_ask.py`), the studio moves them
  (`art/motion.py`, NumPy and Pillow only) and Claude compares three frames with the photo.
- No migration: `art_posts.edit["life"]`, one entry per photo, kept when he asks for another version.
- Also fixed: the paper added around a grainy photo had thin lines (`framing.extend`).
- **Rehearsed** with copies of his works and the real Claude in a temporary studio: about 16,000 tokens in and 3,000
  out per photo, 35 s of questions, two minutes in all with four reels at once; also one reel with three photos.
- **Next**: his opinion on those reels; then `main`, GitHub and the panel, each with his yes.
- Not done: turning in 3D, moving clips, and doing it by itself in the proposals.

## A restart of the panel waits for its jobs (merged to `main`, 2027-01-01)

- `GET /busy` says what the panel is working on; `restart-panel.ps1` and `update-stable.ps1 -Restart` wait
  up to 15 minutes for it before they stop anything or change the code. `-Force` does not wait.

## Art: a camera over photos (merged to `main`, 2027-01-01)

- Design and plan: private docs repo, `2027-01-01-arte-foto-con-camara(-design).md`. Approved by the owner.
- A reel may be made only of photos. `art/framing.py` says where the camera looks, `art/prepare.py` films
  it frame by frame, `art/cuts.py` asks Claude for the views and always ends on the whole work.
- No migration: the framing of each cut lives in `art_posts.edit`.
- Also fixed: photos inside an edit came out with a slight colour shift (bt601 numbers labelled bt709).
- **Rehearsed** (2027-01-01) with painted pictures and the real Claude in a temporary studio: a 14 s reel takes
  53 s in all; a proposal for two photos, 17 s.
- Claude gets the art questions without the personal notes of this computer (`ClaudeCodeAuthor.answer`):
  they reached a hashtag in the rehearsal. The calls for Shorts still carry them.
- **Rehearsed with copies of his drawings** (photos of 720 to 1186 px, as a chat leaves them): the closest window
  went from 720 to 540 px, and views that look the same are joined (`framing.looks_the_same`).
- **He saw those reels** and asked for three changes, for every photo: no table, a full screen and more movement.
  Claude now marks the work and its clean paper in each photo (`framing.Scene`), the camera stays there, and the
  edge of the paper goes on where it ends (`framing.extend`). Closest window 400 px, shorter views.
- **Merged and put in the panel on 2027-01-01** with his yes, after he saw the second version of the reels.
- **Next**: his first real post from the section, then the short AI video test with one of his works.
  Seen but not done: a tilted sheet still shows a little of the table in a corner.
- **Without Claude** (in `main` since 2027-01-02): `art/paper.py` finds the sheet and the work by itself, so the table stays
  out when Claude does not answer or does not mark a photo. Checked on copies of his six photos: the work is always
  complete; on a notebook over a dark table, a strip of it is left at the sides. A work that fills the photo is never
  cropped: `_is_sheet` wants little color, straight sides and a table that goes around it.

## Art: a short batch page (merged to `main`, 2027-01-01)

- Design: private docs repo, `2027-01-01-arte-lote-corto-design.md`. It comes from his first batch on the
  phone: three and a half screens long, empty texts from the buttons, no way to delete it, old styles.
- **Done**: `art/batches.py` (delete), `art/write.py` and migration `0008` (a text for every post),
  `static_url` and `no-cache` (a phone never keeps old styles), the batch page with one question,
  cards that refresh by themselves and the song in the card.
- **Rehearsed** on a copy of the real database and batch with the real Claude.
- **Next**: his opinion on the page and on his first two edits; then the photo with a camera move.

## Art: proposals per batch and edited reels (merged to `main`, 2027-01-01)

- Spec and plan: private docs repo, `2027-01-01-arte-propuestas-y-edit(-design).md` (11 tasks).
- **Done, reviewed and in the branch**: 1 table and `edit` format, 2 `art/beats.py`, 3 `join_takes`,
  4 `art/look.py` and `art/ask.py`, 5 `art/cuts.py`, 6 `art/edit.py` (versions and final file),
  7 edit screen (`partials/art_cuts.html`), 8 `art/propose.py` and `art/texts.py`, 9 `art/plans.py`.
- 10 batch screen (`web/art_proposals_view.py`, `partials/art_proposals.html`, `art_posts.html`).
- **Rehearsed** (2027-01-01) on a copy of `studio.db` with a pretend Meta and the real Claude: 5 videos
  and 3 photos of two works painted by code. Migration `0006` to `0007`; the proposal kept each work
  apart and left out the repeated photo; the edit told the process in order with every cut on a beat;
  each post went out once per network and no Shorts table changed.
- **Merged to `main` and put in the panel on 2027-01-01**, with the owner's yes, so that he can upload
  his clips from the phone.
- **Next**: he watches and hears his first two edits with his own songs. If the cuts do not feel right,
  tune `CLEAR` in `art/beats.py` and the prompt `art_edit.md`. Then the photo with a camera move.
- How: Claude writes the tests in the branch first, Gemini implements, Claude reviews and merges
  into this branch. `main`, push, `.env` and the panel need the owner's yes.

Updated: 2026-12-31 · Branch: `main` (public, CI green) · Plan: `docs/superpowers/plans/2026-11-24-bscode-studio-mvp.md` · Spec: `docs/superpowers/specs/2026-11-23-bscode-studio-design.md`

Execution mode: subagent-driven. The controller ledger lives at `.superpowers/sdd/2026-11-24-bscode-studio-mvp/progress.md` (git-ignored). It holds rulings R1–R16, deferred minor findings and per-task status. Task briefs and reports are in the same folder; `global-constraints.md` there is what subagents read.

## Art section (merged to `main`, in the panel, 2026-12-31)

A section of the studio for art accounts: upload a batch of photos and videos, build posts, approve them, and they go out by themselves on Instagram and Facebook. Spec and plan live in the private docs repo (`2026-12-31-seccion-arte-*`). Work happens in the worktree `bscode-studio-arte`; `main` and the running panel are untouched.

- **Done, with its tests passing**: accounts and permission (`art/accounts.py`), tables (migration `0006`) and rhythm (`calendar.py`), intake (`intake.py`), copies (`prepare.py`, `build.py`), posts, music for reels and approval (`posts.py`), Instagram and Facebook (`instagram.py`, `facebook.py`, `meta.py`), the runner and its thread in `serve` (`runner.py`).
- **Screens, done**: account, batch and post pages (`web/routes/art.py`, `web/art_view.py`, `templates/art_*.html`, `static/art.js`), written by Claude because Gemini had no quota; checked with captures at 360 px.
- **Calendar, done**: what is programmed, published and failed with "Reintentar", the rhythm of each account, the line in Hoy, `doctor`, and the copies that leave after 30 days. How it all works: `docs/arte.md`.
- **Rehearsed** on a copy of `studio.db` with a pretend Meta (2026-12-31): 5 videos and 3 photos (HEIC and PNG included) became 4 posts, a reel with its own song among them; all 8 publications went out once, each on its day, and the tables of the Shorts did not change.
- **Exact next step**: Edgar authorizes the account in Estado and approves a first real photo and a first real reel. After that, the automatic proposals.
- **Only with Edgar's yes**: the first real post.
- **Learned on the way**: Windows refuses to replace a folder while the phone plays its video, so copies are written file by file with `put_in_place`; an edit always rewrites the state, because a job can start preparing the post while the edit checks the song.

## A style per engine in "Borrador con IA" (merged to `main`, 2026-12-31)

Spec `docs/superpowers/specs/2026-12-31-estilos-por-motor-design.md`. Claude wrote the contract, Automático, Mixto and the 2D engine; Gemini did the panel, the learning, the picture and clip styles and the 2D plumbing (T-0283, T-0284, T-0285, T-0290).

- **Styles** (`visuals/styles.py`): Claude `maqueta_3d`, `ilustracion_2d`, `mixto`; Gemini `objeto_3d`, `plana`, `isometrico`, `papel`; Hugging Face `camara`, `accion`, `ambiente`; `auto` in each, ticked by default.
- **Where it is kept**: the `ai_visuals` event holds what was asked and what Automático became (`pipeline/choice.py`); `visual_style` holds what the finished video shows. Older drafts read as 3D diorama, 3D object and object in action. No migration.
- **Automático**: Claude answers one short call after the script (`visuals/direct.py`); the picture styles are chosen in the call that describes the pictures. The code first removes the looks of the last videos, and passes on what was learned (`pipeline/style_hints.py`).
- **2D illustration**: one flat mural as JSON (`flat/schema.py`, `flat/kit.py`), drawn on a canvas by `static/flat/flat.js`; the same photographer and review as the 3D world (`world/canvas.py` describes both canvases).
- **Mixto**: opens and closes in 3D, at least one scene is not. Scenes whose canvas fails use the catalogue. "Cambiar" lets him pick 3D, 2D or catalogue for one scene.
- **Changing the style of a draft** (`pipeline/restyle.py`): redraws only the scenes; script, texts and voice stay, and a failure leaves the video as it was.
- **Cost**: the `ai_cost` event of every draft (time, Claude calls and tokens, pictures, clips), shown under its scenes.
- **Clips** (2027-01-01): the video engine gets only a square around the subject (`subject_square`) and its frames go back to their place (`put_back`). With the whole vertical frame it filled the empty part with invented things or moved the object down. `camara` never asks for a clip: the engine ignored that order four times out of four, so the studio moves the camera and no quota is spent. `ambiente` asks for one and, if it is not good, the studio sways the picture (`bdSway`). `accion` keeps a good or weak clip and otherwise stays still. Claude looks at five moments, close up.
- **Checked with real drafts** on a copy of the databases (2026-12-31): the seven looks of Claude and Gemini, Automático of Claude and a change of style. 4 to 8.5 minutes each; 103 to 132 thousand tokens with Claude, 44 to 87 thousand plus one picture with Gemini. The pages of the saved drafts are the same as in `main`, except four long titles that used to be cut and now take two lines.
- **Checked with real clips** (2027-01-01, eight clips, until the free quota of the day ran out): a solid 3D box opened its lid well but slid down the frame (whole picture), and closed it cleanly and in place once the engine got only the square; that second clip had been asked for as `camara` and went through the new code as `accion`. In an isometric scene `accion` deformed a small flag and was rejected, so Automático is told to use it only with `objeto_3d`. `camara` failed every time and `ambiente` was never good (ghost copies, pages that came and went). A real Automático draft with Gemini and Hugging Face chose isometric and action, lost its three clips (one rejected, two without quota) and came out with still pictures.

Next step: with new quota, one `accion` clip with `objeto_3d` asked for by the new code from start to end.

## 3D dioramas by Claude and a larger catalogue (merged to `main`, 2026-12-31)

Spec `docs/superpowers/specs/2026-12-31-maqueta-3d-y-catalogo-design.md`. Gemini drew the 2D pieces and most of the 3D models (reviewed on contact sheets); Claude wrote the engine, the prompts, the actions and the reviews.

- **Claude is an engine of "Borrador con IA"**, the first one and ticked. The whole Short is one 3D world. Claude answers JSON (`world/schema.py`), never code; `static/world/world.js` draws it with the bundled three.js. Colors only exist as tones of the brand.
- **It looks at its own work**: `world/stills.py` takes two frames per scene and measures what is covered or tiny; Claude corrects the world once, and the correction is kept only if it measures no worse. If Claude fails, the ticked picture engines draw.
- **Changing a scene**: "Otra imagen" takes a request in his words and rewrites the world for that scene.
- **Kit**: 120 models in `world/models/*.json`. `python scripts/kit_sheet.py` draws them all on a sheet. To add one: an entry in a JSON file; the tests check its size, its floor and its tones.
- **Pictures**: the brief asks for one object that means the idea, refuses clichés and repeated objects; each engine gets its own wording; Claude reviews the picture and has a weak one drawn once more; clips keep the palette with one fixed adjustment, so they do not flicker.
- **Catalogue of the usual flow**: 206 drawings by theme (`GROUPS` in `storyboard/art.py`), 8 new actions (`render/html/acts.py`) and 4 new kinds (`anatomy`, `cycle`, `layers`, `zoom`: `storyboard/explain.py`, `kinds_e.py`).
- **Ways of telling**: 11 patterns (`storyboard/patterns.py`). The author picks one, Edgar can fix it in "Cómo contarla", the last 8 scripts tell which drawings and patterns to rest (`learning/variety.py`), and the learning measures them as "Formato".
- **Saved drafts look the same**: 90 frames of 45 saved scenes against `main`; 68 are identical and the rest differ in at most 2.7% of the pixels (speech bubbles under a title sit 10 px lower).
- **Times on this laptop**: world and correction, about two minutes after the script; final 1080x1920 render of a whole 3D Short, about five and a half minutes (the 2D one takes two).

No database migration.

## Drawn scenes (merged to `main`, 2026-12-26)

Spec `docs/superpowers/specs/2026-12-26-escenas-dibujadas-design.md`, plan `docs/superpowers/plans/2026-12-26-escenas-dibujadas.md`. Gemini had no quota until 19:02, so Claude wrote it.

- **What it does**: 54 drawn pieces (`templates/art/`, names in `storyboard/art.py`) and four kinds: `scene`, `chart`, `timeline`, `versus` (`storyboard/drawn.py`, `render/html/kinds_d.py`, geometry in `stage.py`). `title_card`, `keyword` and `stat` accept an optional `art`.
- **The author**: new rules in `prompts/storyboard.md`; `authoring/rhythm.py` sends a dull storyboard back once and uses it anyway if the retry fails. The longest retry takes 25,752 of the 29,000 characters allowed in the command line.
- **Captions**: up to five words or 22 characters, the current word in the accent.
- **AI pictures**: full frame only on `title_card`; framed in `keyword` and `stat`; in `scene` they replace the drawing of the `hero`. `AI_NOTE` in `pipeline/visuals.py` tells the author so.
- **Checked**: the 46 saved drafts with a storyboard build the same page as before (styles aside). Three real scripts from Claude used the new kinds without being asked twice for taste; final render time per second of video did not change.
- **Always the brand blue**: `sb.accent` no longer colors a video (four scripts in a row asked for orange). Orange is only for what goes wrong or is slow, green for what works. The field stays so that saved drafts load.
- **A scene never opens empty**: its first step does not wait for its word (two seconds of bare background in a real script before this).
- **With new AI pictures** (2026-12-26, a copy of the databases, engine Gemini): script and three pictures in 373 s, all in the palette. A picture inside a `scene` now comes as close as its subject allows (`piece_zoom`): a balance had lost both pans.
- **To add a piece**: one file in `templates/art/`, its name in `PIECES` and in the prompt; the tests compare the three.

Next step: nothing pending here. The drafts saved before were not regenerated. No database migration.

## Draft with AI scenes (merged to `main`, 2026-12-26)

Spec `docs/superpowers/specs/2026-12-26-borrador-con-ia-design.md`, plan `docs/superpowers/plans/2026-12-26-borrador-con-ia.md`. Gemini implemented the engines (T-0240) and the panel (T-0244); Claude wrote the acceptance tests, the renderer layer, the draft pipeline and the reviews.

- **What it does**: Crear, "Borrador con IA": a saved idea plus Gemini, Hugging Face or both gives a draft that waits for the voice. Up to three scenes (`title_card`, `keyword`, `stat`) carry a picture or clip behind the text. In the draft: "Otra imagen", "Subir la mía", "Quitar". In Estado: Google AI Pro or AI Plus.
- **Marks**: the event `ai_visuals` says which engines a draft uses; regenerate and duplicate keep it. Pictures live in `media/<draft>/visuals/` and `visuals.json`. No database migration.
- **The studio does not trust the engine**: `visuals/compose.py` sets the palette and moves the subject above the text. In the first real draft FLUX drew yellow spheres right under the title.
- **Quota, seen on 2026-12-26**: Hugging Face without an account stopped after a handful of calls ("ZeroGPU runs limit", which its page does not document), so in practice clips need a free account and its read token in `HF_TOKEN`. With one, a picture and its clip took 47 s; how many fit in a day is not measured. One Gemini picture costs about 3 % of the weekly quota; its picture server answered 503 once, so there is one retry.
- **Reload and recording**: a finished job reloads the page; now it waits while a take is being recorded or has not been sent.
- **A video that is open can be replaced**: Windows refused to rename a new render over a video that a browser was still loading, and the render was lost. `files.put_in_place` writes over it instead.
- **Tried on a copy of the data** (real engines, panel at phone size): button, script, one FLUX picture, "Otra imagen" with Gemini, an uploaded picture, an uploaded clip, a synthetic voice and the final 1080x1920 video. Later, with the free account: a picture and a clip made by Hugging Face in a scene that had none.
- **Higgsfield**: listed but off. Its API and MCP need a paid plan.

## Audit of 2026-12-24 (merged to `main`, 2026-12-24)

Everything the audit found in this repo, on top of `cd64fcc`. Gemini implemented T-0191, T-0192, T-0193, T-0194 and T-0198; Claude wrote the rest, the acceptance tests and the reviews.

- **Backup** (`backup/`, task «BSCode Studio Backup», 03:30): databases through SQLite's backup API, hard links for what did not change, 7 days / 4 weeks / 6 months, `doctor` warns after 3 days. First real copy restored in full and compared with the live data: 8166 files, both databases with the same rows. Second copy, started by the task: 1.7 MB new in 4 minutes. Since 2026-12-25 there is a phrase, so the secrets and `.env` travel encrypted in every copy.
- **Stable copy** (`scripts/update-stable.ps1`): `bscode-studio-estable`, a detached worktree with its own venv. The three scheduled tasks run it, with the development folder as working directory because the `.env` is there. **A merge to `main` changes nothing in the running studio until `scripts\update-stable.ps1 -Ref main -Restart`.** With new dependencies it stops the panel first, because Windows does not let pip replace a running program (2026-12-26).
- **Panel PIN and CSP** (T-0191): optional, `bscode-studio pin set`. Without one nothing changes, except a notice in Estado. The policy allows no inline scripts and no `eval`; `test_panel_csp_browser.py` opens every page and expects no violation.
- **Metrics** (T-0192): YouTube has its row, a failed or partial reading stays visible until the next good one, and Hoy and Estado warn 14 days before the 90 days of Meta run out. Before this there was no warning at all, because page tokens carry no expiry date.
- **R7**: a rejection that arrives late no longer marks a freshly reconnected Meta or TikTok token as revoked (compare by token digest).
- **Memory**: numpy reserved about 30 MB per CPU thread; with one OpenBLAS thread a test panel reserves 112 MB instead of 336, and the real one 152 instead of 373.
- **Log**: a browser that closes the connection (`ConnectionResetError 10054`) no longer writes a traceback.
- **Large files**: `drafts.py` 1104 to 285 lines, `approval.py` 896 to 365, `collect.py` 884 to 76. Move only: a script compared every definition with the old file.

- **Panel priority** (2026-12-25): the panel task runs at normal priority; it took 7 minutes to start on a busy PC, 48 seconds after the change.
- **Storyboard retry** (T-0221, 2026-12-25): an author whose storyboard breaks a rule gets its own answer back to correct, with a third attempt only in that case. Before, it only saw the error and wrote a new one from scratch, so it could break another limit. Every failed attempt is logged.

Next step: nothing pending here. The phrase and the PIN are set. No database migration.

## Better ideas for the nightly batch (merged to `main`, 2026-12-24)

Goes with the branch `feat/temas-con-varios-canales` of `bscode-trend-radar`. Gemini had no quota, so Claude wrote both. Tests first.

- Order: Edgar's ideas first, oldest first, never treated as repeats of a recent draft; then radar ideas with a known theme by score; themeless ones last, also when the batch explores. `MANUAL_IDEA_BOOST` is gone (an old `.env` that still has it keeps working).
- One subject per night: ideas that share a source video or nearly the same keywords (`same_subject` in `ideas/select.py`).
- Regenerating a failed draft marks its idea `selected` again. Before, it stayed `new`: that is why «estructuras de datos» looked stuck although its draft has been waiting for a voice since 2026-12-08.
- Radar: a topic needs two channels, and topics backed by the same videos become one idea. The noise of 2026-12-20 was two videos of one channel with the same 27 tags: 34 topics with one score.
- Checked on copies of both databases (four simulated nights). In the real `bscode.db` the nine leftover Arduino ideas were discarded with Edgar's approval (backup `bscode-data/backups/bscode-pre-descarte-arduino-*.db`).
- Known limit: the night rule compares ideas, not the finished scripts, so different ideas about sorting can still end in similar Shorts on different nights.

## Hook readable on frame 0 (merged to `main`, 2026-12-24)

The opening `title_card` used to start empty: its text faded in, and the keyword and the closing line waited for their step (up to 1.4 s). Now the whole hook is opaque and sharp from frame 0 and only its position and size animate. An assumed improvement, not a measured one: every published Short starts the old way.

- Only the card that starts at second 0 changes. The glow and the line under the hook still follow the voice; a later title card keeps fading in, because the previous scene is still leaving.
- Checked on a copy of six real drafts: 180 frames compared, only the entrance of the opening card differs, and it settles on the same pixels. Test: `tests/integration/test_html_hook_first_frame.py`.
- Existing previews keep the old opening until `draft rerender`; published videos do not change.

## Learning from published Shorts (merged to `main`, 2026-12-24)

Spec `docs/superpowers/specs/2026-12-24-aprender-de-shorts-design.md`, user doc `docs/aprendizaje.md`. Gemini implemented the nightly reading (T-0179); its quota ran out, so Claude wrote the rest. Tests first.

- Done: table `short_results` (Alembic 0005), feed views, stayed views, average watched and retention curve per Short; package `learning/` (traits, model, brief, store, plan, explain); roles in the batch, hints in the author prompt, order of «Por grabar», page `/aprendizaje`, card «Por qué este borrador», publishing-hour hint.
- Checked on a copy of the real data with a real read of YouTube Analytics. `studio.db` was backed up (`bscode-data/backups/studio-pre-aprender-shorts-*.db`) before the panel applied 0005 on restart.
- The batch reads YouTube after writing the drafts, so each night learns from the previous reading; `bscode-studio metrics collect` brings it up to date by hand.
- An example may import its own modules: the validator runs `python -E -s`, which is `-I` without the part that hides the script's folder.
- Account names in code, tests and docs are generic (`marca_uno`, `marca_ia`). The real ones live only in `.env`; start new work from `main`, because local branches made before 2026-12-24 still carry them.
- Three sample drafts were written in that copy (two that follow what was learned, one trial): their second scene takes 3 to 4.5 s, against about 7 s in the published ones.

## Daily social metrics (branch `bene/feat-metricas-redes-8b498b`, 2026-12-22)

Spec `docs/superpowers/specs/2026-12-22-metricas-redes-design.md`, user doc and table contract `docs/metricas-redes.md`. Gemini implemented T-0172; Claude wrote the acceptance tests and reviewed. All tests use fake Meta answers: nothing has been run against Meta.

- Done: `metrics/` package, tables `social_metrics` and `social_posts` (Alembic 0003), `bscode-studio metrics collect`, hook at the end of `batch`, per-account authorization in Estado. Full suite without `slow` and ruff passed on `gemini/T-0172`.
- 2026-12-24, branch `bene/metricas-por-pagina` (on top of T-0172): one Facebook login connects every page and its Instagram (`instagram_page`).
- Merged to `main` and connected on 2026-12-24: first real read of 8 accounts, all `ok`. Reauthorize before 2027-03-24 (90 days of data access).

## Panel sections and legible video (merged to `main`, 2026-12-22)

Specs `docs/superpowers/specs/2026-12-22-panel-sections-design.md` and `2026-12-22-video-legible-design.md`, plan `docs/superpowers/plans/2026-12-22-panel-sections.md`. Gemini implemented T-0167 to T-0170; Claude wrote the acceptance tests and reviewed on a copy of the real data.

- Panel: tabs Hoy, Crear, Publicaciones, Estado. Hoy groups by what is left (`place()` returns bucket, missing and waiting networks). A network can be paused for the whole studio (`<data_dir>/paused_platforms.json`, switch in Estado): no draft waits for it, and it can be added later.
- Draft page: three step screens (`?paso=grabar|crear`, `revisar`, `publicar`). `POST /drafts/{id}/publish` schedules the ticked networks in one go, all or nothing on validation.
- Video: scenes centred in x 36..504, y 136..664, no text under 15 px, bigger closing logo; captions moved below the scene. Existing previews keep the old layout until `draft rerender`; published videos do not change.
- Render tests from a worktree: `build_worker_env` drops `PYTHONPATH`, so the worker subprocess runs the installed code, not the worktree's.
- Media cleanup now keeps captions and the art options file, so a network added late and old art pages work.
- TikTok is paused in the real panel. 2026-12-22: the 18 previews awaiting voice were re-rendered with the new layout (1 footage draft skipped).

## Terminal art (merged to `main`, 2026-12-21)

Plan `docs/superpowers/plans/2026-12-21-terminal-art.md`, spec `docs/superpowers/specs/2026-12-21-terminal-art-design.md`. New line `terminal`: a reference (file or link) becomes a seamless loop of characters with its Python typed below.

- Flow: `pipeline/terminal.py` downloads or reads the reference, `loop.py` picks and closes the loop, the author names it and writes the texts from three moments of that loop (`describe_reference`, no tools, image inside the message), `script.py` fills a fixed template that is saved in `art/` and really runs, `render.py` draws in a killable worker.
- The author never writes code; without an author the draft uses neutral names and texts.
- Sound: reference, song link, uploaded file, or none (`audio_rights="library_only"`, which makes Instagram and Facebook manual like lyrics).
- Checked end to end on a separate data folder: TikTok and YouTube links, song link with a start second, panel form. Instagram: two public posts downloaded.
- New runtime dependencies: `numpy`, `pillow`, `yt-dlp[default,curl-cffi]`. Installed on the panel machine, panel restarted.
- Follow-up idea: Meta's Instagram Audio API could attach library music from the panel (also for lyrics); not built.
- Standalone program (merged to `main`, 2026-12-22, [design](superpowers/specs/2026-12-22-terminal-art-runnable-design.md)): replaced the internal `terminal` kit with a Pillow-only script that prints 24-bit ANSI art from baked WebP/PNG media (`bake.py`, 135×77 8×16 grid), and `render.py` draws the video directly from that output.

## Union style (merged to `main`, 2026-12-20)

Plan `docs/superpowers/plans/2026-12-20-union-style.md`, spec `docs/superpowers/specs/2026-12-20-union-style-design.md`. It joins the first motion sample with the HTML engine across Shorts, lyrics, covers and panel. Gemini implemented T1–T4 through gemini-worker; Claude reviewed.

- Done: Inter Bold display type (Anton removed), orange serif closing line on title card and cover, converging `concept_flow`, `array_steps` card, toned kinds B/C without sparkles, lyrics serif subtitle, panel headings with icon tiles and toned cards.
- Fixes: every scene animation starts paused in CSS, so frame 0 is deterministic (8f78214); punctuation after the keyword stays with it instead of opening the serif line (93379c0); the engine test reads the video size from ffprobe JSON, because CI's build adds a trailing comma to the CSV (d54fbed).
- Rollout: `studio.db` backed up (`bscode-data/backups/studio-pre-union-rerender-*.db`). `draft rerender --all-open`: 14 previews re-rendered, 17 skipped as frozen, 1 footage draft skipped; 5 of the 14 rendered again after the punctuation fix. Panel restarted. CI green on d54fbed.
- Lyrics render in a killable subprocess (2026-12-21): `run_worker` in `render/engine.py` is shared by Shorts and lyrics (`render/html/lyrics_worker.py`), 600 s hard timeout, process tree killed on timeout or when the caller is interrupted, worker output logged on failure.
- Panel phone accessibility pass (2026-12-21): checked emulated at 320/360/412 px, covered by `tests/integration/test_panel_mobile_a11y.py`. Still to confirm on the real S23: TalkBack, low brightness, teleprompter line, largest display size.
- Follow-ups closed (2026-12-21): the draft page also counts custom scenes whose cached code the renderer refuses today, unless the video is already published or scheduled; the end card stages the file `brand.logo` names, with its own extension; 45 s render timed in `docs/spikes/2026-12-19-html-scene/README.md`.

## Motion style (merged to `main`, 2026-12-20)

Plan `docs/superpowers/plans/2026-12-19-motion-style.md`, spec `docs/superpowers/specs/2026-12-19-motion-style-design.md`, [ADR 0005](adr/0005-html-scene-engine.md). Gemini implemented most tasks through gemini-worker; Claude wrote the acceptance tests and reviewed.

- Done: brand tokens + Anton, HTML scene engine, 10 kinds (groups A/B/C), sanitized `custom` fragments with keyword fallback, captions, cover, panel redesign (a11y tests + axe), lyrics on the HTML engine, `draft rerender`, Manim removed.
- Task 17 (2026-12-20): samples accepted; `studio.db` and `media/` backed up (`bscode-data/backups/*-before-motion-rerender.*`); whole-branch review done and its five important findings fixed (rerender skips any video a platform took and never strands a draft, sanitizer keeps eased animations and refuses resource-loading CSS, Chromium reads only the staged folder, panel polling without re-animation/focus loss). `draft rerender --all-open`: 14 previews re-rendered, 17 skipped as frozen (already approved/published), 1 footage draft skipped. A first run re-rendered one published lyrics draft before the freeze rule existed; it was restored from the backup (event `restored`).
- Panel restarted and merged to `main`. Its open follow-ups moved to the union style section.

## Done (reviewed)

| Task | Commits | Notes |
|---|---|---|
| 1 Scaffold, settings, log redaction, CI | 94fc01b, 60fd422 | venv `.venv` (Python 3.13); markers render/browser/slow; ruff excludes docs |
| 2 Spikes | 6c17783 | `docs/spikes/2026-11-24-cpu-and-cli.md`: final 1080×1920@30 renders 45 s in 48.5 s; whisper `small` 16.6 s/46 s; claude argv + `structured_output` |
| 3 DB models, migrations, state machines | c145b00, 1df82a6 | enums in `domain/enums.py`; `scheduled→publishing` allowed (R9) |
| 4 Ideas (radar contract, local, selection) | 8cf5306 | radar DB read-only + status updates; `LocalIdea.platform` is a plain string (R11) |
| 5 Storyboard schema + custom-scene guard | 5c04318 | `authoring/fake_storyboard.json` fixture |
| 6 Authors (Claude, Gemini, Fake, chain) | 7c961da, cd209e3 | cd209e3 = R16: `errors="replace"`, `brand_colors` kwarg |
| 7 Brand + Manim scene kinds | 66226a5, 9caf488, f2931fe | 5 builders, frame-exact timing, OFL fonts; content kept above y≈−2 |
| 9 Voice cleanup | 5c743b0 | ffmpeg 2-pass loudnorm −14 LUFS, mono 48 kHz, webm/m4a validated |
| 10 Transcription + alignment | bde9d47, c91de37 | faster-whisper small (cached, locked); fuzzy anchors; nightly.yml runs slow tests |
| 11 Captions | 4a9be96 | ASS karaoke (Inter, MarginV 540), SRT/VTT |
| 12 Compose + thumbnail | 8d1c969 | ffmpeg mux + burned ASS (fonts via relative fontsdir), Playwright 1080×1920 cover |
| 13 Metadata builders | 32e9eaa | YT title/desc/tags + EN localization, bilingual captions ≤2200, disclosure |
| 14 Examples repo | 5b591cb, 3c9841a | isolated validation, folder writer + index, secret scan, publish (local bare-repo tests) |
| 15 Publishers | e771ad4, 98f3edf | YouTube resumable + publishAt + ES/EN captions; never loses video id; atomic token; manual publisher |
| 16 Pipelines, queue, publisher loop | 57a65f8, c31d502, 350b48b | atomic claims, no re-upload with external_id, restart recovery, backoff checks |
| 17 CLI, doctor, scripts | 59d0400 | `bscode-studio batch/serve/idea add/draft render/auth youtube/doctor`; register-tasks.ps1 + tailscale-serve.ps1 (parse-checked, not run) |
| 18 Approval panel | e296591, 12e075b | mobile FastAPI+HTMX panel, teleprompter/recorder, per-platform edits, background approve/retry, Spanish error cards |
| 19 README + ADRs | 4140c86, ee83166 | README (Mermaid, Windows setup, ES summary), ADR 0001-0004; local paths removed from docs |
| 8 Render engine | a664759, 9bda3ab, 124ef8b, 750c216 | subprocess worker, scrubbed env, scoped fonts (Text 155s→49s), sandboxed custom scenes (allowlisted imports), exact frames |
| 20 Acceptance on real accounts | see git log | Task 20 acceptance, 2026-11-30: first Short approved and scheduled on YouTube; `bscode-examples` created |

## Final review: done

All 18 findings of the Opus whole-branch review are fixed: c06a7ac, 4638add, 8151356, 4a223e1. A scoped re-review confirmed them. It found one new dead end (a failed YouTube publication with an expired slot could not be rescheduled), fixed in 413f4ec together with an idempotent late approve. Full `pytest -m "not slow"`: 504 passed. The only 2 failures were logging-handler pollution between tests, since fixed by a fixture. After the fix the unit suite gives 363 passed and ruff is clean; the full suite has not been re-run since.

Known limits that were accepted:
- A failed draft is retried with Regenerate in the panel, not by the batch.
- Custom-scene sandbox leftovers are allowed, because the scene code comes from our own LLM.
- The preview has no placeholder captions.
- Deferred minor items are listed in the ledger.

## Meta publishers (merged to main 2026-12-01)

Code is complete and reviewed. Branch `feat/meta-publishers` was fast-forwarded to `main` (ec807d9); CI is green. studio.db was backed up to `bscode-data/backups/` before Alembic 0002 (`claim_token`) applied on the panel restart.

What it includes:
- OAuth at `/auth/meta/start` and `/auth/meta/callback`.
- GraphClient with Meta error mapping.
- InstagramReelsPublisher and FacebookReelsPublisher, with resumable checkpoints `igc:/igp:/fbv:/fbf:`.
- Loop-scheduled publishing.
- Concurrency fence: in-flight registry + `claim_token`.
- A revoked token shows as "desconectado".
- ruff pinned to 0.17.6.

Rulings taken during execution:
- R1: protocol fields added in Task 5.
- R2: IG `thumb_offset` = 1000 ms.
- R3: reuse `AuthMissing`.
- R4: Tasks 4 and 9 run with Edgar after Task 8.
- R5: separate worktree.
- R6: ruff pin.
- R7 (parked): `mark_meta_revoked` can mark a just-reconnected token as revoked in a rare race. Effect: a false "desconectado"; reconnecting fixes it. Fix later with a compare-and-set under a lock.
- Task 6's re-review was skipped because each fix has its own test.

Tasks 4 and 9 are done.
- Task 4 (2026-12-01): Meta connected and the endpoint spike run without publishing (docs/spikes/2026-12-01-meta-graph.md). The spike found that `rupload` needed `Content-Length`, fixed in fc0b19c.
- Task 9 (2026-12-01): "¿Cómo decide un programa qué hacer primero?" went out once on each platform:
  - Facebook: https://www.facebook.com/reel/2276690682908859/
  - Instagram: https://www.instagram.com/reel/Dga2gg7xOFt/
- The first Instagram attempt failed on the pre-fix code. Its orphan container id was cleared by hand with Edgar's approval (studio.db backed up first), and the retry published.

- Option B (e46490f, reviewed, CI green): on an `igc:` resume, a container stuck in `IN_PROGRESS` for more than 120 s is abandoned and recreated. This cannot duplicate a post, because `media_publish` was never sent for it; `igp:` is never abandoned.
- 2026-12-01, 21:10–21:20 UTC: 4 more Reels went out, Instagram and Facebook for each of the two drafts from 11-30. Each account now has 3 Reels, all different (no duplicates).

To verify in the spike:
- Graph version v23.0.
- Facebook status payload: what "ready" means.
- IG reports PUBLISHED right after `media_publish`.
- Whether `thumb_offset` is accepted.

Also seen: the nightly batch on 2026-11-30 at 02:00 failed with "claude exited with code 1" (empty stderr, possibly the usage limit). Those 2 drafts are `failed`; regenerate them from the panel.

## Exact next step

History squashed into one commit on `main` (d4b95fc). The public repo https://github.com/benedetto597/bscode-studio was created and `main` pushed. CI is green on d6e82f8, after making the WinGet-fallback test portable to Linux.

The old local branches `archive/pre-squash-main` and `archive/pre-squash-feat-mvp` contain local paths: never push them, and delete them once Edgar confirms.

MVP accepted. Pending list of 2026-12-09 done on 2026-12-11:

- Drafts can be discarded or permanently deleted, from the draft page and from Today's "Con error" group (`pipeline/discard.py`).
- The TikTok inbox has a clear label. The publisher loop polls `status/fetch` and marks the post published when TikTok reports `PUBLISH_COMPLETE`.
- The OAuth callbacks rebuild their publishers (`Services.refresh_publishers`), so no restart is needed.
- `scripts/restart-panel.ps1` kills the process tree, waits for the port and restarts the scheduled task. It tolerates a busy machine (2026-12-21) and stops nothing if another program has the port; simulated in `tests/unit/test_restart_panel_script.py` (Windows only, skipped in CI).
- TikTok Direct Post UX for the audit is behind `TIKTOK_DIRECT_POST` and the `video.publish` scope: creator info, privacy with no default, toggles and consent.
- "Nueva lyrics" shows radar suggestions that have synced lyrics on LRCLIB (`lyrics/suggest.py`), one tap each.

Next step (Edgar):

1. Enable Direct Post (`video.publish`) in the TikTok developer app and set `TIKTOK_DIRECT_POST=true`.
2. Reconnect TikTok from the panel.
3. Record the audit demo. Unaudited apps can only post with SELF_ONLY privacy.
4. Then submit the app for audit.

## TikTok inbox publisher
- Added Login Kit v2 + PKCE S256 OAuth (`tiktok_auth.py`, `/auth/tiktok/start|callback`), atomic `tiktok_token.json` with thread-safe auto-refresh/rotation, and Status/Doctor wiring behind `ENABLE_TIKTOK`.
- Added `TikTokInboxPublisher` (`publish/tiktok.py`): chunked inbox upload (`FILE_UPLOAD`), `ttp:` checkpoint before first PUT (resume polls status only, never re-inits), `SEND_TO_USER_INBOX` -> `PubStatus.manual`, and 401 single-refresh handling.
- Covered with `respx` unit tests (`test_tiktok_auth.py`, `test_tiktok_publisher.py`) and zero live network calls.

## External footage import
- Added `bscode-studio draft import` (`render/footage.py`, `pipeline/footage.py`, `storyboard/schema.py`) to validate (5–180 s), copy without editing the source, normalize to `1080x1920@30` H.264 with brand-bg padding and stripped audio, and create a manual draft in `awaiting_voice` with `footage_path` stored in `storyboard_json`.
- Updated `voice_job._finalize`, `render_storyboard`, and `batch.regenerate`/`duplicate_draft` so footage drafts compose directly from normalized footage (trimming or holding the last frame) and never call Manim or LLM authors.
- Verified with unit tests (`tests/unit/test_footage.py`) and real-ffmpeg render tests (`tests/integration/test_footage_render.py`).

## Task 20 progress (Edgar, 2026-11-30)

Done:
- GCP project with YouTube Data API v3 enabled.
- OAuth app "BSCode Studio" in production (external, unverified), with a Desktop client.
- `bscode-studio auth youtube` worked.
- gh-pages published with the cover, privacy and terms pages (the consent-screen URLs; do not delete).
- `.env` created (ENABLE_YOUTUBE=true, HANDLE, EXAMPLES_REPO).
- gh CLI authenticated.

Fixed after that:
- `auth youtube` was logging the OAuth authorization code (google_auth_oauthlib INFO line) to the console and studio.log. Now the OAuth loggers are kept at WARNING and the redaction also masks `code=`/`state=`.
- The secrets dir now defaults to `$BSCODE_DATA_DIR/secrets`. Edgar uses `<data dir>\secrets` because MSIX apps (Claude Desktop) see a virtualized `%APPDATA%`.

Pending with Edgar (do not run without his go-ahead): `scripts/tailscale-serve.ps1`, `scripts/register-tasks.ps1`, `bscode-studio doctor`, then the real take + approve.

## Task 20 needs Edgar

- Google Cloud project, YouTube Data API v3 enabled, a Desktop OAuth client, and the consent screen set to "In production". Put `youtube_client_secret.json` in `BSCODE_SECRETS_DIR` and run `bscode-studio auth youtube`.
- Run `scripts/tailscale-serve.ps1` and `scripts/register-tasks.ps1`. Check that `tailscale serve`'s Host/X-Forwarded-Host passes the same-origin check (otherwise every POST returns 403).
- `gh auth login` (for `bscode-examples`).
- Record a take on the S23, approve it, and verify the result in YouTube Studio (scheduled vs. locked private).

## Open decisions / notes

- **History squash before the first push (Edgar decides):** older commits (for example 1df82a6, 124ef8b, 12e075b) contain local machine paths with the Windows user name. Current files are clean since ee83166. Option A: squash `feat/mvp` (and the early docs commits on `main`) into a fresh history before the first public push. Option B: push as-is. Recommended: A.

- **Captions vs. scene layout:** Task 11 captions use `MarginV=540`. Scene content should stay above y ≈ −2 (Manim units) so it does not collide with them. The Task 7 implementer plans to follow this.
- **Brand colors in prompts:** `DEFAULT_BRAND_COLORS` in `authoring/base.py` does not match the brand palette. The wiring task (16/17) must pass `Brand.prompt_colors()` to the authors.
- **Beat transitions:** builders leave their final frame on screen; transitions between beats are Task 8's job.
- **Process for the rest of the run (Edgar, 2026-11-25):**
  - Sonnet for mechanical implementers, Haiku for trivial ones, Opus only for design-critical tasks.
  - Independent reviews only for risky tasks (7, 8, 10, 15, 16, 18).
  - Targeted tests while iterating; the full suite once per task.
  - Short reports.
- **Nothing needs Edgar until Task 20.** Task 20 is the GitHub repo creation, Google Cloud/OAuth setup, recording a take on the S23, and approving.

## Rulings made by Claude (from the controller ledger)

- Ruling R1: Enums (Platform, DraftState, PubStatus, JobStatus, ExampleValidation) live in `src/bscode_studio/domain/enums.py` (Task 3), imported by db.models and storyboard.schema — keeps the schema free of ORM imports — cost if wrong: a move of imports.
- Ruling R2: Task 1 already accepts "fake" in author_order validation — avoids touching config again in T17 — cost: none.
- Ruling R3: Task 2 whisper timing uses Spanish speech synthesized locally (Windows System.Speech with an installed es voice, else espeak-ng if present, else a recorded fallback deferred to T20); real-take quality is verified in Task 20 — cost: quality data comes later.
- Ruling R4: Fonts downloaded only from official upstream releases (github.com/JetBrains/JetBrainsMono, github.com/rsms/inter) with OFL.txt; if unavailable, brand.toml falls back to system fonts — cost: visual style only.
- Task 1: Ruling: AIza pattern `AIza[\w-]{30,}` accepted (plan's {35} contradicts its own sample; superset still masks real keys) — cost: none.
- Ruling R5: pin `av>=15,<17` in pyproject (PyAV 19 breaks faster-whisper 1.2 per spike) — carried into Task 3 dispatch — cost: none.
- Ruling R6: claude argv = spike doc values incl. `--strict-mcp-config --disable-slash-commands`; always invoked via subprocess argv list (never through PowerShell) — carried into Task 6.
- Ruling R7: ffmpeg lives in %LOCALAPPDATA%\Microsoft\WinGet\Links (user PATH); subagent shells must prepend it if `ffmpeg` is not found.
- Ruling R8: migrate() locating migrations/ via the source tree is acceptable — the app runs only as an editable install on Edgar's laptop and in CI — cost: packaging as a wheel later needs package data.
- Task 3: Ruling R9: add PubStatus edge scheduled→publishing (internally scheduled phase-2 adapters go pending→scheduled→publishing→published) and keep publishing→scheduled (YouTube uploads first, then YouTube holds the schedule) — spec §6 lists both flows' states — cost: one edge + test.
- Task 3: Ruling R10 (carry to Task 16): a Publication row is created only when Edgar approves a platform; resolve_draft_after_platform_decision relies on that (None = undecided).
- Ruling R11: LocalIdea.platform must accept the contract values (youtube/tiktok/instagram/facebook/github/multi), not the 4-value Platform enum — Task 4 changes it to String(16) and edits 0001_initial in place (no DB deployed yet; drift test guards) — cost: none.
- Task 4: Ruling R12: RadarRepo connect timeout 3.5 s (then busy_timeout=5000) instead of literal timeout=5, to keep locked-DB degradation ~5 s — contract requirement is busy_timeout=5000, which holds — cost: none.
- Ruling R13 (carry to Task 6): GeminiAuthor sends response_mime_type="application/json" with `response_json_schema=storyboard_json_schema()` (full JSON Schema path); if the SDK rejects the schema, retry once without a schema (prompt carries the rules); Python validation is the gate either way — cost: an extra attempt in rare cases.
- Ruling R14 (carry to Task 6): authors normalize the raw payload before validation — hashtags: strip, prefix '#', dedupe case-insensitively, truncate to 5 — so a hashtag miscount never burns an attempt; fewer than 3 still fails validation — cost: none.
- Ruling R15 (carry to Task 8): custom-scene and all render subprocesses run with a scrubbed environment (no secrets/tokens; only PATH, SYSTEMROOT, TEMP/TMP, HOME/USERPROFILE and manim-needed vars) and cwd inside the draft's media dir — the guard is lint, not a sandbox.
- Ruling R16 (carry to Task 7): Task 7 also (a) adds `errors="replace"` to ClaudeCodeAuthor's subprocess call (a UnicodeDecodeError would otherwise escape the chain and crash the batch) with a test, and (b) adds optional `brand_colors` constructor kwarg to ClaudeCodeAuthor/GeminiAuthor passed to scene_prompt, fed from Brand — cost: Task 7 touches two Task 6 files.
- Ruling R17 (carry to Task 8): the render worker must call register_fonts(brand_dir) before building scenes.
- Task 7: fix round 1/5 (3 addressed by implementer report; commits 9caf488..f2931fe). Ruling: scoped re-review skipped — fix diff is tests-only and Edgar asked to limit reviews — cost: weak test could slip to final review.
- Task 8: parked residual — ndarray.tofile/dump, Tex/MathTex/SVG/ImageMobject path access, numpy._core lazy imports — Ruling: acceptable (author is our own LLM, guard+sandbox+scrubbed-env subprocess+timeout); revisit if authors ever come from untrusted input.
- Task 10: review approved with 2 Important (missing-beat placement ignores prev beat's last matched word; weak single-token anchors). Ruling R18: fix both + add model-cache lock + create .github/workflows/nightly.yml (no task owned it) in fix round 1.
- Ruling R19 (Task 12): compose passes `fontsdir` (brand/fonts) to the ass filter since Inter is not system-installed; verify burned captions visually with one extracted frame.
- Ruling R20 (carry to Task 16): publish idempotency — never call submit() when the publication already has an external_id; reconcile via check().
- Ruling R21: rejected Publication rows are fine (R10 amended: rows exist only after Edgar decides a platform); allow approve after reject (rejected→pending) when no external_id; add retry_publication (failed→pending guarded, or reconcile via check() if external_id).
- Ruling R22: preview without placeholder captions accepted — the panel shows the full teleprompter text next to the preview — cost: spec §7.3 deviation, document in README.
- Final fix wave: 4a223e1 (15-18 done; full not-slow 504 passed/2 failed → logging-handler fixture fix, unit 363 passed). Ruling R23: item 11 caveat accepted — a failed draft is retried via panel Regenerate (failed→authoring), not by the batch — cost: none for single user.
- Final fix wave re-review: 18/18 addressed; new N1 Important (failed YouTube pub with expired slot: no reschedule/reject in panel). Ruling R24: one targeted fix for N1 (+N2 idempotent check order) before Task 20 because Edgar would hit the dead end in the first real run — cost: one small extra dispatch beyond the "single fix wave" rule.
