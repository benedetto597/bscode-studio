"""Turn one brief and the chosen engines into a stored backdrop."""

from __future__ import annotations

import io
import logging
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from PIL import Image

from bscode_studio.brand import Brand
from bscode_studio.visuals.brief import (
    PictureReview,
    clean,
    flux_prompt,
    image_prompt,
    motion_prompt,
)
from bscode_studio.visuals.compose import clip_fitter, fit_brand, put_back, subject_square
from bscode_studio.visuals.gemini_cli import GeminiImages
from bscode_studio.visuals.hf_space import HuggingFaceSpaces
from bscode_studio.visuals.meter import spend
from bscode_studio.visuals.spec import Engine, VisualBrief, VisualError
from bscode_studio.visuals.store import (
    CLIP_SIZE,
    Visual,
    frames_dir,
    image_path,
    ingest_clip,
    ingest_image,
)

log = logging.getLogger(__name__)

_GEMINI_FALLBACK_NOTE = "Gemini no pudo dibujar esta escena; la hizo Hugging Face."
_STUDIO_CAMERA_NOTE = "La cámara la mueve el estudio."
_STUDIO_SWAY_NOTE = "El vaivén lo hace el estudio."
_CLIP_INPUT_SIZE = (832, 832)
_SHEET_WIDTH = 360  # of each frame that is reviewed

# Looks at a JPEG (one picture, or five moments of a clip) made from a brief.
Critic = Callable[[bytes, VisualBrief, bool], PictureReview]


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
        redraw: bool = True,
        critic: Critic | None = None,
    ) -> Visual:
        """``critic`` looks at the result: a picture it does not like is drawn once more (when
        ``redraw``), and one that must not be published is an error."""
        use_gemini = Engine.gemini in engines and allow_gemini
        use_hf = Engine.huggingface in engines
        notes: list[str] = []

        with tempfile.TemporaryDirectory(
            prefix="bscode-visual-", ignore_cleanup_errors=True
        ) as tmp:
            tmp_dir = Path(tmp)
            raw_image = tmp_dir / "raw"
            pic_engine = self._draw(brief, raw_image, use_gemini, use_hf, notes)
            verdict = self._review(critic, brief, [self._fitted(raw_image, tmp_dir)])
            if verdict.verdict != "good" and redraw:
                better = replace(brief, subject=clean(verdict.subject) or brief.subject)
                second = tmp_dir / "second"
                try:
                    engine = self._draw(better, second, use_gemini, use_hf, [])
                except VisualError as exc:
                    log.warning("no second try for %s: %s", brief.beat_id, exc)
                else:
                    again = self._review(critic, better, [self._fitted(second, tmp_dir)])
                    if _RANK[again.verdict] >= _RANK[verdict.verdict]:
                        brief, raw_image, pic_engine, verdict = better, second, engine, again
            if verdict.verdict == "bad":
                raise VisualError(
                    f"La imagen no quedó bien: {verdict.problem or 'no se entiende'}."
                )

            ingest_image(
                raw_image,
                mdir,
                brief.beat_id,
                self.brand.bg,
                prepare=lambda img: fit_brand(img, self.brand),
            )
            shutil.rmtree(frames_dir(mdir, brief.beat_id), ignore_errors=True)
            frames, move = self._animate(brief, mdir, tmp_dir, critic, notes) if use_hf else (0, "")

        both = pic_engine is Engine.gemini and frames > 0
        return Visual(
            beat_id=brief.beat_id,
            engine="gemini+huggingface" if both else pic_engine.value,
            subject=brief.subject,
            motion=brief.motion,
            note=" ".join(notes),
            frames=frames,
            style=brief.style,
            move=move,
        )

    def _draw(
        self, brief: VisualBrief, out: Path, use_gemini: bool, use_hf: bool, notes: list[str]
    ) -> Engine:
        """Gemini first; Hugging Face when it cannot. Each one is asked in its own words."""
        error = VisualError("No hay ningún motor disponible para esta escena.")
        if use_gemini:
            try:
                spend(gemini_pictures=1)  # one that fails also spends quota
                self.gemini.image(image_prompt(brief, self.brand), out)
                return Engine.gemini
            except VisualError as exc:
                error = exc
                if use_hf:
                    notes.append(_GEMINI_FALLBACK_NOTE)
        if use_hf:
            spend(hf_pictures=1)
            self.spaces.image(flux_prompt(brief), out)
            return Engine.huggingface
        raise error

    def _animate(
        self,
        brief: VisualBrief,
        mdir: Path,
        tmp_dir: Path,
        critic: Critic | None,
        notes: list[str],
    ) -> tuple[int, str]:
        """Frames written and movement style; ``(0, "")`` when the picture stays still. Camera
        movement is always done by the studio, and ``ambiente`` falls back to a studio sway. A clip
        is never asked for twice: the free quota only covers a few a day."""
        if brief.move == "camara":
            notes.append(_STUDIO_CAMERA_NOTE)
            return 0, brief.move
        folder = frames_dir(mdir, brief.beat_id)
        try:
            source, prepare, size, box = _clip_plan(
                image_path(mdir, brief.beat_id), tmp_dir, self.brand
            )
            clip = self.spaces.clip(source, motion_prompt(brief), tmp_dir / "clip.mp4")
            spend(hf_clips=1)
            frames = ingest_clip(
                clip, mdir, brief.beat_id, self.brand.bg, prepare=prepare, size=size
            )
            verdict = self._review(critic, brief, _clip_moments(folder, frames), box=box)
            if verdict.verdict == "bad" or (brief.move == "ambiente" and verdict.verdict == "weak"):
                shutil.rmtree(folder, ignore_errors=True)
                raise VisualError(f"el clip no quedó bien ({verdict.problem or 'se deforma'})")
        except VisualError as exc:
            if brief.move == "ambiente":
                shutil.rmtree(folder, ignore_errors=True)
                notes.append(_STUDIO_SWAY_NOTE)
                return 0, brief.move
            notes.append(f"Sin movimiento: {exc}")
            return 0, ""
        return frames, brief.move

    def _fitted(self, raw: Path, tmp_dir: Path) -> Path:
        """``raw`` as it will be seen, without touching the picture the draft has."""
        try:
            ingest_image(
                raw, tmp_dir, "look", self.brand.bg, prepare=lambda i: fit_brand(i, self.brand)
            )
        except VisualError:
            log.warning("an engine left a file that is not a picture")
            raise
        return image_path(tmp_dir, "look")

    def _review(
        self,
        critic: Critic | None,
        brief: VisualBrief,
        files: list[Path],
        box: tuple[int, int, int, int] | None = None,
    ) -> PictureReview:
        if critic is None:
            return PictureReview(verdict="good")
        try:
            return critic(_sheet(files, box), brief, len(files) > 1)
        except Exception as exc:  # nobody to look at it: it is used as it came
            log.warning("picture of %s was not reviewed: %s", brief.beat_id, type(exc).__name__)
            return PictureReview(verdict="good")


