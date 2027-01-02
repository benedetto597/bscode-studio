"""Find the sheet of paper and the drawn work in a photo without Claude."""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from bscode_studio.art.framing import Area, Scene

_MIN_SIDE = 32
_WORK_SIDE = 200
_CLOSE_SIZE = 7
_SMOOTH_BLUR = 1
_REGION_TOL = 3.0
_RELAX_PASSES = 8
_MIN_PAPER_SHARE = 0.10
_DILATE_STEPS = 2
_PAPER_EST_SIZE = 15
_PAPER_EST_BLUR = 4
_INK_Y_DIFF = 30.0
_INK_CHROMA_DIFF = 12.0
_TABLE_WEIGHT = 8
_INK_WEIGHT = 100
_GRID_STEP = 3
_INK_TRIM = 0.003
_CLEAN_INSET = 0.005
_MIN_TABLE_SHARE = 0.02
_MIN_INK_PIXELS = 20
_MAX_PAPER_COLOR = 32.0
_MIN_SOLID = 0.92
_MIN_AROUND = 0.3
_SPECK_PIXELS = 30
_MIN_CLEAN_SHARE = 0.25


def _reduce(image: Image.Image) -> Image.Image:
    rgb = image.convert("RGB")
    width, height = rgb.size
    scale = min(1.0, _WORK_SIDE / max(width, height))
    if scale >= 1.0:
        return rgb
    return rgb.resize(
        (max(1, round(width * scale)), max(1, round(height * scale))),
        Image.Resampling.BOX,
    )


def _label_regions(smooth: np.ndarray) -> np.ndarray:
    """Label areas whose adjacent pixels differ by less than ``_REGION_TOL``."""
    right = np.max(np.abs(smooth[:, 1:] - smooth[:, :-1]), axis=2) < _REGION_TOL
    down = np.max(np.abs(smooth[1:, :] - smooth[:-1, :]), axis=2) < _REGION_TOL
    return _label(right, down)


def _label(right: np.ndarray, down: np.ndarray) -> np.ndarray:
    """Label areas of pixels joined to their ``right`` and ``down`` neighbours."""
    h, w = right.shape[0], down.shape[1]
    lab = np.arange(h * w, dtype=np.int32).reshape(h, w)
    while True:
        prev = lab.copy()
        for _ in range(_RELAX_PASSES):
            lab[:, :-1] = np.where(right, np.minimum(lab[:, :-1], lab[:, 1:]), lab[:, :-1])
            lab[:, 1:] = np.where(right, np.minimum(lab[:, 1:], lab[:, :-1]), lab[:, 1:])
            lab[:-1, :] = np.where(down, np.minimum(lab[:-1, :], lab[1:, :]), lab[:-1, :])
            lab[1:, :] = np.where(down, np.minimum(lab[1:, :], lab[:-1, :]), lab[1:, :])
        lab = lab.ravel()[lab]
        if np.array_equal(lab, prev):
            break
    return lab


def _find_paper(lab: np.ndarray, y_chan: np.ndarray) -> np.ndarray | None:
    """Return the paper mask among regions larger than 10 % of the image."""
    min_pixels = _MIN_PAPER_SHARE * lab.size
    ids, counts = np.unique(lab, return_counts=True)
    best_id: int | None = None
    best_score = -1.0
    for region_id, count in zip(ids, counts, strict=True):
        if count <= min_pixels:
            continue
        median_y = float(np.median(y_chan[lab == region_id]))
        score = float(count) * median_y * median_y
        if score > best_score:
            best_score = score
            best_id = int(region_id)
    return None if best_id is None else lab == best_id


def _dilate4(mask: np.ndarray) -> np.ndarray:
    """Grow a boolean mask by one pixel in the four cardinal directions."""
    out = mask.copy()
    out[1:, :] |= mask[:-1, :]
    out[:-1, :] |= mask[1:, :]
    out[:, 1:] |= mask[:, :-1]
    out[:, :-1] |= mask[:, 1:]
    return out


