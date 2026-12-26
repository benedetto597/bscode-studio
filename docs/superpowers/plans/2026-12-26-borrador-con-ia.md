# Draft with AI visuals — implementation plan

> **For agentic workers:** Claude writes the acceptance tests and reviews; Gemini implements each task
> through `gemini-worker` (Claude does it when Gemini has no quota). Steps use checkboxes.

**Goal:** a "Borrador con IA" button that turns a saved idea into a Short with AI backdrops, ready for
Edgar's voice, for free.

**Architecture:** a new package `bscode_studio.visuals` (engines, prompts, storage) that knows nothing
about the database; `pipeline/visuals.py` hooks it into the batch's own authoring path for drafts
marked with an `ai_visuals` event; the renderer reads `visuals.json` from the draft's media folder, so
preview, final and re-render pick the backdrops up without new arguments.

**Tech stack:** Python 3.13, FastAPI + HTMX, Pillow, ffmpeg, Playwright Chromium, `gradio_client` (new).

**Spec:** `docs/superpowers/specs/2026-12-26-borrador-con-ia-design.md`

## Global constraints

- Free only: no billed API key. `HF_TOKEN` is optional and never reaches a log or an error message.
- The nightly batch, the storyboard schema and the author's storyboard prompt do not change.
- Tests never call `agy`, `claude` or the network: engines receive a fake runner or client.
- Panel copy in Spanish with accents; code, comments and docs in English; ruff 0.17.6, 100 columns.
- Public repository: no account names, tokens or personal data anywhere.
- No inline scripts or styles that the panel's content policy blocks.
- Rendering stays deterministic: same document and second, same pixels.

## Review focus

1. The idea is taken by the batch, or the button is tapped twice: one draft, and a clear message.
2. An engine is missing, offline or out of quota: the draft still reaches "Por grabar" with a note.
3. A radar title with quotes, line breaks or instructions: reaches `agy` as one quoted, short line.
4. Uploads: wrong type, empty, sideways phone photo, clip shorter than a second: message or right result.
5. Changing a visual after the voice was recorded: the final is rendered again with the same voice; a
   scheduled or published video refuses.

## Files

| File | Responsibility |
|---|---|
| `visuals/spec.py` | `Engine`, `VisualBrief`, `VisualError`, `QuotaExhausted` |
| `visuals/store.py` | `Visual`, `visuals.json`, ingest of pictures and clips |
| `visuals/brief.py` | Which scenes, what to ask for, brand style, fallback |
| `visuals/gemini_cli.py` | Pictures through `agy` |
| `visuals/hf_space.py` | Pictures and clips through Hugging Face Spaces |
| `visuals/make.py` | One brief + chosen engines -> one `Visual` |
| `visuals/plan.py` | AI Pro / AI Plus and their limits |
| `pipeline/visuals.py` | Visuals of a draft: make all, redo, replace, remove, refresh the video |
| `pipeline/ai_draft.py` | Usable ideas, create and build the draft |
| `web/routes/ai_draft.py` + templates | Form, scenes card, plan switch |

---

### Task 1: Backdrops in the renderer

**Files:** create `visuals/__init__.py`, `visuals/spec.py`, `visuals/store.py`,
`render/html/static/backdrop.css`,
`render/html/templates/partials/backdrop.html.j2`; modify `render/engine.py`, `render/html/worker.py`,
`render/html/document.py`, `render/html/capture.py`, `render/html/templates/document.html.j2`,
`render/html/static/runtime.js`. Tests: `tests/unit/test_visuals_store.py`,
`tests/unit/test_backdrop_document.py`, `tests/integration/test_backdrop_render.py`.

**Produces:**

```python
# visuals/spec.py
class Engine(StrEnum): gemini = "gemini"; huggingface = "huggingface"
class VisualError(Exception): ...            # message in Spanish, shown in the panel
class QuotaExhausted(VisualError): ...
@dataclass(frozen=True)
class VisualBrief: beat_id: str; subject: str; motion: str
BACKDROP_KINDS = ("title_card", "keyword", "stat")

# visuals/store.py
CLIP_FPS = 16; MAX_CLIP_FRAMES = 80
@dataclass(frozen=True)
class Visual:
    beat_id: str
    engine: str                 # "gemini", "huggingface" or "upload"
    subject: str = ""; motion: str = ""; note: str = ""
    frames: int = 0             # 0 = still picture
def image_path(mdir: Path, beat_id: str) -> Path          # mdir/visuals/<beat_id>.jpg
def frames_dir(mdir: Path, beat_id: str) -> Path          # mdir/visuals/<beat_id>/0001.jpg ...
def load_visuals(mdir: Path) -> dict[str, Visual]
def save_visuals(mdir: Path, visuals: Mapping[str, Visual]) -> None
def ingest_image(src: Path, mdir: Path, beat_id: str, bg: str) -> None
def ingest_clip(src: Path, mdir: Path, beat_id: str, bg: str) -> int   # frames written
def drop_files(mdir: Path, beat_id: str) -> None

# render/html/capture.py
@dataclass(frozen=True)
class Backdrop: source: Path; frames: int = 0; fps: int = 16   # a picture, or a folder of frames
capture(..., backdrops=None); still(..., backdrops=None)       # stages them under bg/
# render/html/document.py
build_document(..., backdrops: Mapping[str, Backdrop] | None = None)
```