_RANK = {"bad": 0, "weak": 1, "good": 2}


def _scale_square(
    square: tuple[int, int, int], src: tuple[int, int], dst: tuple[int, int]
) -> tuple[int, int, int]:
    x, y, side = square
    sx, sy = dst[0] / src[0], dst[1] / src[1]
    scaled = min(dst[0], dst[1], max(1, round(side * min(sx, sy))))
    nx = max(0, min(dst[0] - scaled, round(x * sx)))
    ny = max(0, min(dst[1] - scaled, round(y * sy)))
    return nx, ny, scaled


def _clip_plan(
    picture: Path, tmp_dir: Path, brand: Brand
) -> tuple[
    Path,
    Callable[[Image.Image], Image.Image],
    tuple[int, int],
    tuple[int, int, int, int] | None,
]:
    """What the video engine gets, how frames are prepared, their read size, and the review box."""
    fit = clip_fitter(brand)
    with Image.open(picture) as raw:
        still = raw.convert("RGB")
        square = subject_square(still)
        if square is None:
            return picture, fit, CLIP_SIZE, None
        x, y, side = square
        crop_path = tmp_dir / "subject.png"
        still.crop((x, y, x + side, y + side)).resize(
            _CLIP_INPUT_SIZE, Image.Resampling.LANCZOS
        ).save(crop_path, format="PNG")
        backdrop = still.resize(CLIP_SIZE, Image.Resampling.LANCZOS)
        scaled = _scale_square(square, still.size, CLIP_SIZE)
    sx, sy, sside = scaled
    box = (sx, sy, sx + sside, sy + sside)
    return crop_path, lambda frame: put_back(fit(frame), backdrop, scaled), (sside, sside), box


def _clip_moments(folder: Path, frames: int) -> list[Path]:
    indices = [1 + round(i * (frames - 1) / 4) for i in range(5)]
    return [folder / f"{n:04d}.jpg" for n in indices]


def _sheet(files: list[Path], box: tuple[int, int, int, int] | None = None) -> bytes:
    """The pictures side by side, small, as one JPEG."""
    height = _SHEET_WIDTH if box is not None else _SHEET_WIDTH * 16 // 9
    sheet = Image.new("RGB", (_SHEET_WIDTH * len(files), height))
    for i, file in enumerate(files):
        with Image.open(file) as img:
            frame = img.convert("RGB")
            if box is not None:
                frame = frame.crop(box)
            sheet.paste(frame.resize((_SHEET_WIDTH, height)), (i * _SHEET_WIDTH, 0))
    out = io.BytesIO()
    sheet.save(out, format="JPEG", quality=88)
    return out.getvalue()
