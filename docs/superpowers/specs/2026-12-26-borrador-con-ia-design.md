# Draft with AI visuals — design (approved 2026-12-26)

## Intent

From the panel, turn one saved idea into a Short that only needs Edgar's voice, without waiting for
the nightly batch: same script author and rules as the batch, plus two or three scenes whose
background is a picture or a clip made by AI, always in the BSCode brand and always for free.

## Goals

- A card "Borrador con IA" in Crear: pick a saved idea (his own first, then the radar's), pick
  Gemini, Hugging Face or both, press one button.
- The draft ends in "Por grabar", like any other Short.
- Titles, captions, pills and logo are still drawn by the studio; the AI never writes text.
- Each AI scene can be redone ("Otra imagen"), replaced ("Subir la mía") or removed.
- It never spends money: no billed API key, no card, no paid plan.
- It keeps working when Edgar moves from Google AI Pro to AI Plus.

Non-goals: Higgsfield generation (below), AI voices, whole videos made by a model, changing the
nightly batch, automating Google Flow with his session.

## Facts behind the decisions (checked 2026-12-26)

| Fact | How it was checked |
|---|---|
| Higgsfield's MCP and CLI need an active subscription; its free plan has no credits | Its help center and `pricing.md` |
| Antigravity CLI (`agy`) makes 9:16 pictures with the Google subscription, 60 to 110 s each | Two real runs, 756x1344 JPEG |
| One of those pictures moved the weekly quota from 23 % to 20 % and the 5-hour one from 98 % to 85 % | `agy usage` before and after; other work may share it |
| `agy` tries again by itself: the second run made two pictures | Files in its conversation folder |
| `agy` has no documented video tool | Its models page |
| AI Plus includes the CLI with a weekly quota and the Helium and Hydrogen models only | Its plans page |
| Hugging Face gives 5 GPU minutes a day with a free account; 2 without one | Its ZeroGPU page |
| Without an account it stopped after a handful of calls: "ZeroGPU runs limit", not in its page | The first real draft |
| A Wan 2.2 Space animated a picture into 3.5 s (480x832, 16 fps) in 46 s, with no account | One real run |
| A FLUX.1-schnell Space made a picture in 8 s, with no account | One real run |
| Both models are Apache 2.0 | Their model cards |
| The same Wan Space refused the call through its MCP endpoint without an account | Two real runs, generic error |

By the Space's own formula a 3.5 s clip reserves about 34 GPU seconds, so a free account should
give about eight a day. That is a calculation, not a measurement.

## Approaches

1. **Gemini for pictures, Hugging Face for clips, Higgsfield shown but off (chosen by Edgar).**
2. Gemini only: simplest, pictures with camera movement, no clips.
3. Clips made by hand on a website and uploaded: no automation. It survives as "Subir la mía".

How the pictures reach the video:

1. **Backdrop layer under the existing scene kinds (chosen).** The storyboard schema, the author
   prompt and the nightly batch stay as they are; every renderer path picks it up from a file.
2. A new scene kind for AI pictures: changes the schema and the author prompt for every draft.
3. Compositing with ffmpeg after the capture: the text is already burned in by then.

How the studio talks to the engines:

- **Gemini:** runs `agy` directly, the same program and subscription the `gemini-worker` MCP uses.
  That MCP is made for code tasks and opens a git worktree per task.
- **Hugging Face:** calls the Space through its public API (`gradio_client`). It is the same function
  and the same free quota as its MCP endpoint, which failed without an account.

## How it works

**Creating.** `POST /ai-drafts` takes the idea and the engines, creates the draft row at once and
queues the job in the serial queue. An event `ai_visuals` with the engines marks the draft; from
there on it follows the batch's own path (`_author_draft`). Regenerating or duplicating such a draft
makes its visuals again. If the idea was taken meanwhile, the panel says so.

**Choosing the scenes.** Only kinds with little text can carry a backdrop: `title_card`, `keyword`
and `stat`. The opening card goes first, then the rest in order, up to the plan's maximum. Of the 38
educational drafts written so far, 25 have only one such scene, so for these drafts the author gets a
note asking for at least two `keyword` or `stat` scenes. The prompt itself does not change.

**Describing them.** One extra call to the script author returns, for each chosen scene, a subject
and a movement in English. If it fails, both come from the scene's own text. The studio adds the
fixed style: brand colours, subject in the upper half, dark and empty lower half, no text or logos.

Engines drift, so the studio also recolours what comes back to the brand palette and moves the subject
to the part of the frame above the text (`visuals/compose.py`). Uploads are left as they are.

**Making them.**

| Engines | Picture | Movement |
|---|---|---|
| Gemini | Gemini | Slow camera move drawn by the studio |
| Hugging Face | FLUX Space | Wan Space clip |
| Both | Gemini; FLUX if Gemini has no quota | Wan Space clip |

If a clip fails, the picture stays with the camera move. If the picture fails, the scene is the usual
one. The draft always finishes, and its page says which scenes fell back and why.

**Plan.** Estado has a switch between AI Pro and AI Plus. Pro allows three pieces per draft; Plus
allows one from Gemini, and with Hugging Face chosen the others are drawn there. The CLI always runs
a Hydrogen model, which both plans include.

**Drawing.** The backdrop covers the frame, lightened over the brand background so black turns into
the brand colour, with a scrim that darkens towards the text. Text moves to the lower part of the
content zone. Clips play forwards and backwards so they last as long as the voice. Rendering stays
deterministic: the same second always gives the same frame.

**Storage.** `media/<draft>/visuals/` plus `visuals.json` (scene, file, kind, engine, prompt, note).
Everything that arrives is decoded and written again by Pillow or ffmpeg before the renderer sees it.

**Higgsfield.** Shown in the form, off, with the reason. No connector is written: without a paid
account it could not be tested.

## Constraints

- Only the picture and the scene description leave the machine; never the voice, tokens or accounts.
- `HF_TOKEN` is optional and lives in `.env`; it only raises the quota. It never reaches a log.
- The scene description is data for `agy`: quoted, one line, length limited; it runs in an empty
  temporary folder, sandboxed, with commands denied.
- Free Spaces belong to other people and can disappear: their names are settings, and any failure
  falls back as above.
- The repository is public: no account names, tokens or personal data in code, tests or docs.

## Left to the builder

Exact scrim, sizes of the moved text, timeouts and the wording of hints.