- [ ] Seed the three test files; run them; expected: import errors.
- [ ] `store.py`: pictures become 1080x1920 JPEG, centre-cropped, EXIF rotation applied; clip frames
      540x960 JPEG at 16 fps, at most 80. Every pixel is lightened against `bg` (`ImageChops.lighter`),
      so black becomes the brand background. `beat_id` must match `[A-Za-z0-9_-]{1,20}`. `load_visuals`
      ignores entries whose files are missing and a broken `visuals.json`. Writes are atomic.
- [ ] `render_storyboard` adds `backdrops` to the job from `load_visuals(out.parent)`, only for beats
      whose kind is in `BACKDROP_KINDS`; the worker stages the files under `bg/` and passes them on.
- [ ] Document: the section gets the class `has-backdrop`, a backdrop layer and a scrim under its text.
      Still pictures get a slow push (`scale` 1.04 to 1.12 over the scene). Clips are a
      `<canvas data-clip>` drawn inside `__seek`, forwards then backwards; `__ready` waits for every
      frame. The first scene shows its backdrop at second 0; later ones fade in during 0.4 s.
      Text sits in the lower part of `.zone`.
- [ ] A document without backdrops carries no backdrop markup or styles.
- [ ] `pytest tests/unit/test_visuals_store.py tests/unit/test_backdrop_document.py
      tests/integration/test_backdrop_render.py`: all pass. Commit.

### Task 2: Engines, prompts and plan

**Files:** create `visuals/brief.py`, `visuals/gemini_cli.py`, `visuals/hf_space.py`,
`visuals/make.py`, `visuals/plan.py`, `authoring/prompts/visuals.md`; modify
`authoring/claude_code.py`, `authoring/chain.py`, `authoring/base.py`, `config.py`, `doctor.py`,
`pyproject.toml`, `.env.example`. Tests: `tests/unit/test_visuals_brief.py`,
`tests/unit/test_visuals_engines.py`, `tests/unit/test_visuals_make.py`.

**Consumes:** Task 1's `spec.py` and `store.py`.

**Produces:**

```python
# visuals/brief.py
def pick_beats(sb: Storyboard, limit: int) -> list[Beat]
def clean(text: str, limit: int = 240) -> str
def image_prompt(brief: VisualBrief, brand: Brand) -> str
def motion_prompt(brief: VisualBrief) -> str
def briefs_for(author: Any, sb: Storyboard, beats: list[Beat]) -> list[VisualBrief]
# visuals/gemini_cli.py
class GeminiImages:
    def __init__(self, bin: str, model: str, *, timeout: int = 240, runner=subprocess.run,
                 home: Path | None = None, sleep=time.sleep) -> None
    def image(self, prompt: str, out: Path) -> Path
# visuals/hf_space.py
class HuggingFaceSpaces:
    def __init__(self, image_space: str, clip_space: str, token: str | None = None, *,
                 timeout: int = 300, client_factory=None) -> None
    def image(self, prompt: str, out: Path) -> Path
    def clip(self, image: Path, prompt: str, out: Path) -> Path
# visuals/make.py
@dataclass
class VisualMaker:
    gemini: GeminiImages; spaces: HuggingFaceSpaces; brand: Brand
    def make(self, brief: VisualBrief, engines: frozenset[Engine], mdir: Path,
             *, allow_gemini: bool = True) -> Visual
# visuals/plan.py
class GooglePlan(StrEnum): pro = "pro"; plus = "plus"
def load_plan(data_dir: Path) -> GooglePlan
def save_plan(data_dir: Path, plan: GooglePlan) -> None
def limits(plan: GooglePlan, engines: frozenset[Engine]) -> tuple[int, int]   # pieces, from Gemini
```

Settings: `agy_bin="agy"`, `agy_image_model="gemini-4-hydrogen-low"`, `hf_token: SecretStr | None`,
`hf_image_space="black-forest-labs/FLUX.1-schnell"`,
`hf_clip_space="zerogpu-aoti/wan2-2-fp8da-aoti-faster"`.

- [ ] Seed the three test files; run them; expected: import errors.
- [ ] `limits`: Pro `(3, 3)`; Plus with Gemini only `(1, 1)`; Plus with both `(3, 1)`; Hugging Face
      only `(3, 0)`. A missing or broken plan file means Pro.
- [ ] `agy` runs as `-p <prompt> --model <model> --sandbox --mode accept-edits --output-format json
      --print-timeout <n>s` in an empty temporary folder, never with
      `--dangerously-skip-permissions`. The picture is the newest PNG/JPG/WebP in
      `<home>/.gemini/antigravity-cli/brain/<conversation_id>/`, waited for up to 20 s; the id must be
      a UUID. "quota", "429" or "RESOURCE_EXHAUSTED" means `QuotaExhausted`.