def _find_table(paper: np.ndarray) -> np.ndarray:
    """Pixels outside paper that reach the photo border through non-paper pixels."""
    not_paper = ~paper
    table = np.zeros_like(paper)
    table[0, :] = not_paper[0, :]
    table[-1, :] = not_paper[-1, :]
    table[:, 0] = not_paper[:, 0]
    table[:, -1] = not_paper[:, -1]
    while True:
        grown = _dilate4(table) & not_paper
        if np.array_equal(grown, table):
            return table
        table = grown


def _hull(mask: np.ndarray) -> np.ndarray:
    """The mask with every dent filled, as a rubber band around it would."""
    points: list[tuple[int, int]] = []
    for y in np.flatnonzero(mask.any(axis=1)):
        xs = np.flatnonzero(mask[y])
        points += [(int(xs[0]), int(y)), (int(xs[-1]), int(y))]
    points = sorted(set(points))

    def side(ordered: list[tuple[int, int]]) -> list[tuple[int, int]]:
        out: list[tuple[int, int]] = []
        for x, y in ordered:
            while len(out) > 1:
                (ax, ay), (bx, by) = out[-2], out[-1]
                if (bx - ax) * (y - ay) - (by - ay) * (x - ax) > 0:
                    break
                out.pop()
            out.append((x, y))
        return out[:-1]

    corners = side(points) + side(points[::-1])
    if len(corners) < 3:
        return mask
    canvas = Image.new("1", (mask.shape[1], mask.shape[0]))
    ImageDraw.Draw(canvas).polygon(corners, fill=1, outline=1)
    return np.asarray(canvas) | mask


def _is_sheet(smooth: np.ndarray, paper: np.ndarray, table: np.ndarray) -> bool:
    """Whether it is paper on a table, and not the pale part of a work that fills the photo.

    Paper has little color and straight sides, and the table goes around it. A painted sky has
    the ground on one side only; a painted figure has dents.
    """
    color = np.abs(np.median(smooth[paper], axis=0)[1:] - 128.0).max()
    if color > _MAX_PAPER_COLOR:
        return False
    sheet = ~table
    if sheet.sum() < _MIN_SOLID * _hull(sheet).sum():
        return False
    return bool((_hull(table) & sheet).sum() >= _MIN_AROUND * sheet.sum())


def _find_ink(small: Image.Image, table: np.ndarray) -> np.ndarray:
    """Pixels away from the table that stand out from a local paper estimate."""
    near = table
    for _ in range(_DILATE_STEPS):
        near = _dilate4(near)
    actual = np.asarray(small.convert("YCbCr"), dtype=np.float32)
    estimate = np.asarray(
        small.filter(ImageFilter.MaxFilter(_PAPER_EST_SIZE))
        .filter(ImageFilter.GaussianBlur(_PAPER_EST_BLUR))
        .convert("YCbCr"),
        dtype=np.float32,
    )
    diff = np.abs(actual - estimate)
    chroma = np.maximum(diff[:, :, 1], diff[:, :, 2])
    ink = ((diff[:, :, 0] > _INK_Y_DIFF) | (chroma > _INK_CHROMA_DIFF)) & ~near
    return ink & ~_edge_specks(ink, _dilate4(near))


def _edge_specks(ink: np.ndarray, near: np.ndarray) -> np.ndarray:
    """Small marks next to the table: the edge of the sheet or the end of a printed line."""
    lab = _label(ink[:, 1:] & ink[:, :-1], ink[1:, :] & ink[:-1, :])
    sizes = np.bincount(lab.ravel(), minlength=ink.size)
    touching = np.zeros(ink.size, dtype=bool)
    touching[lab[ink & near]] = True
    return ink & (touching & (sizes <= _SPECK_PIXELS))[lab]


def _grid_edges(limit: int) -> np.ndarray:
    return np.array([*range(0, limit, _GRID_STEP), limit], dtype=np.intp)


