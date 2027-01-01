"""Make an engine's picture fit the brand and the scene, whatever the engine understood.

Engines drift: asked for blue shapes in the upper half, a free one drew yellow spheres in the
middle, right under the title. So the palette and the place of the subject are set here."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
from PIL import Image, ImageColor

from bscode_studio.brand import Brand

# Part of the frame that stays free above the text and inside it while the camera moves closer.
WINDOW = (0.11, 0.33)
MAX_WIDTH = 0.8
MIN_SCALE = 0.55
FULL_FRAME = 0.85  # taller than this there is no single subject: it is a texture
MAX_WARM = 0.35  # the second brand colour is for details
FEATHER = 0.08
PIECE_ROOM = 0.84  # of a small piece: the camera moves up to 12 % closer
SQUARE_ROOM = 1.4  # square sent to the video engine, in longest sides of the subject
MAX_ZOOM = 1.6
_NOISE = 0.10
MAX_BACKGROUND = 0.7  # lighter than this it is not the dark background that was asked for
EVEN = 0.12  # how much the border may vary to be a plain background


def fit_brand(img: Image.Image, brand: Brand) -> Image.Image:
    """``img`` in the brand palette and with its subject in the free part of the frame."""
    return raise_subject(settle_background(recolor(img, brand), brand))


def _unit(color: str) -> np.ndarray:
    rgb = np.array(ImageColor.getrgb(color)[:3], dtype=np.float32)
    return rgb / rgb.max()


def recolor(img: Image.Image, brand: Brand, keep_warm: bool | None = None) -> Image.Image:
    """Keep the light and shade; warm colours become ``warn`` and the rest ``accent``.

    ``keep_warm`` decides whether there are few enough warm details to keep them; by default it
    is measured. The frames of a clip share one answer, or their details would blink."""
    rgb = np.asarray(img.convert("RGB"), dtype=np.float32) / 255
    value, low = rgb.max(axis=2), rgb.min(axis=2)
    chroma = value - low
    red, green, blue = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    warm = (red >= green) & (green > blue) & (chroma > 0.15)
    if keep_warm is None:
        keep_warm = _few_warm(chroma, warm)
    if not keep_warm:
        warm = np.zeros_like(warm)
    tint = np.where(warm[..., None], _unit(brand.warn), _unit(brand.accent))
    saturation = chroma / np.maximum(value, 1e-6)
    strength = np.clip(saturation * 1.6, 0.35, 1.0)[..., None]  # white glints stay light
    out = value[..., None] * (1 - strength * (1 - tint))
    return Image.fromarray(np.uint8(np.clip(out, 0, 1) * 255 + 0.5), "RGB")


def _few_warm(chroma: np.ndarray, warm: np.ndarray) -> bool:
    return float((chroma * warm).sum()) <= MAX_WARM * max(float(chroma.sum()), 1e-6)


def settle_background(img: Image.Image, brand: Brand) -> Image.Image:
    """A plain background of any other dark blue becomes exactly the one of the video."""
    rgb = np.asarray(img.convert("RGB"), dtype=np.float32) / 255
    side, top = max(1, img.width // 25), max(1, img.height // 40)
    border = np.concatenate(
        [part.reshape(-1, 3) for part in (rgb[:, :side], rgb[:, -side:], rgb[:top], rgb[-top:])]
    )
    off = np.abs(border - np.median(border, axis=0)).max(axis=1)
    around = float(np.percentile(border.max(axis=1), 95))  # its lightest corner is background too
    if around > MAX_BACKGROUND or np.percentile(off, 80) > EVEN:
        return img
    bg = np.array(ImageColor.getrgb(brand.bg)[:3], dtype=np.float32) / 255
    value = rgb.max(axis=2, keepdims=True)
    light = np.clip((value - around) / (1 - around), 0, 1)
    shade = np.clip(value / max(around, 1e-6), 0.6, 1)
    out = np.maximum(bg * shade, rgb / np.maximum(value, 1e-6) * light)
    return Image.fromarray(np.uint8(np.clip(out, 0, 1) * 255 + 0.5), "RGB")


def clip_fitter(brand: Brand) -> Callable[[Image.Image], Image.Image]:
    """Corrects the frames of one clip, in order: the first one decides about the warm details.
    The position needs nothing: a clip starts from a picture that was already placed."""
    keep_warm: bool | None = None

    def fit(img: Image.Image) -> Image.Image:
        nonlocal keep_warm
        if keep_warm is None:
            rgb = np.asarray(img.convert("RGB"), dtype=np.float32) / 255
            chroma = rgb.max(axis=2) - rgb.min(axis=2)
            red, green, blue = rgb[..., 0], rgb[..., 1], rgb[..., 2]
            keep_warm = _few_warm(chroma, (red >= green) & (green > blue) & (chroma > 0.15))
        return recolor(img, brand, keep_warm)

    return fit


def _span(profile: np.ndarray) -> tuple[float, float]:
    """Where 99 % of ``profile`` is, as fractions of its length."""
    total = np.cumsum(profile) / profile.sum()
    first, last = np.searchsorted(total, (0.005, 0.995))
    return first / len(profile), (last + 1) / len(profile)


def _subject(img: Image.Image) -> tuple[np.ndarray, tuple[float, float, float, float] | None]:
    """Color around the subject and its box (left, top, right, bottom) in fractions, or None."""
    small = np.asarray(img.convert("RGB").resize((90, 160)), dtype=np.float32) / 255
    around = np.median(small.reshape(-1, 3), axis=0)
    energy = np.abs(small - around).max(axis=2)
    energy = np.where(energy > _NOISE, energy, 0)
    if energy.sum() < 1:
        return around, None
    top, bottom = _span(energy.sum(axis=1))
    left, right = _span(energy.sum(axis=0))
    return around, (left, top, right, bottom)


def piece_zoom(img: Image.Image) -> float:
    """Width of a 9:16 picture, in widths of the square piece that shows its :data:`WINDOW`,
    that makes the subject as large as it can be without losing its ends."""
    _, box = _subject(img)
    if box is None:
        return 1.0
    left, top, right, bottom = box
    middle = sum(WINDOW) / 2
    reach = 2 * max(0.5 - left, right - 0.5, (middle - top) * 16 / 9, (bottom - middle) * 16 / 9)
    return float(min(MAX_ZOOM, max(1.0, PIECE_ROOM / reach)))


def subject_square(img: Image.Image) -> tuple[int, int, int] | None:
    """``(x, y, side)`` in pixels of a square around the subject, or None when there is no single
    subject. Includes room for movement and for the 90x160 rounding of :func:`_subject`."""
    _, box = _subject(img)
    if box is None:
        return None
    left, top, right, bottom = box
    if bottom - top > FULL_FRAME:
        return None
    width, height = img.size
    longest = max((right - left) * width, (bottom - top) * height)
    # _subject works on 90x160, so its box can be up to one reduced pixel off on each side.
    pad = 2 * max(width / 90, height / 160)
    side = min(width, height, max(1, round(SQUARE_ROOM * longest), round(longest + pad)))
    x = round((left + right) / 2 * width - side / 2)
    y = round((top + bottom) / 2 * height - side / 2)
    return max(0, min(width - side, x)), max(0, min(height - side, y)), side


def put_back(made: Image.Image, still: Image.Image, square: tuple[int, int, int]) -> Image.Image:
    """Copy ``still`` with ``made`` resized into ``square`` and blended in with soft edges."""
    x, y, side = square
    out = still.convert("RGB").copy()
    patch = made.convert("RGB").resize((side, side), Image.Resampling.LANCZOS)
    out.paste(patch, (x, y), _soft_edges((side, side)))
    return out


def raise_subject(img: Image.Image) -> Image.Image:
    """Move (and shrink, if it is too tall) the subject into :data:`WINDOW`."""
    around, box = _subject(img)
    if box is None:
        return img
    left, top, right, bottom = box
    room = WINDOW[1] - WINDOW[0]
    fits = WINDOW[0] <= top and bottom <= WINDOW[1] and right - left <= MAX_WIDTH
    if bottom - top > FULL_FRAME or fits:
        return img
    scale = max(MIN_SCALE, min(1.0, room / (bottom - top), MAX_WIDTH / (right - left)))
    width, height = img.size
    size = (round(width * scale), round(height * scale))
    x = round(width / 2 - (left + right) / 2 * size[0])
    y = round((WINDOW[0] + room / 2) * height - (top + bottom) / 2 * size[1])
    canvas = Image.new("RGB", img.size, tuple(int(c * 255 + 0.5) for c in around))
    canvas.paste(img.resize(size, Image.Resampling.LANCZOS), (x, y), _soft_edges(size))
    return canvas


def _soft_edges(size: tuple[int, int]) -> Image.Image:
    """Mask that fades the borders, so the moved picture melts into its own background."""

    def ramp(length: int) -> np.ndarray:
        distance = np.minimum(np.arange(length), np.arange(length)[::-1])
        return np.clip(distance / (FEATHER * length), 0, 1)

    mask = np.outer(ramp(size[1]), ramp(size[0]))
    return Image.fromarray(np.uint8(mask * 255), "L")
