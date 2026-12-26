"""Turn one brief and the chosen engines into a stored backdrop."""

from __future__ import annotations

import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from bscode_studio.brand import Brand
from bscode_studio.visuals.brief import image_prompt, motion_prompt
from bscode_studio.visuals.compose import fit_brand
from bscode_studio.visuals.gemini_cli import GeminiImages
from bscode_studio.visuals.hf_space import HuggingFaceSpaces
from bscode_studio.visuals.spec import Engine, VisualBrief, VisualError
from bscode_studio.visuals.store import (
    Visual,
    frames_dir,
    image_path,
    ingest_clip,
    ingest_image,
)

_GEMINI_FALLBACK_NOTE = "Gemini no pudo dibujar esta escena; la hizo Hugging Face."


@dataclass
class VisualMaker:
    gemini: GeminiImages
    spaces: HuggingFaceSpaces
    brand: Brand

    def make(
        self,
        brief: VisualBrief,
        engines: frozenset[Engine],
        mdir: Path,
        *,
        allow_gemini: bool = True,
    ) -> Visual:
        use_gemini = Engine.gemini in engines and allow_gemini
        use_hf = Engine.huggingface in engines
        notes: list[str] = []
        pic_engine: str | None = None
        last_error: VisualError | None = None
        prompt = image_prompt(brief, self.brand)

        with tempfile.TemporaryDirectory(
            prefix="bscode-visual-", ignore_cleanup_errors=True
        ) as tmp:
            tmp_dir = Path(tmp)
            raw_image = tmp_dir / "raw"

            if use_gemini:
                try:
                    self.gemini.image(prompt, raw_image)
                    pic_engine = Engine.gemini.value
                except VisualError as exc:
                    last_error = exc
                    if use_hf:
                        notes.append(_GEMINI_FALLBACK_NOTE)

            if pic_engine is None and use_hf:
                try:
                    self.spaces.image(prompt, raw_image)
                    pic_engine = Engine.huggingface.value
                except VisualError as exc:
                    last_error = exc

            if pic_engine is None:
                if last_error is not None:
                    raise last_error
                raise VisualError("No hay ningún motor disponible para esta escena.")

            ingest_image(
                raw_image,
                mdir,
                brief.beat_id,
                self.brand.bg,
                prepare=lambda img: fit_brand(img, self.brand),
            )
            shutil.rmtree(frames_dir(mdir, brief.beat_id), ignore_errors=True)

            frames = 0
            if use_hf:
                try:
                    clip_file = self.spaces.clip(
                        image_path(mdir, brief.beat_id),
                        motion_prompt(brief),
                        tmp_dir / "clip.mp4",
                    )
                    frames = ingest_clip(clip_file, mdir, brief.beat_id, self.brand.bg)
                except VisualError as exc:
                    notes.append(f"Sin movimiento: {exc}")

        if pic_engine == Engine.gemini.value and frames > 0:
            engine = "gemini+huggingface"
        else:
            engine = pic_engine

        return Visual(
            beat_id=brief.beat_id,
            engine=engine,
            subject=brief.subject,
            motion=brief.motion,
            note=" ".join(notes),
            frames=frames,
        )