def _best_clean_box(table: np.ndarray, ink: np.ndarray) -> tuple[int, int, int, int]:
    """Find the grid-aligned rectangle maximising ``area - cost``."""
    h, w = table.shape
    gain = (
        np.ones((h, w), dtype=np.int64)
        - _TABLE_WEIGHT * table.astype(np.int64)
        + _INK_WEIGHT * ink.astype(np.int64)
    )
    sat = np.pad(gain, ((1, 0), (1, 0))).cumsum(axis=0).cumsum(axis=1)
    ys = _grid_edges(h)
    xs = _grid_edges(w)
    sub = sat[np.ix_(ys, xs)]
    nx = len(xs)
    upper = np.triu(np.ones((nx, nx), dtype=bool), k=1)
    neg_inf = np.iinfo(np.int64).min

    best_score = neg_inf
    best_box = (0, 0, w, h)
    for top_i in range(len(ys) - 1):
        row_top = sub[top_i]
        for bot_i in range(top_i + 1, len(ys)):
            strip = sub[bot_i] - row_top
            scores = np.where(upper, strip[None, :] - strip[:, None], neg_inf)
            idx = int(np.argmax(scores))
            left_i, right_i = divmod(idx, nx)
            score = int(scores[left_i, right_i])
            if score > best_score:
                best_score = score
                best_box = (int(xs[left_i]), int(ys[top_i]), int(xs[right_i]), int(ys[bot_i]))
    return best_box


def _ink_span(counts: np.ndarray) -> tuple[int, int]:
    """Start and end indices trimming at most ``_INK_TRIM`` of ink from each side."""
    cum = np.cumsum(counts)
    total = float(cum[-1])
    trim = _INK_TRIM * total
    start = int(np.searchsorted(cum, trim, side="right"))
    end = int(np.searchsorted(cum, total - trim, side="left")) + 1
    return start, end


def find_scene(image: Image.Image) -> Scene | None:
    """Locate the drawn work and its clean paper rectangle, or None when unsure."""
    if min(image.size) < _MIN_SIDE:
        return None
    small = _reduce(image)
    w, h = small.size

    smooth = np.asarray(
        small.filter(ImageFilter.MaxFilter(_CLOSE_SIZE))
        .filter(ImageFilter.MinFilter(_CLOSE_SIZE))
        .filter(ImageFilter.GaussianBlur(_SMOOTH_BLUR))
        .convert("YCbCr"),
        dtype=np.float32,
    )
    paper = _find_paper(_label_regions(smooth), smooth[:, :, 0])
    if paper is None:
        return None

    table = _find_table(paper)
    if float(table.mean()) < _MIN_TABLE_SHARE or not _is_sheet(smooth, paper, table):
        return None

    ink = _find_ink(small, table)
    if int(ink.sum()) < _MIN_INK_PIXELS:
        return None

    cl, ct, cr, cb = _best_clean_box(table, ink)
    c_left = cl / w + _CLEAN_INSET if cl > 0 else 0.0
    c_top = ct / h + _CLEAN_INSET if ct > 0 else 0.0
    c_right = cr / w - _CLEAN_INSET if cr < w else 1.0
    c_bottom = cb / h - _CLEAN_INSET if cb < h else 1.0
    if c_right - c_left < _MIN_CLEAN_SHARE or c_bottom - c_top < _MIN_CLEAN_SHARE:
        return None

    sub_ink = ink[ct:cb, cl:cr]
    if int(sub_ink.sum()) < _MIN_INK_PIXELS:
        return None

    wl_off, wr_off = _ink_span(sub_ink.sum(axis=0))
    wt_off, wb_off = _ink_span(sub_ink.sum(axis=1))
    w_left = max(c_left, min(c_right, (cl + wl_off) / w))
    w_top = max(c_top, min(c_bottom, (ct + wt_off) / h))
    w_right = max(c_left, min(c_right, (cl + wr_off) / w))
    w_bottom = max(c_top, min(c_bottom, (ct + wb_off) / h))
    if w_right <= w_left or w_bottom <= w_top:
        return None

    return Scene(
        work=Area(w_left, w_top, w_right, w_bottom),
        clean=Area(c_left, c_top, c_right, c_bottom),
    )