- [ ] Spaces: `/infer` (768x1344, 4 steps) and `/generate_video` (4 steps, 3.5 s) by keyword;
      `gradio_client` imported lazily with `token=`; downloads go to a temporary folder that is
      removed; the token is replaced by `***` in every error.
- [ ] `make`: the table in the spec. A failed clip leaves the picture and a Spanish note; no picture
      from any chosen engine raises `VisualError`.
- [ ] `ClaudeCodeAuthor.describe_visuals(sb, beats, error=None) -> VisualPlan` and the same in
      `ChainAuthor` (skipping authors without it). `briefs_for` never raises.
- [ ] `doctor` lists `agy` as optional. Tests pass. Commit.

### Task 3: The draft

**Files:** create `pipeline/visuals.py`, `pipeline/ai_draft.py`; modify `pipeline/batch.py`,
`pipeline/services.py`, `cli.py`. Test: `tests/integration/test_ai_draft_pipeline.py`.

**Consumes:** Tasks 1 and 2.

**Produces:**

```python
# pipeline/services.py: Services.visual_maker: VisualMaker | None = None
# pipeline/visuals.py
AI_EVENT = "ai_visuals"
def engines_of(svc: Services, draft_id: str) -> frozenset[Engine]     # empty = ordinary draft
def add_visuals(svc: Services, draft_id: str, sb: Storyboard) -> None # never raises
def redo_visual(svc, draft_id, beat_id) -> None
def replace_visual(svc, draft_id, beat_id, upload: Path) -> None
def remove_visual(svc, draft_id, beat_id) -> None
def visual_blocker(svc, draft_id) -> str | None                       # Spanish reason or None
# pipeline/ai_draft.py
class IdeaTaken(Exception): ...
def usable_ideas(svc: Services, limit: int = 20) -> list[Idea]
def create_ai_draft(svc, idea_id: str, source: str, engines: frozenset[Engine]) -> str
def build_ai_draft(svc: Services, draft_id: str) -> None
```

- [ ] Seed the test file; run it; expected: import errors.
- [ ] For drafts with the event, the author's `note` also asks for at least two `keyword` or `stat`
      scenes (`AI_NOTE`), added to Edgar's own note when there is one.
- [ ] `_author_draft` calls `add_visuals` after `resolve_scenes` and before the preview. `run_batch`
      and `usable_ideas` share one function for the candidate list.
- [ ] `duplicate_draft` copies the event; `regenerate` keeps it, so both make visuals again.
- [ ] Redo, replace and remove render the preview while the draft waits for a voice, and the final
      with the saved timings (`rerender_with_timings`) once it has one.
- [ ] `create_ai_draft` is atomic: a second call for the same idea raises `IdeaTaken`.
- [ ] Test passes, and `tests/integration/test_batch.py`, `test_batch_ideas.py`, `test_rerender.py`,
      `test_voice_job.py` still do. Commit.

### Task 4: The panel

**Files:** create `web/routes/ai_draft.py`, `web/templates/create_ai.html`,
`web/templates/partials/ai_form.html`, `partials/visuals.html`, `partials/ai_plan.html`; modify
`web/app.py`, `web/common.py`, `web/draft_view.py`, `web/routes/status.py`, `create.html`,
`draft.html`, `status.html`, the panel stylesheet. Tests: `tests/integration/test_ai_draft_panel.py`;
extend the page lists of `test_panel_a11y.py`, `test_panel_mobile_a11y.py`, `test_panel_csp_browser.py`.

**Consumes:** Task 3.

**Produces:** `GET /create/ai`; `POST /ai-drafts` (`idea=<source>:<id>`, `engines` repeated);
`POST /drafts/{id}/visuals/{beat}/redo|upload|remove`; `GET /drafts/{id}/visuals/{beat}`;
`POST /ai-plan` (`plan=pro|plus`).

- [ ] Seed the test; run it; expected: 404s.
- [ ] Crear: first card "Borrador con IA", "Una idea guardada, con escenas de Gemini o Hugging Face".
      Form: saved ideas as radio buttons (first one ticked), engines as checkboxes (both ticked),
      Higgsfield as a disabled checkbox with "Pide un plan de pago".
- [ ] Draft page, only for AI drafts: card "Escenas con IA" with picture, engine, note and the buttons
      "Otra imagen", "Subir la mía" and "Quitar". Estado: card "Imágenes con IA" with the plan switch.
- [ ] Upload: PNG, JPG, WebP, MP4, MOV or WebM, up to 200 MB.
- [ ] Tests pass. Commit.

### Task 5: End to end and documents (Claude)

- [ ] Panel on a copy of the data folder: one real draft with both engines, one redo, one upload,
      seen at phone size; look at the frames of the final video.
- [ ] README, `docs/CHECKPOINT.md`, full suite and ruff. Ask Edgar before merging, pushing and
      updating the stable copy.
